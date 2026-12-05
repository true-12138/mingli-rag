# -*- coding: utf-8 -*-
"""统一入口：一次请求进来，先装配上下文，再决定走哪条回答路径。

排盘页的「整体解读」以前直接打 `/v1/fortune/read`：那条链路没有用户身份，
读不到长期记忆、历史不落库、回答完就从页面上消失了。现在统一从会话进来，
一个渲染器、一条落库路径：

- ``task="ask"``  → 检索问答（rag / agent / multi），引用必须来自本轮片段；
- ``task="read"`` → 整盘解读（fortune.interpret），盘面是主证据、引用可选。

两条路都先经过这里：

1. 盘面先过 ``chart_context.normalize``——不合法就地拒绝，不让半截盘进 prompt；
2. 历史与长期记忆一起装进上下文，解读提示词里显式声明「只用于个性化」；
3. 结果统一成会话响应能吃下的形状：``answer`` 是一段 markdown，引用字段齐全，
   另带 ``chart_digest``（一行摘要）与 ``followups``（模板追问，零模型调用）。

本模块不碰 FastAPI、不碰数据库：接口层负责鉴权、落库和 SSE，
这里只做「装配 → 生成 → 归一化」，方便单测。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import chart_context
import chart_memory
import followups
from fortune import interpret


class ChartMissing(ValueError):
    """整体解读需要一张合法盘面；缺盘时不生成、不落库，直接拒绝。"""


@dataclass
class TurnContext:
    chart: dict[str, Any] | None = None
    question: str | None = None
    history: list = field(default_factory=list)
    memories: list = field(default_factory=list)
    # 看过的盘（ChartRecord 行或 dict）：只用来认出「上次那张盘」，
    # 进 prompt 时明确标注不作为回答证据。
    chart_records: list = field(default_factory=list)
    task: str = "ask"

    @property
    def kind(self) -> str:
        return str((self.chart or {}).get("kind") or "")


def route(task, chart=None) -> str:
    """决定这一轮走哪条路：「read」还是「ask」。

    整体解读缺盘在这里就拒——流式接口要在 SSE 开出去之前报错，
    否则用户会收到一条 200 的空流，而错误信息在 done 之后才出现。
    """
    if task == "read":
        if chart_context.normalize(chart) is None:
            raise ChartMissing("整体解读需要一张有效的盘面")
        return "read"
    return "ask"


def prepare(chart=None, *, question=None, history=None, memories=None,
            chart_records=None, task="ask") -> TurnContext:
    """校验并装配一轮上下文。盘面不合法时按「没有盘」处理（除非 task=read）。"""
    chart = chart_context.normalize(chart) if chart else None
    if task == "read" and chart is None:
        raise ChartMissing("整体解读需要一张有效的盘面")
    return TurnContext(
        chart=chart,
        question=(str(question).strip() or None) if question else None,
        history=list(history or []),
        memories=list(memories or []),
        chart_records=list(chart_records or []),
        task="read" if task == "read" else "ask",
    )


def _markdown(reading: dict) -> str:
    """把 summary + sections 拼成对话里能渲染的 markdown。

    TurnView 用同一个 AnswerBody 渲染，所以这里只要保证结构稳定：
    摘要在前，每节以 `##` 开头，免责声明最后单独一段。
    """
    parts = []
    summary = str(reading.get("summary") or "").strip()
    if summary:
        parts.append(summary)
    for section in reading.get("sections") or []:
        if not isinstance(section, dict):
            continue
        title = str(section.get("title") or "").strip()
        body = str(section.get("content") or "").strip()
        if title:
            parts.append("## " + title)
        if body:
            parts.append(body)
    # 依据放在大白话回答之后、免责声明之前：用户先看懂意思，再核对原话出处。
    # AnswerBody 按【依据】拆成独立区块，Sources 在它下面列出可展开的原文。
    basis = str(reading.get("basis") or "").strip()
    if basis:
        parts.append("【依据】\n" + basis)
    disclaimer = str(reading.get("disclaimer") or "").strip()
    if disclaimer:
        parts.append(disclaimer)
    return "\n\n".join(parts).strip()


def read(ctx: TurnContext, *, api_key=None, top_k=5) -> dict[str, Any]:
    """生成一次整体解读，并归一化成会话响应形状。

    引用沿用 interpret 的校验：``[n]`` 只能来自本轮检索到的片段，
    记忆与历史里的文字永远不会变成引用。
    """
    if ctx.chart is None:
        raise ChartMissing("整体解读需要一张有效的盘面")

    reading = interpret.read(
        ctx.chart,
        question=ctx.question,
        history=ctx.history,
        memories=ctx.memories,
        chart_records=ctx.chart_records,
        api_key=api_key,
        top_k=top_k,
    )
    result: dict[str, Any] = {
        "kind": "read",
        "task": "read",
        # mode 仍然是 rag：Run.mode 与前端 Mode 都只认 rag/agent/multi，
        # 「这是一次解读」由 task 单独表达。
        "mode": "rag",
        "answer": _markdown(reading),
        "can_answer": True,
        "refusal_reason": None,
        "citations": [],
        "citations_chunk_ids": list(reading.get("citations_chunk_ids") or []),
        "citation_map": list(reading.get("citation_map") or []),
        "invalid_citations": list(reading.get("invalid_citations") or []),
        "invalid_output": False,
        "retrieved_chunk_ids": list(reading.get("retrieved_chunk_ids") or []),
        "llm_calls": 1,
        "chart_digest": chart_memory.summarize(ctx.chart),
        "sections": list(reading.get("sections") or []),
        "disclaimer": str(reading.get("disclaimer") or ""),
        "parse_error": bool(reading.get("parse_error")),
    }
    result["followups"] = followups.suggest(ctx.chart, ctx.memories, ctx.question)
    return result


def attach_followups(result: dict, chart=None, memories=None, question=None) -> dict:
    """给普通问答结果补上追问建议（原地修改并返回，方便链式调用）。

    没有合法盘面时建议为空：不带着盘问「这张盘」，等于凭空多出一个上下文。
    """
    if isinstance(result, dict):
        result["followups"] = followups.suggest(chart, memories, question)
    return result
