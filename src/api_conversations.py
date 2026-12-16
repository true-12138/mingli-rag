# -*- coding: utf-8 -*-
"""`/v1` 会话接口：把多轮对话历史存到服务端。

和旧的 `/chat` 的区别：
- 旧接口：前端每次把最近几轮 `history` 一起传上来，服务端不存；
- 新接口：前端只传 `conversation_id`，服务端从数据库读历史，重启也不丢。

身份用请求头 `X-Anonymous-Id` 区分（前端存在 localStorage）。
这不是登录系统，只是 Demo 级别的“同一浏览器算同一个人”。
"""
from __future__ import annotations

import contextlib
import json
import logging
import os
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

import requests
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parent))

import agent
import agent_multi
import lanes
import chart_memory
import dispatch
import materials
import memory
import orchestrator
import points
import rag
import usage
from db import repo
from db.base import get_session
from db.models import Conversation
from guards import _quota, _require_token, _slot, _stream_slot
from observability import METRICS
from sse import SSE_HEADERS, sse_frame, sse_source

logger = logging.getLogger("mingli.api.conversations")

router = APIRouter(
    prefix="/v1",
    tags=["conversations"],
    dependencies=[Depends(_require_token)],
)


def _lane_agent_enabled() -> bool:
    """命理题默认进工具 Agent：检索只是它调用的一个工具。

    ``MINGLI_LANE_AGENT=off`` 可退回单轮检索（省 token、降延迟），
    滚动发布或上游不稳时用。
    """
    raw = os.environ.get("MINGLI_LANE_AGENT", "on").strip().lower()
    return raw not in ("off", "0", "false", "no")


def _effective_mode(plan, lane_info, requested) -> str:
    """按题目难度和适配度选通道，而不是认前端写死的 ``mode``。

    前端一直传 ``mode="rag"``（历史默认值），拿它当用户选择就等于永远
    走单轮检索。现在把它当 auto，真正决定的是意图计划：

    - 医疗/投资/法律 → 边界通道；日常/今日运势/问候 → 单轮通道
      （两条都由 ``lanes`` 判定，不进工具 Agent，避免冷拒答）；
    - 命理题、深问/评价类且附盘 → ``multi``（多段综合，成本高）；
    - 其余命理题 → ``agent``：查哪本书、要不要排盘、要不要取原文，
      由模型在工具循环里自己决定；
    - 客户端显式传 ``agent`` / ``multi`` 视为强制，覆盖自动判断。
    """
    if requested in ("agent", "multi"):
        return requested
    if lane_info.get("lane") != lanes.RAG:
        return "rag"
    if not _lane_agent_enabled():
        return "rag"
    return "multi" if getattr(plan, "path", "") == "multi" else "agent"


# ---------- 请求 / 响应模型 ----------

class ConversationCreate(BaseModel):
    title: str | None = Field(default=None, max_length=200)


class ConversationOut(BaseModel):
    id: str
    title: str
    summary: str | None = None
    status: str
    message_count: int = 0
    created_at: datetime
    updated_at: datetime


class MessageOut(BaseModel):
    id: int
    role: str
    content: str
    created_at: datetime


class ConversationDetailOut(ConversationOut):
    messages: list[MessageOut] = Field(default_factory=list)
    # 前端按 runs 重建对话：消息只有正文，引用、模式、耗时都在 run 上
    runs: list["RunOut"] = Field(default_factory=list)


class MemoryOut(BaseModel):
    id: int
    kind: str
    key: str
    value: str
    confidence: float
    # active / pending；pending 表示 value 之外还有一个新值在等用户确认
    status: str = "active"
    pending_value: str | None = None
    pending_confidence: float | None = None
    version: int = 1
    updated_at: datetime


class MemoryAction(BaseModel):
    """确认/忽略时带上页面读到的版本；不一致就返回 409，不硬写。"""

    version: int | None = Field(default=None, ge=1)


class ChartRecordOut(BaseModel):
    """一张看过的盘：只有摘要和元信息。

    重算参数（出生时刻等）**不返回**——回忆列表只需要认出是哪张盘，
    要看原盘就重新排一次，不必让这些数据在页面上多留一份。
    """

    id: int
    kind: str
    chart_digest: str
    conversation_id: str | None = None
    created_at: datetime


class PendingActionOut(BaseModel):
    """一条等用户确认的工具调用。args 直接返回对象，前端不必再解析字符串。"""

    id: int
    # 旧数据可能没有会话归属；前端据此只在对应会话里展示这条卡片。
    conversation_id: str | None = None
    tool: str
    args: Any = None
    reason: str | None = None
    status: str = "pending"
    created_at: datetime


class ActionApproveOut(BaseModel):
    # 明文令牌只出现这一次；过期后需要重新确认。
    token: str
    expires_at: datetime


class ActionStateOut(BaseModel):
    id: int
    status: str


class FeedbackCreate(BaseModel):
    rating: Literal[1, -1]
    reason: str | None = Field(default=None, max_length=2000)
    expected_answer: str | None = Field(default=None, max_length=5000)


class FeedbackOut(BaseModel):
    id: int
    run_id: str
    rating: int
    reason: str | None = None
    expected_answer: str | None = None
    promoted_to_eval: bool = False
    created_at: datetime


class ConversationChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    mode: Literal["rag", "agent", "multi"] = "rag"
    # ask=按问题检索作答；read=整体解读随附盘面（盘面是主证据，引用可选）。
    # 整体解读也走会话：同一套渲染、落库和追问，回答不会说完就消失。
    task: Literal["ask", "read"] = "ask"
    top_k: int = Field(5, ge=1, le=10)
    max_steps: int = Field(6, ge=1, le=10)
    # 用户确认动作后拿到的一次性令牌；本次运行只放行与令牌绑定的那一个工具调用。
    approvals: list[str] = Field(default_factory=list, max_length=5)
    # 排盘页算好的盘面（bazi / astro / tarot）或相术特征卡（physiognomy）。
    # 只作上下文，不作引用依据。盘面不落库，所以前端每次追问都要重新带一遍。
    chart: dict[str, Any] | None = None
    # auto=按难度自动路由；small/large=本次请求强制某一档（评测与排障用）
    tier: Literal["auto", "small", "large"] = "auto"

    @field_validator("question")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("question 不能为空")
        return value


class ConversationChatResponse(BaseModel):
    """和旧 `/chat` 的字段保持一致，额外返回会话和消息 ID。"""

    model_config = ConfigDict(extra="allow")

    conversation_id: str
    run_id: str
    trace_id: str
    mode: Literal["rag", "agent", "multi"]
    # 请求的回显：read 时 mode 仍是 rag，调用方据此知道这一轮是整体解读。
    task: Literal["ask", "read"] = "ask"
    question: str
    answer: str = ""
    elapsed_ms: float
    can_answer: bool | None = None
    citations: list[Any] = Field(default_factory=list)
    # 语料里的 chunk_id 是 1 起的整数，响应模型按真实类型声明
    citations_chunk_ids: list[int] = Field(default_factory=list)
    invalid_citations: list[Any] = Field(default_factory=list)
    invalid_output: bool = False
    refusal_reason: str | None = None
    retrieved_chunk_ids: list[int] = Field(default_factory=list)
    rewritten_question: str | None = None
    history_turns: int = 0
    llm_calls: int = 0
    usage: dict[str, Any] | None = None
    # 本次实际走的档位、模型、难度信号，以及是否由小模型升级
    route: dict[str, Any] | None = None
    memories_used: int = 0
    memories_written: int = 0
    # 本次写入里有多少条是「覆盖已有值」，正在等用户确认
    memories_pending: int = 0
    # 模型提议但被权限层拦下的工具调用，已落库并带 id；确认接口按 id 操作
    pending_actions: list[PendingActionOut] = Field(default_factory=list)
    # 整体解读时的一行盘面摘要（不含出生时刻）；只用来认出是哪张盘。
    chart_digest: str | None = None
    # 回答后的追问建议：模板生成，零模型调用；click 即发送，不自动发。
    followups: list[dict[str, Any]] = Field(default_factory=list)
    # 意图识别结果；shadow 阶段只用于对账，不改变回答路径。
    intent: dict[str, Any] | None = None
    # Router 计划与实际路径/档位的对比；MINGLI_DISPATCH=off 时不出现。
    router_plan: dict[str, Any] | None = None
    # 盘面能量雷达数据（八字五行 / 星盘四元素）；其他盘种没有。
    radar: dict[str, Any] | None = None
    user_message_id: int
    assistant_message_id: int


class ToolCallOut(BaseModel):
    step_no: int
    agent: str | None = None
    tool_name: str
    thought: str | None = None
    args: Any | None = None
    ok: bool
    chunk_ids: list[Any] = Field(default_factory=list)
    error: str | None = None
    created_at: datetime


class CitationRef(BaseModel):
    """正文里的引用标记 → 语料 chunk。marker 为 None 表示按 chip 顺序对齐
    （Agent 模式的正文没有 [n] 标记，citations 直接就是 chunk_id）。"""

    marker: int | None = None
    chunk_id: int


class RunOut(BaseModel):
    id: str
    conversation_id: str
    trace_id: str
    mode: str
    question: str
    status: str
    can_answer: bool | None = None
    answer: str | None = None
    refusal_reason: str | None = None
    invalid_output: bool = False
    citations_chunk_ids: list[int] = Field(default_factory=list)
    citation_map: list[CitationRef] = Field(default_factory=list)
    elapsed_ms: float | None = None
    llm_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    # 路由结果：tier=small/large，model=实际模型名，escalated=是否小→大升级
    tier: str | None = None
    model: str | None = None
    escalated: bool = False
    route_reason: str | None = None
    error: str | None = None
    created_at: datetime
    finished_at: datetime | None = None


class RunDetailOut(RunOut):
    tool_calls: list[ToolCallOut] = Field(default_factory=list)
    feedback: list[FeedbackOut] = Field(default_factory=list)


class FavoriteIn(BaseModel):
    chunk_id: int = Field(ge=1)
    note: str | None = Field(default=None, max_length=materials.MAX_NOTE_CHARS)


class FavoriteOut(BaseModel):
    """一条素材：语料原文 + 用户笔记，原文来自 corpus，不经过模型改写。"""

    id: int
    chunk_id: int
    book: str
    volume: str = ""
    chapter: str = ""
    title: str
    text: str
    line_start: int | None = None
    line_end: int | None = None
    sourcefile: str | None = None
    note: str | None = None
    created_at: datetime


# ConversationDetailOut 引用了后定义的 RunOut，这里显式解析一次，
# 否则 Pydantic 首次校验时才去猜前向引用。
ConversationDetailOut.model_rebuild()


# ---------- 依赖 ----------

def current_anonymous_id(
    x_anonymous_id: str | None = Header(default=None, alias="X-Anonymous-Id"),
) -> str:
    return (x_anonymous_id or "demo").strip()[:64] or "demo"


def _conversation_out(conv: Conversation, message_count: int = 0) -> dict[str, Any]:
    return {
        "id": conv.id,
        "title": conv.title,
        "summary": conv.summary,
        "status": conv.status,
        "message_count": message_count,
        "created_at": conv.created_at,
        "updated_at": conv.updated_at,
    }


def _get_owned(session: Session, conversation_id: str, user_id: int) -> Conversation:
    conv = repo.get_conversation(session, conversation_id, user_id)
    if conv is None:
        raise HTTPException(status_code=404, detail="会话不存在")
    return conv


def _loads(value: str | None, default: Any) -> Any:
    """数据库里存的是 JSON 字符串；解析失败时原样返回，方便排查脏数据。"""
    if not value:
        return default
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return value


def _feedback_out(fb) -> dict[str, Any]:
    return {
        "id": fb.id,
        "run_id": fb.run_id,
        "rating": fb.rating,
        "reason": fb.reason,
        "expected_answer": fb.expected_answer,
        "promoted_to_eval": fb.promoted_to_eval,
        "created_at": fb.created_at,
    }


def _load_citations(raw: str | None) -> tuple[list[int], list[dict[str, Any]]]:
    """citations_json 有两种形态：旧的纯 id 列表，和新的 [{marker, chunk_id}]。
    统一成 (ids, map)，ids 保持正文引用顺序。"""
    stored = _loads(raw, [])
    if not isinstance(stored, list):
        return [], []
    id_list = [c for c in stored if isinstance(c, int) and not isinstance(c, bool)]
    cmap = [
        {"marker": c.get("marker"), "chunk_id": c["chunk_id"]}
        for c in stored
        if isinstance(c, dict) and isinstance(c.get("chunk_id"), int)
    ]
    if cmap:
        return [c["chunk_id"] for c in cmap], cmap
    return id_list, []


def _run_out(run, with_tool_calls: bool = False) -> dict[str, Any]:
    citations_chunk_ids, citation_map = _load_citations(run.citations_json)
    out: dict[str, Any] = {
        "id": run.id,
        "conversation_id": run.conversation_id,
        "trace_id": run.trace_id,
        "mode": run.mode,
        "question": run.question,
        "status": run.status,
        "can_answer": run.can_answer,
        "answer": run.answer,
        "refusal_reason": run.refusal_reason,
        "invalid_output": run.invalid_output,
        "citations_chunk_ids": citations_chunk_ids,
        "citation_map": citation_map,
        "elapsed_ms": run.elapsed_ms,
        "llm_calls": run.llm_calls,
        "prompt_tokens": run.prompt_tokens,
        "completion_tokens": run.completion_tokens,
        "total_tokens": run.total_tokens,
        "tier": getattr(run, "tier", None),
        "model": getattr(run, "model", None),
        "escalated": bool(getattr(run, "escalated", False)),
        "route_reason": getattr(run, "route_reason", None),
        "error": run.error,
        "created_at": run.created_at,
        "finished_at": run.finished_at,
    }
    if with_tool_calls:
        out["tool_calls"] = [
            {
                "step_no": call.step_no,
                "agent": call.agent,
                "tool_name": call.tool_name,
                "thought": call.thought,
                "args": _loads(call.args_json, None),
                "ok": call.ok,
                "chunk_ids": _loads(call.chunk_ids_json, []),
                "error": call.error,
                "created_at": call.created_at,
            }
            for call in run.tool_calls
        ]
        out["feedback"] = [_feedback_out(fb) for fb in run.feedback]
    return out


# ---------- 会话增删查 ----------

@router.post("/conversations", response_model=ConversationOut, status_code=201)
def create_conversation(
    req: ConversationCreate | None = None,
    anonymous_id: str = Depends(current_anonymous_id),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    user = repo.get_or_create_user(session, anonymous_id)
    conv = repo.create_conversation(session, user, req.title if req else None)
    return _conversation_out(conv, 0)


@router.get("/conversations", response_model=list[ConversationOut])
def list_conversations(
    anonymous_id: str = Depends(current_anonymous_id),
    session: Session = Depends(get_session),
) -> list[dict[str, Any]]:
    user = repo.get_or_create_user(session, anonymous_id)
    rows = repo.list_conversations(session, user.id)
    return [_conversation_out(conv, count) for conv, count in rows]


@router.get("/memories", response_model=list[MemoryOut])
def list_memories(
    limit: int = Query(default=50, ge=1, le=200),
    anonymous_id: str = Depends(current_anonymous_id),
    session: Session = Depends(get_session),
) -> list[dict[str, Any]]:
    """列出当前匿名用户明确说过的长期偏好/事实。"""
    user = repo.get_or_create_user(session, anonymous_id)
    return [_memory_out(m) for m in repo.list_memories(session, user.id, limit=limit)]


@router.post("/memories/{memory_id}/confirm", response_model=MemoryOut)
def confirm_memory(
    memory_id: int,
    req: MemoryAction | None = None,
    anonymous_id: str = Depends(current_anonymous_id),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """确认新值：pending_value 变成生效值。"""
    user = repo.get_or_create_user(session, anonymous_id)
    try:
        memory = repo.confirm_memory(
            session, user.id, memory_id,
            expected_version=req.version if req else None,
        )
    except repo.MemoryConflict as exc:
        raise _memory_conflict(exc) from exc
    if memory is None:
        raise HTTPException(status_code=404, detail="记忆不存在")
    return _memory_out(memory)


@router.post("/memories/{memory_id}/reject", response_model=MemoryOut)
def reject_memory(
    memory_id: int,
    req: MemoryAction | None = None,
    anonymous_id: str = Depends(current_anonymous_id),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """忽略新值：继续用原来的生效值。"""
    user = repo.get_or_create_user(session, anonymous_id)
    try:
        memory = repo.reject_memory(
            session, user.id, memory_id,
            expected_version=req.version if req else None,
        )
    except repo.MemoryConflict as exc:
        raise _memory_conflict(exc) from exc
    if memory is None:
        raise HTTPException(status_code=404, detail="记忆不存在")
    return _memory_out(memory)


def _memory_out(memory) -> dict[str, Any]:
    return {
        "id": memory.id,
        "kind": memory.kind,
        "key": memory.key,
        "value": memory.value,
        "confidence": memory.confidence,
        "status": repo.memory_status(memory),
        "pending_value": memory.pending_value,
        "pending_confidence": memory.pending_confidence,
        "version": memory.version,
        "updated_at": memory.updated_at,
    }


def _memory_conflict(exc: repo.MemoryConflict) -> HTTPException:
    """409 + 库里的最新状态，前端据此刷新页面而不是弹一个无法处理的错误。"""
    current = exc.current
    # HTTPException.detail 会直接 json.dumps，datetime 要在这里先转成字符串
    payload = (
        MemoryOut(**_memory_out(current)).model_dump(mode="json")
        if current is not None
        else None
    )
    return HTTPException(
        status_code=409,
        detail={
            "message": "记忆已被其他会话修改，请刷新后重试",
            "current": payload,
        },
    )


def _action_out(action) -> dict[str, Any]:
    return {
        "id": action.id,
        "conversation_id": action.conversation_id,
        "tool": action.tool,
        "args": _loads(action.args_json, {}),
        "reason": action.reason,
        "status": action.status,
        # done 事件是裸 JSON，不走 Pydantic；统一成 ISO 字符串，同步/流式同构。
        "created_at": action.created_at.isoformat() if action.created_at else None,
    }


def _action_conflict(exc: repo.ActionConflict) -> HTTPException:
    """动作已经被确认/拒绝/执行过：409 + 当前状态，让前端停止重复点击。"""
    current = exc.current
    payload = (
        PendingActionOut(**_action_out(current)).model_dump(mode="json")
        if current is not None
        else None
    )
    return HTTPException(
        status_code=409,
        detail={
            "message": "该动作状态已变化，请刷新后重试",
            "current": payload,
        },
    )


def _approval_callback(session: Session, user_id: int, tokens: list[str]):
    """把请求里的一次性令牌包成 tool_loop 需要的 `approve(name, args) -> bool`。

    令牌是在工具真正被调用时按需消费的，而不是请求一进来就全部作废：
    模型这次可能没提议那个工具，令牌应当留到下一次运行继续可用。
    命中一个就消费一个，同一个令牌在本次运行里不会被第二次放行。
    """
    remaining = [t for t in tokens if isinstance(t, str) and t.strip()]

    def approve(name, args) -> bool:
        for token in list(remaining):
            if repo.consume_grant(session, user_id, token, name, args or {}):
                remaining.remove(token)
                return True
        return False

    return approve


def _persist_pending_actions(
    session: Session, user_id: int, conversation_id: str, items: Any
) -> list[dict[str, Any]]:
    """把 agent 带回来的待确认调用落库，返回带 id 的响应列表。

    落库是增强能力：失败只记 warning 并跳过这一条，不能让已经生成的回答失败。
    同一轮里重复的调用会命中 `create_pending_action` 的幂等逻辑，按 id 去重后只返回一次。
    """
    out: list[dict[str, Any]] = []
    seen: set[int] = set()
    for item in items or []:
        if not isinstance(item, dict):
            continue
        tool = str(item.get("tool") or "").strip()
        if not tool:
            continue
        try:
            action = repo.create_pending_action(
                session,
                user_id,
                tool,
                item.get("args") or {},
                conversation_id=conversation_id,
                reason=item.get("reason"),
            )
        except Exception:  # noqa: BLE001 - 待确认项落库失败不应影响主回答
            logger.warning(
                "pending action 落库失败 user=%s tool=%s", user_id, tool, exc_info=True
            )
            with contextlib.suppress(Exception):
                session.rollback()
            continue
        if action.id in seen:
            continue
        seen.add(action.id)
        out.append(_action_out(action))
    return out


@router.delete("/memories/{memory_id}", status_code=204)
def delete_memory(
    memory_id: int,
    anonymous_id: str = Depends(current_anonymous_id),
    session: Session = Depends(get_session),
) -> Response:
    """删除一条记忆；只能删自己的。"""
    user = repo.get_or_create_user(session, anonymous_id)
    if not repo.delete_memory(session, user.id, memory_id):
        raise HTTPException(status_code=404, detail="记忆不存在")
    return Response(status_code=204)


# ---------- 看盘记录 ----------

@router.get("/chart-records", response_model=list[ChartRecordOut])
def list_chart_records(
    limit: int = Query(default=20, ge=1, le=100),
    anonymous_id: str = Depends(current_anonymous_id),
    session: Session = Depends(get_session),
) -> list[dict[str, Any]]:
    """列出当前匿名用户看过的盘，最近的在前。只回摘要，不回参数。"""
    user = repo.get_or_create_user(session, anonymous_id)
    return [
        {
            "id": r.id,
            "kind": r.kind,
            "chart_digest": r.chart_digest,
            "conversation_id": r.conversation_id,
            "created_at": r.created_at,
        }
        for r in repo.list_chart_records(session, user.id, limit=limit)
    ]


@router.delete("/chart-records/{record_id}", status_code=204)
def delete_chart_record(
    record_id: int,
    anonymous_id: str = Depends(current_anonymous_id),
    session: Session = Depends(get_session),
) -> Response:
    """删一条看盘记录；只能删自己的。删除会话时这些记录随会话一起删。"""
    user = repo.get_or_create_user(session, anonymous_id)
    if not repo.delete_chart_record(session, user.id, record_id):
        raise HTTPException(status_code=404, detail="没有这条看盘记录")
    return Response(status_code=204)


# ---------- 素材收藏 ----------

def _favorite_out(favorite: Any) -> dict[str, Any]:
    out = materials.favorite_out(favorite)
    if out is None:
        # 语料重编号后旧收藏会指空；宁可说「原文已不在这版语料里」，
        # 也不要拿错位的 id 显示另一本书。
        raise HTTPException(status_code=410, detail="这段原文已不在当前语料里")
    return out


@router.get("/favorites", response_model=list[FavoriteOut])
def list_favorites(
    chunk_id: int | None = Query(default=None, ge=1),
    limit: int = Query(default=200, ge=1, le=500),
    anonymous_id: str = Depends(current_anonymous_id),
    session: Session = Depends(get_session),
) -> list[dict[str, Any]]:
    """列出当前匿名用户的素材，最新收藏在前。

    传 `chunk_id` 时只查这一段——引用卡据此判断「已收藏」状态。
    """
    user = repo.get_or_create_user(session, anonymous_id)
    out = []
    for favorite in repo.list_favorites(
        session, user.id, chunk_id=chunk_id, limit=limit
    ):
        item = materials.favorite_out(favorite)
        if item is not None:
            out.append(item)
    return out


@router.post("/favorites", response_model=FavoriteOut)
def save_favorite(
    req: FavoriteIn,
    anonymous_id: str = Depends(current_anonymous_id),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """收藏一段原文；同一段重复收藏只更新笔记，不重复建行。"""
    if materials.chunk_of(req.chunk_id) is None:
        raise HTTPException(status_code=404, detail="这段原文不在语料里")
    user = repo.get_or_create_user(session, anonymous_id)
    favorite = repo.upsert_favorite(session, user.id, req.chunk_id, req.note)
    return _favorite_out(favorite)


@router.delete("/favorites/{favorite_id}", status_code=204)
def delete_favorite(
    favorite_id: int,
    anonymous_id: str = Depends(current_anonymous_id),
    session: Session = Depends(get_session),
) -> Response:
    """删除一条素材；只能删自己的。"""
    user = repo.get_or_create_user(session, anonymous_id)
    if not repo.delete_favorite(session, user.id, favorite_id):
        raise HTTPException(status_code=404, detail="素材不存在")
    return Response(status_code=204)


@router.get("/favorites/export.md")
def export_favorites(
    anonymous_id: str = Depends(current_anonymous_id),
    session: Session = Depends(get_session),
) -> Response:
    """导出全部素材为 Markdown 附件：原文用引用块，笔记单独一行。"""
    user = repo.get_or_create_user(session, anonymous_id)
    items = [
        item
        for favorite in repo.list_favorites(session, user.id, limit=500)
        if (item := materials.favorite_out(favorite)) is not None
    ]
    body = materials.render_markdown(items)
    return Response(
        content=body.encode("utf-8"),
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": materials.content_disposition()},
    )


@router.get("/actions", response_model=list[PendingActionOut])
def list_actions(
    limit: int = Query(default=20, ge=1, le=100),
    conversation_id: str | None = Query(default=None),
    anonymous_id: str = Depends(current_anonymous_id),
    session: Session = Depends(get_session),
) -> list[dict[str, Any]]:
    """列出当前用户仍在等待确认的工具调用，最新的在前。

    带 `conversation_id` 时只返回该会话下的项：刷新/切回会话后前端据此
    把卡片重新挂到消息列表末尾；不传保持原来的「所有会话」行为。
    """
    user = repo.get_or_create_user(session, anonymous_id)
    return [
        _action_out(a)
        for a in repo.list_pending_actions(
            session, user.id, limit=limit, conversation_id=conversation_id
        )
    ]


@router.post("/actions/{action_id}/approve", response_model=ActionApproveOut)
def approve_action(
    action_id: int,
    anonymous_id: str = Depends(current_anonymous_id),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """确认动作，返回一次性令牌；下一次 chat 请求把它放进 `approvals`。"""
    user = repo.get_or_create_user(session, anonymous_id)
    try:
        approved = repo.approve_action(session, user.id, action_id)
    except repo.ActionConflict as exc:
        raise _action_conflict(exc) from exc
    if approved is None:
        raise HTTPException(status_code=404, detail="动作不存在")
    action, token = approved
    return {"token": token, "expires_at": action.expires_at}


@router.post("/actions/{action_id}/reject", response_model=ActionStateOut)
def reject_action(
    action_id: int,
    anonymous_id: str = Depends(current_anonymous_id),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """拒绝动作；拒绝后不会再生成令牌，旧的令牌也无法重放。"""
    user = repo.get_or_create_user(session, anonymous_id)
    try:
        action = repo.reject_action(session, user.id, action_id)
    except repo.ActionConflict as exc:
        raise _action_conflict(exc) from exc
    if action is None:
        raise HTTPException(status_code=404, detail="动作不存在")
    return {"id": action.id, "status": action.status}


@router.get("/conversations/{conversation_id}", response_model=ConversationDetailOut)
def get_conversation(
    conversation_id: str,
    anonymous_id: str = Depends(current_anonymous_id),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    user = repo.get_or_create_user(session, anonymous_id)
    conv = _get_owned(session, conversation_id, user.id)
    out = _conversation_out(conv, len(conv.messages))
    out["messages"] = [
        {
            "id": m.id,
            "role": m.role,
            "content": m.content,
            "created_at": m.created_at,
        }
        for m in conv.messages
    ]
    # 历史顺序即 runs 的创建顺序；失败的那次 run 也保留，前端能显示「这次没答成」
    out["runs"] = [_run_out(r) for r in conv.runs]
    return out


@router.delete("/conversations/{conversation_id}", status_code=204)
def delete_conversation(
    conversation_id: str,
    anonymous_id: str = Depends(current_anonymous_id),
    session: Session = Depends(get_session),
) -> Response:
    user = repo.get_or_create_user(session, anonymous_id)
    conv = _get_owned(session, conversation_id, user.id)
    repo.delete_conversation(session, conv)
    return Response(status_code=204)


# ---------- 运行记录与回放 ----------

@router.get("/conversations/{conversation_id}/runs", response_model=list[RunOut])
def list_conversation_runs(
    conversation_id: str,
    anonymous_id: str = Depends(current_anonymous_id),
    session: Session = Depends(get_session),
) -> list[dict[str, Any]]:
    user = repo.get_or_create_user(session, anonymous_id)
    _get_owned(session, conversation_id, user.id)
    return [_run_out(run) for run in repo.list_runs(session, conversation_id)]


@router.get("/runs/{run_id}", response_model=RunDetailOut)
def get_run(
    run_id: str,
    anonymous_id: str = Depends(current_anonymous_id),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """回放一次运行：问题、答案、耗时、token，以及每一步工具调用。"""
    user = repo.get_or_create_user(session, anonymous_id)
    run = repo.get_run(session, run_id, user.id)
    if run is None:
        raise HTTPException(status_code=404, detail="运行记录不存在")
    return _run_out(run, with_tool_calls=True)


@router.post("/runs/{run_id}/feedback", response_model=FeedbackOut)
def submit_feedback(
    run_id: str,
    req: FeedbackCreate,
    anonymous_id: str = Depends(current_anonymous_id),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """对一次回答打分。差评后面会被 eval/promote_feedback.py 晋升成回归用例。"""
    user = repo.get_or_create_user(session, anonymous_id)
    run = repo.get_run(session, run_id, user.id)
    if run is None:
        raise HTTPException(status_code=404, detail="运行记录不存在")

    fb = repo.upsert_feedback(
        session,
        run,
        user.id,
        req.rating,
        reason=(req.reason or "").strip() or None,
        expected_answer=(req.expected_answer or "").strip() or None,
    )
    return _feedback_out(fb)


# ---------- 带记忆的对话 ----------

@router.post(
    "/conversations/{conversation_id}/chat",
    response_model=ConversationChatResponse,
)
def chat_in_conversation(
    conversation_id: str,
    req: ConversationChatRequest,
    x_deepseek_key: str | None = Header(default=None),
    anonymous_id: str = Depends(current_anonymous_id),
    session: Session = Depends(get_session),
    __: None = Depends(_quota),
    ___: None = Depends(_slot),
) -> dict[str, Any]:
    user = repo.get_or_create_user(session, anonymous_id)
    conv = _get_owned(session, conversation_id, user.id)

    # 先读历史，再把本轮问题写进去；否则本轮问题会重复出现在 history 里。
    # 有摘要时少带两条原文，给摘要腾出预算（normalize_history 只留最近 6 条）。
    history = repo.recent_history(
        session, conv.id, limit=4 if conv.summary else repo.DEFAULT_HISTORY_MESSAGES
    )
    if conv.summary:
        history = [
            {"role": "user",
             "content": "【早期会话摘要（只用于理解上下文，不作为回答证据）】\n" + conv.summary}
        ] + history
    # 长期记忆跨会话；只用于个性化，不作为回答证据。
    memories = repo.list_memories(session, user.id)
    # 此前看过的盘：让「上次那张盘」能被认出来，同样不是证据。
    chart_records = repo.list_chart_records(session, user.id)
    key = (x_deepseek_key or "").strip() or None
    # 整体解读在开跑之前就校验盘面：缺盘返回 400，不落一条注定失败的 run。
    try:
        path = orchestrator.route(req.task, req.chart)
    except orchestrator.ChartMissing as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    # 先算一份 Router 计划：它决定走单轮通道、单 Agent 还是多智能体，
    # 也决定档位。前端传的 mode 只作为「强制」提示参与。
    lane_info = lanes.route(req.question, chart=req.chart, history=history)
    plan = dispatch.plan(
        req.question, task=req.task, mode=req.mode, tier=req.tier,
        chart=req.chart, history=history,
    )
    # Run.mode 只认 rag/agent/multi；「整体解读」由 task 表达，底层仍是检索作答。
    run_mode = "rag" if path == "read" else _effective_mode(plan, lane_info, req.mode)
    started = time.perf_counter()
    trace_id = uuid.uuid4().hex
    # 调模型前先看点数够不够：不够直接 402，不再白跑一次模型。
    points.ensure_affordable(session, anonymous_id, key)
    # 先落一条 running 记录：即使模型调用中途失败，数据库里也能看到这次运行。
    run = repo.create_run(session, conv, trace_id, run_mode, req.question)
    usage.reset()
    # 令牌只在模型真的调用被拦工具时消费；没提议就留到下一次运行。
    approval = (
        _approval_callback(session, user.id, req.approvals) if req.approvals else None
    )

    try:
        if path == "read":
            # 整体解读不看具体问题：盘面才是主题，问题另走 task=ask。
            ctx = orchestrator.prepare(
                req.chart, question=None, history=history, memories=memories,
                chart_records=chart_records, task="read",
            )
            result = orchestrator.read(ctx, api_key=key, top_k=req.top_k)
        elif lane_info["lane"] != lanes.RAG:
            # 日常/今日运势/边界/问候：即使请求选了 agent/multi 也由 rag.answer
            # 转交对应通道，避免 Agent 在这些题上冷拒答。
            result = rag.answer(
                req.question, top_k=req.top_k, api_key=key, history=history,
                memories=memories, chart=req.chart, tier=req.tier,
                chart_records=chart_records,
            )
        elif run_mode == "rag":
            # 日常/今日运势/边界/问候，或显式关掉 Agent：单轮通道。
            result = rag.answer(
                req.question, top_k=req.top_k, api_key=key, history=history,
                memories=memories, chart=req.chart, tier=req.tier,
                chart_records=chart_records,
            )
        elif run_mode == "multi":
            # 深问/评价类 + 附盘：多段综合。成本高，只在计划判定需要时才走。
            result = agent_multi.agent_answer(
                req.question, max_steps=req.max_steps, api_key=key, history=history,
                memories=memories, chart=req.chart,
            )
        else:
            # 命理题默认进工具 Agent：检索、排盘、取原文都是模型自己调的工具。
            agent_kwargs: dict[str, Any] = {
                "max_steps": req.max_steps,
                "api_key": key,
                "history": history,
                "memories": memories,
                "chart": req.chart,
                "tier": req.tier,
                "chart_records": chart_records,
            }
            # 没有令牌时不传 approvals，保持和测试/旧调用方的签名兼容。
            if approval is not None:
                agent_kwargs["approvals"] = approval
            result = agent.agent_answer(req.question, **agent_kwargs)
    except requests.HTTPError as exc:
        status = exc.response.status_code if exc.response is not None else 502
        logger.warning("upstream failed trace_id=%s status=%s", trace_id, status)
        repo.fail_run(
            session, run, "上游模型调用失败（%s）" % status,
            (time.perf_counter() - started) * 1000,
        )
        raise HTTPException(status_code=502, detail="上游模型调用失败（%s）" % status) from exc
    except RuntimeError as exc:
        logger.warning("configuration error trace_id=%s: %s", trace_id, exc)
        repo.fail_run(
            session, run, str(exc), (time.perf_counter() - started) * 1000
        )
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("chat failed trace_id=%s mode=%s", trace_id, req.mode)
        repo.fail_run(
            session, run, str(exc), (time.perf_counter() - started) * 1000
        )
        raise HTTPException(status_code=500, detail="生成失败") from exc

    if path != "read" and result.get("can_answer") is False:
        # 古籍没覆盖：明确写在正文最前面，再改用日常回答，不冷拒答。
        result = rag._general_fallback(
            req.question, result, api_key=key, history=history,
            memories=memories, lane_info=lane_info,
            standalone=result.get("rewritten_question") or req.question,
            chart_records=chart_records,
        )

    # 答出来才扣点：上面的上游失败/配置错误都不会走到这里。
    points.charge(session, anonymous_id, key, reason="chat", ref=trace_id)
    elapsed_ms = (time.perf_counter() - started) * 1000
    tokens = usage.snapshot()
    METRICS.observe_llm(tokens)
    if path != "read":
        # 整体解读在 orchestrator.read 里已经带好追问；问答链路在这里补。
        orchestrator.attach_followups(result, req.chart, memories, req.question)
    result["task"] = req.task
    # shadow：只补 intent / radar / 计划对比，不改变已经生成的结果。
    dispatch.attach(
        result, plan, chart=req.chart, actual_task=req.task,
        actual_mode=run_mode,
        # 整体解读不经过 router，实际档位记为未知。
        actual_tier=(result.get("route") or {}).get("tier"),
        logger=logger,
    )
    return _persist_turn(session, conv, user, req, result, tokens, elapsed_ms,
                         run, trace_id, key, memories, mode=run_mode)


def _persist_turn(session: Session, conv: Conversation, user, req, result: dict,
                  tokens: dict[str, Any] | None, elapsed_ms: float, run, trace_id: str,
                  key: str | None, memories: list, mode: str | None = None) -> dict[str, Any]:
    """把一轮问答落库并组装响应。同步 / 流式两个入口共用，字段不会漂移。

    消息、运行结果、工具调用在同一个事务里提交；记忆与摘要是增强，
    失败只记日志，不影响已经生成的回答（这两步的 token 不计入本次 run）。
    """
    answer_text = str(result.get("answer") or "")

    repo.rename_if_untitled(session, conv, req.question)
    user_msg = repo.add_message(session, conv, "user", req.question, commit=False)
    assistant_msg = repo.add_message(session, conv, "assistant", answer_text, commit=False)
    repo.finish_run(session, run, result, elapsed_ms, tokens, commit=False)
    repo.add_tool_calls(session, run, result.get("trace"), commit=False)
    session.commit()

    # 看过的盘只记「参数 + 摘要」：整盘和原始隐私数据不落库。
    # 失败不影响这一轮回答，用户也不需要知道。
    if isinstance(req.chart, dict):
        try:
            repo.save_chart_record(
                session, user, conv, req.chart.get("kind", ""),
                chart_memory.params(req.chart),
                result.get("chart_digest") or chart_memory.summarize(req.chart),
            )
        except Exception:
            logger.warning("chart record save failed conv=%s", conv.id, exc_info=True)
            session.rollback()

    # 待确认动作单独落库：它有自己的生命周期，确认/拒绝可能在后续请求里发生。
    persisted_actions = _persist_pending_actions(
        session, user.id, conv.id, result.get("pending_actions")
    )

    written = []
    try:
        written = memory.remember_from_turn(
            session, user.id, conv.id, req.question, answer_text, api_key=key
        )
        memory.maybe_summarize(session, conv, api_key=key)
    except Exception:
        logger.warning("memory update failed conv=%s", conv.id, exc_info=True)
        session.rollback()

    out = dict(result)
    # 模型偶尔把 answer / citations 返回成 null，统一成响应模型能接受的类型。
    out["answer"] = answer_text
    for name in ("citations", "citations_chunk_ids", "invalid_citations",
                 "retrieved_chunk_ids"):
        out[name] = out.get(name) or []
    out.update({
        "conversation_id": conv.id,
        "run_id": run.id,
        "trace_id": trace_id,
        # 整体解读的 run 记为 rag，响应也照实回显，前端不会凭空多一个 Mode。
        "mode": mode or req.mode,
        "task": req.task,
        "question": req.question,
        "elapsed_ms": round(elapsed_ms, 1),
        "usage": tokens,
        "memories_used": len(memories),
        "memories_written": len(written),
        "memories_pending": sum(1 for m in written if getattr(m, "pending_value", None)),
        "pending_actions": persisted_actions,
        "user_message_id": user_msg.id,
        "assistant_message_id": assistant_msg.id,
    })
    logger.info(
        "conversation chat conv=%s mode=%s elapsed_ms=%.0f llm_calls=%s trace_id=%s",
        conv.id, req.mode, elapsed_ms, out.get("llm_calls"), trace_id,
    )
    return out


@router.post("/conversations/{conversation_id}/chat/stream")
async def chat_in_conversation_stream(
    conversation_id: str,
    req: ConversationChatRequest,
    x_deepseek_key: str | None = Header(default=None),
    anonymous_id: str = Depends(current_anonymous_id),
    session: Session = Depends(get_session),
    __: None = Depends(_quota),
    ___: None = Depends(_stream_slot),
) -> StreamingResponse:
    """会话内的流式回答：SSE 事件契约与 `/chat/stream` 完全一致。

    `done` 事件里额外带 conversation_id / run_id / 消息 ID，前端可以直接刷新列表。
    数据库是同步 ORM，所有读写都丢到线程池；生成过程留在事件循环里。
    """
    import asyncio

    import llm

    user = await asyncio.to_thread(repo.get_or_create_user, session, anonymous_id)
    conv = await asyncio.to_thread(_get_owned, session, conversation_id, user.id)

    history = await asyncio.to_thread(
        repo.recent_history, session, conv.id,
        4 if conv.summary else repo.DEFAULT_HISTORY_MESSAGES,
    )
    if conv.summary:
        history = [
            {"role": "user",
             "content": "【早期会话摘要（只用于理解上下文，不作为回答证据）】\n" + conv.summary}
        ] + history
    memories = await asyncio.to_thread(repo.list_memories, session, user.id)
    chart_records = await asyncio.to_thread(repo.list_chart_records, session, user.id)

    key = (x_deepseek_key or "").strip() or None
    # 盘面在 SSE 开出去之前校验：缺盘直接 400，用户不会收到一条 200 的空流。
    try:
        path = orchestrator.route(req.task, req.chart)
    except orchestrator.ChartMissing as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    # 与同步入口同源：通道判定与计划在开流前算好，produce 里只负责执行。
    lane_info = lanes.route(req.question, chart=req.chart, history=history)
    plan = dispatch.plan(
        req.question, task=req.task, mode=req.mode, tier=req.tier,
        chart=req.chart, history=history,
    )
    run_mode = "rag" if path == "read" else _effective_mode(plan, lane_info, req.mode)
    started = time.perf_counter()
    trace_id = uuid.uuid4().hex
    # 流式一旦开出去就无法再回 402：开流前先校验余额并扣点。
    await asyncio.to_thread(points.ensure_affordable, session, anonymous_id, key)
    run = await asyncio.to_thread(
        repo.create_run, session, conv, trace_id, run_mode, req.question
    )
    await asyncio.to_thread(
        points.charge, session, anonymous_id, key, "chat", trace_id
    )
    client = llm.default_client()
    queue: "asyncio.Queue[str | None]" = asyncio.Queue()
    # 和同步路径一致：令牌在工具真正被调用时才消费。
    approval = (
        _approval_callback(session, user.id, req.approvals) if req.approvals else None
    )

    def push(event: str, data: dict[str, Any]) -> None:
        queue.put_nowait(sse_frame(event, data))

    def on_delta(text: str) -> None:
        push("delta", {"text": text})

    def on_step(payload: dict[str, Any]) -> None:
        push("step", payload)

    def on_stage(payload: dict[str, Any]) -> None:
        push("stage", payload)

    async def produce() -> None:
        try:
            if path == "read":
                # interpret.read 是同步阻塞调用：丢线程池，别占住事件循环。
                ctx = orchestrator.prepare(
                    req.chart, question=None, history=history, memories=memories,
                    chart_records=chart_records, task="read",
                )
                result = await asyncio.to_thread(
                    orchestrator.read, ctx, api_key=key, top_k=req.top_k,
                )
                # 整体解读一次成文：用一段 delta 让前端按同一套渲染路径显示。
                if result.get("answer"):
                    on_delta(result["answer"])
            elif run_mode == "rag":
                # 日常/今日运势/边界/问候，或显式关掉 Agent：单轮通道。
                result = await rag.answer_stream(
                    req.question, top_k=req.top_k, api_key=key, history=history,
                    memories=memories, on_delta=on_delta, on_step=on_step, client=client,
                    chart=req.chart, tier=req.tier, chart_records=chart_records,
                )
            elif run_mode == "multi":
                # 深问/评价类 + 附盘：多段综合。
                result = await agent_multi.agent_answer_stream(
                    req.question, max_steps=req.max_steps, api_key=key, history=history,
                    memories=memories, on_delta=on_delta, on_step=on_step,
                    on_stage=on_stage, client=client, chart=req.chart,
                )
            else:
                # 命理题默认路径：工具 Agent，检索只是它调用的一个工具。
                agent_kwargs: dict[str, Any] = {
                    "max_steps": req.max_steps,
                    "api_key": key,
                    "history": history,
                    "memories": memories,
                    "on_delta": on_delta,
                    "on_step": on_step,
                    "client": client,
                    "chart": req.chart,
                    "tier": req.tier,
                    "chart_records": chart_records,
                }
                if approval is not None:
                    agent_kwargs["approvals"] = approval
                result = await agent.agent_answer_stream(req.question, **agent_kwargs)
            elapsed_ms = (time.perf_counter() - started) * 1000
            tokens = result.get("usage")
            if tokens:
                METRICS.observe_llm(tokens)
            if path != "read":
                orchestrator.attach_followups(result, req.chart, memories, req.question)
            result["task"] = req.task
            # 与同步入口一致：shadow 只补字段与对账日志，不改回答。
            dispatch.attach(
                result, plan, chart=req.chart, actual_task=req.task,
                actual_mode=run_mode,
                actual_tier=(result.get("route") or {}).get("tier"),
                logger=logger,
            )
            out = await asyncio.to_thread(
                _persist_turn, session, conv, user, req, result, tokens, elapsed_ms,
                run, trace_id, key, memories, run_mode,
            )
            push("done", out)
        except Exception:
            logger.exception("conversation stream failed conv=%s trace_id=%s",
                             conv.id, trace_id)
            with contextlib.suppress(Exception):
                await asyncio.to_thread(
                    repo.fail_run, session, run, "生成失败",
                    (time.perf_counter() - started) * 1000,
                )
            push("error", {"message": "生成失败", "request_id": trace_id,
                           "conversation_id": conv.id})
        finally:
            queue.put_nowait(None)

    return StreamingResponse(sse_source(produce, queue), media_type="text/event-stream",
                             headers=SSE_HEADERS)
