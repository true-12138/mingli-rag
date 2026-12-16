# -*- coding: utf-8 -*-
"""排盘与解读接口：八字 / 星盘 / 塔罗。

边界和 `fortune/__init__.py` 里写的一致：

- **排盘是确定性计算**，不经过模型。同样的输入永远得到同一个盘；
- **解读**才调用模型，而且 prompt 里的盘面是服务端重新算出来的，
  不接受前端直接塞一张盘进来——否则模型看到什么就全由调用方决定了。
  解读会额外检索几段古籍作为说明材料，引用编号随解读一起返回。

塔罗是例外里的细节：`seed` 不传时服务端生成一个具体 seed 并返回。
前端拿这张盘去请求解读时必须把 seed 带回来，否则会重新抽一次，
用户看到的牌和听到的解读就对不上了。

信息不全时——用户只说了年份、或者压根没说出生的钟点——`/intake`
返回需要补的字段，而不是给一个默认值把盘算出来。默认值只在可选字段上
使用，并且会明确列在 `defaults` / `warnings` 里。
"""
from __future__ import annotations

import logging
import sys
import time
from pathlib import Path
from typing import Any, Literal

import requests
from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fortune import draw_tarot, natal_chart, paipan_bazi
from fortune import intake, interpret, name as name_fortune
from fortune.intake import AstroRequest, BaziRequest, MODELS, NameRequest, TarotRequest
from db.base import get_session
from guards import _quota, _require_token, _slot

import chart_memory
import followups
import points

logger = logging.getLogger("mingli.api.fortune")

router = APIRouter(
    prefix="/v1/fortune",
    tags=["fortune"],
    dependencies=[Depends(_require_token)],
)


# ---------- 请求模型 ----------
# 排盘参数模型定义在 fortune/intake.py，收集和校验共用同一份；
# 这里保留导入，外部代码仍然可以 from api_fortune import BaziRequest。

class IntakeRequest(BaseModel):
    """把「已知的排盘信息」交给服务端检查，缺什么就返回什么。"""

    kind: Literal["bazi", "astro", "tarot", "name"]
    params: dict[str, Any] = Field(default_factory=dict)


class ReadRequest(BaseModel):
    kind: Literal["bazi", "astro", "tarot", "name"]
    params: dict[str, Any]
    question: str | None = Field(default=None, max_length=500)
    note: str | None = Field(default=None, max_length=1000)
    # 带会话时沿用那条会话的最近几轮，整体解读的语气和称呼才接得上。
    conversation_id: str | None = Field(default=None, max_length=64)


# ---------- 盘面计算 ----------

def _bazi_chart(req: BaziRequest) -> dict[str, Any]:
    return paipan_bazi(
        req.year, req.month, req.day, req.hour, req.minute, req.gender,
        lon=req.lon, tz=req.tz, city=req.city,
    )


def _astro_chart(req: AstroRequest) -> dict[str, Any]:
    return natal_chart(
        req.year, req.month, req.day, req.hour, req.minute,
        tz=req.tz, lat=req.lat, lon=req.lon, city=req.city,
    )


def _tarot_chart(req: TarotRequest) -> dict[str, Any]:
    # 不传 seed 时固定下来再抽：否则「解读」那一步会抽到另一组牌。
    seed = req.seed if req.seed is not None else int(time.time_ns() % (2**32))
    return draw_tarot(n=req.n, seed=seed, spread=req.spread)


def _name_chart(req: NameRequest) -> dict[str, Any]:
    return name_fortune.build(req.surname, req.given)


_MODELS = MODELS
_BUILDERS = {
    "bazi": _bazi_chart,
    "astro": _astro_chart,
    "tarot": _tarot_chart,
    "name": _name_chart,
}


def _chart_from_params(kind: str, params: dict[str, Any]) -> dict[str, Any]:
    """按 kind 重新校验并重算盘面；前端传进来的盘一概不用。

    参数不完整或不合法时返回 400，detail 里带 `fields`，
    调用方可以据此追问，而不是只拿到一句「参数不合法」。
    """
    builder = _BUILDERS.get(kind)
    if builder is None:
        raise HTTPException(status_code=400, detail="不支持的盘类型：%s" % kind)

    collected = intake.collect(kind, params)
    if collected["status"] != "ready":
        raise HTTPException(status_code=400, detail={
            "message": collected["message"],
            "need_input": True,
            "fields": collected["fields"],
        })
    try:
        parsed = _MODELS[kind].model_validate(collected["params"])
        return builder(parsed)
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(part) for part in first.get("loc", ())) or "params"
        raise HTTPException(
            status_code=400, detail="排盘参数不合法：%s" % where
        ) from exc
    except ValueError as exc:
        # 姓名测算的失败是「字库没收这个字」，不是历法问题：把错误挂到
        # 具体那一格（姓 / 名），前端只标红对应输入框。
        if kind == "name":
            field = getattr(exc, "field", None) or "given"
            raise HTTPException(status_code=400, detail={
                "message": str(exc),
                "need_input": True,
                "fields": intake.need_input(
                    kind, collected["params"], [field],
                    reason="invalid", message=str(exc),
                    errors={field: str(exc)},
                )["fields"],
            }) from exc
        raise HTTPException(status_code=400, detail={
            "message": str(exc),
            "need_input": True,
            "fields": intake.need_input(
                kind, collected["params"], ["year", "month", "day"],
                reason="calendar", message=str(exc),
                errors={"day": str(exc)},
            )["fields"],
        }) from exc


def _build_chart(req: BaziRequest | AstroRequest | TarotRequest) -> dict[str, Any]:
    if isinstance(req, BaziRequest):
        return _bazi_chart(req)
    if isinstance(req, AstroRequest):
        return _astro_chart(req)
    return _tarot_chart(req)


def _run(req: BaziRequest | AstroRequest | TarotRequest) -> dict[str, Any]:
    try:
        return _build_chart(req)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ---------- 接口 ----------

@router.post("/intake")
def post_intake(req: IntakeRequest) -> dict[str, Any]:
    """检查排盘信息是否齐全；不齐就返回「还缺什么」，不替用户猜。

    `status=ready` 时顺带返回算好的 `chart`：调用方不用再请求 /bazi 等接口，
    塔罗的 seed 也在这一步固定下来，展示的牌和之后解读用的是同一组。
    """
    collected = intake.collect(req.kind, req.params)
    if collected["status"] != "ready":
        return collected
    try:
        chart = _chart_from_params(req.kind, collected["params"])
    except HTTPException as exc:
        detail = exc.detail
        if exc.status_code != 400 or not isinstance(detail, dict):
            raise
        return {
            "status": "need_input",
            "kind": req.kind,
            "reason": "invalid" if req.kind == "name" else "calendar",
            "known": collected["params"],
            "fields": detail.get("fields") or [],
            "message": detail.get("message") or (
                "姓名里有字库未收录的字，请换一个字。"
                if req.kind == "name"
                else "出生时间不合法，请检查年月日。"
            ),
        }
    # 塔罗的 seed 是在排盘时才固定下来的，回填到 params 里：调用方把
    # intake 返回的 params 原样传给 /read 才能抽到同一组牌。不回填的话
    # 客户端照文档办也会重新随机一次，牌面和解读对不上。
    if req.kind == "tarot" and isinstance(chart.get("seed"), int):
        collected["params"]["seed"] = chart["seed"]
    return {**collected, "chart": chart}


@router.post("/bazi")
def post_bazi(req: BaziRequest) -> dict[str, Any]:
    """排八字盘。纯计算，不调模型，不走生成并发信号量。"""
    return _run(req)


@router.post("/astro")
def post_astro(req: AstroRequest) -> dict[str, Any]:
    """排西方本命盘（整宫制）。"""
    return _run(req)


@router.post("/tarot")
def post_tarot(req: TarotRequest) -> dict[str, Any]:
    """抽塔罗牌；响应里的 seed 请原样带回 `/read`。"""
    return _run(req)


@router.post("/name")
def post_name(req: NameRequest) -> dict[str, Any]:
    """姓名测算：康熙笔画、五格、三才与三运。纯查表，不调模型。"""
    try:
        return _name_chart(req)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _read_context(anonymous_id: str | None, conversation_id: str | None):
    """读主题的长期记忆、本会话历史与此前看过的盘；任何一步失败都退化成「没有」。

    `/read` 是公开接口，测试里也是单独挂载路由、不一定初始化数据库：
    只有显式带了 `X-Anonymous-Id` 才碰库，且失败绝不拖垮解读本身——
    解读的价值在盘面，记忆只是个性化。
    """
    anonymous_id = (anonymous_id or "").strip()[:64]
    if not anonymous_id:
        return [], [], []
    try:
        from db import repo
        from db.base import SessionLocal

        with SessionLocal() as session:
            user = repo.get_or_create_user(session, anonymous_id)
            memories = repo.list_memories(session, user.id)
            records = repo.list_chart_records(session, user.id)
            history = []
            if conversation_id:
                conv = repo.get_conversation(session, conversation_id, user.id)
                if conv is not None:
                    history = repo.recent_history(session, conv.id)
            return memories, history, records
    except Exception:  # noqa: BLE001 - 库没建好/表缺失都按无记忆继续
        logger.warning("fortune read 读取记忆失败，按无记忆解读", exc_info=True)
        return [], [], []


def _remember_chart(anonymous_id: str | None, chart: dict, digest: str) -> None:
    """把「用户看过这张盘」记下来：只存重算参数与摘要，失败不影响解读。"""
    anonymous_id = (anonymous_id or "").strip()[:64]
    if not anonymous_id or not digest:
        return
    try:
        from db import repo
        from db.base import SessionLocal

        with SessionLocal() as session:
            user = repo.get_or_create_user(session, anonymous_id)
            repo.save_chart_record(
                session, user, None, chart.get("kind", ""),
                chart_memory.params(chart), digest,
            )
    except Exception:  # noqa: BLE001 - 落库失败不影响本次解读
        logger.warning("fortune read 记录看盘失败", exc_info=True)


@router.post("/read")
def read_fortune(
    req: ReadRequest,
    x_deepseek_key: str | None = Header(default=None),
    x_anonymous_id: str | None = Header(default=None, alias="X-Anonymous-Id"),
    session: Session = Depends(get_session),
    _: None = Depends(_quota),
    __: None = Depends(_slot),
) -> dict[str, Any]:
    """解读一张已经算好的盘。

    盘面由服务端按 `params` 重新计算，保证模型看到的和用户看到的是同一个。
    带 `X-Anonymous-Id` 时读取该用户的长期记忆；带 `conversation_id` 时
    沿用那条会话的最近几轮——两者都只影响个性化，引用仍只来自古籍片段。
    """
    chart = _chart_from_params(req.kind, req.params)
    memories, history, records = _read_context(x_anonymous_id, req.conversation_id)
    key = (x_deepseek_key or "").strip() or None
    # 解读要调模型，先看点数够不够；上游失败不扣。
    points.ensure_affordable(session, x_anonymous_id, key)
    try:
        result = interpret.read(
            chart, question=req.question, user_note=req.note, api_key=key,
            memories=memories, history=history, chart_records=records,
        )
    except requests.HTTPError as exc:
        status = exc.response.status_code if exc.response is not None else 502
        logger.warning("fortune read upstream failed kind=%s status=%s", req.kind, status)
        raise HTTPException(status_code=502, detail="上游模型调用失败（%s）" % status) from exc
    except RuntimeError as exc:
        logger.warning("fortune read configuration error: %s", exc)
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception:
        logger.exception("fortune read failed kind=%s", req.kind)
        raise HTTPException(status_code=500, detail="解读失败") from None
    logger.info(
        "fortune read kind=%s sections=%d cited=%d retrieved=%d",
        req.kind,
        len(result.get("sections") or []),
        len(result.get("citations_chunk_ids") or []),
        len(result.get("retrieved_chunk_ids") or []),
    )
    points.charge(session, x_anonymous_id, key, reason="fortune", ref=req.kind)
    # 追问与摘要都是纯模板：零额外模型调用，秒回。
    result["followups"] = followups.suggest(chart, memories, req.question)
    result["chart_digest"] = chart_memory.summarize(chart)
    _remember_chart(x_anonymous_id, chart, result["chart_digest"])
    return result
