# -*- coding: utf-8 -*-
"""回答通道：先决定「这题归谁答」，再进入具体链路。

为什么要先分通道
----------------
以前所有问题都走 RAG：检索古籍 → 只许用片段作答。可用户会问天气、会问
「今天运势如何」，这些问题在古籍语料里本来就没有依据，模型只能拒答。
对长期用户来说，冷拒答比答得浅更伤人。

现在固定四条出口：

- ``rag``       命理话题：检索古籍，带引用回答（原有能力，不降级）；
- ``chat``      日常话题：不查古籍，直接对话；实时信息（天气）让模型调工具；
- ``daily``     今日运势：历法 + 盘面 + 黄历，事实由程序算，模型只润色；
- ``boundary``  医疗/投资/法律的可执行诉求：给边界回答，不给剂量/标的/步骤。

``template`` 不在这里返回：问候和系统问题仍由 ``light`` 零成本直答，
``rag.answer`` 会先走 ``light`` 再问 ``lanes``，保证「你好」不调模型。

通道只决定「用哪套事实和 prompt」，不做命理推断。
"""
from __future__ import annotations

import re

import intent as intent_mod

TEMPLATE = "template"
CHAT = "chat"
DAILY = "daily"
RAG = "rag"
BOUNDARY = "boundary"

LANES = (TEMPLATE, CHAT, DAILY, RAG, BOUNDARY)

# 「还记得我吗 / 我是谁 / 我的生日是哪天 / 我上次那张盘」——问的是用户档案，
# 不是命理。带不带盘都要按档案直答，否则会被当成「拿盘问古籍」，
# 模型只能看着片段说「没提到」，就又回到用户抱怨的「你不记得我」。
# 只认回忆句式：「我的八字怎么样」这类仍走古籍通道。
_MEMORY_RE = re.compile(
    r"记得(我|你|吗|不记得)|还记不记得|"
    r"忘了(我|你|吗)|忘记(我|了)?|把我忘|"
    r"我是谁|我叫什么|我的名字|我姓什么|"
    r"我的(生日|出生地|出生时间|八字)(是|为|多少|在哪|哪天)|"
    r"我出生在|上次(那|这)?张盘|上一次看的盘"
)


def _result(lane: str, reason: str, intent_name: str = "") -> dict:
    return {"lane": lane, "reason": reason, "intent": intent_name}


def _history_is_classical(history) -> bool:
    """上文还在聊命理时，短追问继续留在古籍通道。"""
    if not history:
        return False
    for turn in list(history)[-6:]:
        if not isinstance(turn, dict):
            continue
        if turn.get("lane") in (RAG, DAILY):
            return True
        content = str(turn.get("content") or "")
        if intent_mod.is_classical(content):
            return True
    return False


def route(question: str, *, chart: dict | None = None, history=None) -> dict:
    """返回 ``{"lane", "reason", "intent"}``。

    顺序是有意排的：

    1. 敏感诉求最先——带盘问「该不该买这只股票」仍然是边界回答；
    2. 问候/系统问题 → 模板（实际由 light 处理，这里只标注）；
    3. 今日运势 → daily，先于总评价，否则会被 ``运势如何`` 吃成整盘解读；
    4. 带盘、或命中命理话题词 → rag；
    5. 其余 → chat，任何问题都给回答。
    """
    q = (question or "").strip()
    if not q:
        return _result(TEMPLATE, "空问题", "")

    intent = intent_mod.classify(q, chart=chart, history=history)
    name = intent.name

    if name == intent_mod.SENSITIVE_ADVICE:
        return _result(BOUNDARY, "可执行的医疗/投资/法律诉求：" + "、".join(intent.signals), name)

    if name == intent_mod.GREET or name == intent_mod.META:
        return _result(TEMPLATE, "问候/系统问题：模板直答", name)

    core = intent_mod.strip_greeting(q) or q
    if _MEMORY_RE.search(core):
        return _result(CHAT, "记忆问题：按用户档案直答", name)

    if name == intent_mod.DAILY:
        return _result(DAILY, "具体日期的运势/宜忌问题", intent_mod.DAILY)

    if chart:
        return _result(RAG, "带了盘面：按盘检索古籍", name)

    if intent_mod.is_classical(core) or name in (
        intent_mod.CHART_READ, intent_mod.FORTUNE_EVAL, intent_mod.DEFINITION,
    ):
        return _result(RAG, "命理/术数话题：检索古籍", name)

    if name == intent_mod.FOLLOWUP and _history_is_classical(history):
        return _result(RAG, "命理上下文里的短追问", name)

    return _result(CHAT, "非命理话题：日常对话，不检索古籍", name)


def public_fields(result: dict) -> dict:
    """给 API 响应用的精简字段，不带内部判断细节。"""
    return {
        "lane": result.get("lane"),
        "lane_reason": result.get("reason"),
    }
