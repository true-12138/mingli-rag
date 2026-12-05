# -*- coding: utf-8 -*-
"""非古籍通道：日常对话（chat）与敏感诉求的边界回答（boundary）。

这两条通道的共同底线是**不拒答**：

- 日常问题（天气、闲聊、写东西、解释概念）直接对话。需要实时信息时让模型
  调工具拿事实，天气走 ``tools.weather``（open-meteo），不凭模型记忆编气温。
- 医疗 / 投资 / 法律的可执行诉求给「边界回答」：说明这类判断该由谁做、
  风险在哪里、可以问专业人士哪些问题，但不给剂量、标的、法条步骤。

古籍通道的引用体系（``[n]``）在这里完全不出现：``citations`` 恒为空，
前端据此显示「日常对话」而不是「无引用」。
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone

import compliance
import conversation
import router

CHAT_SYSTEM = """你是「问古」的日常助手，今天日期是 {date}。

你的定位：一个懂命理文化、也愿意正常聊天的长期陪伴型助手。用户既可以问
八字古籍，也可以随口问天气、让你解释一个词、帮你把一句话写顺。

规则：
1. 这是个普通对话，**没有检索古籍**，不要声称「古籍里说」，不要输出 [1]
   这类引用标记。
2. 任何时候都给一个有用的回答。信息不够就说明缺什么、给一个临时可用的
   判断，再问一个最关键的问题；**不要整题拒答**。
3. 天气、气温、下雨、空气质量这类实时信息：必须调用 weather 工具，用工具
   返回的数据回答。用户没说城市就先问城市，不要猜。工具失败就直说查询
   失败并给出替代办法。
4. 命理概念可以用常识解释，但涉及具体个人的吉凶判断时说清这是传统文化
   视角，不替代现实决策。
5. 语气自然、具体、克制，像一个熟悉用户的朋友；不要客服腔，不要每段都
   加免责声明。
6. 直接输出给用户看的正文，不要 JSON，不要标题式排版。
7. 问「你还记得我吗 / 我是谁 / 我的八字是什么 / 我上次看的那张盘 / 我的
   出生地」这类记忆问题时，先看【用户档案】和【长期记忆】——那是用户自己
   在本站排盘、测字时留下的资料。直接说出里面的具体内容（姓名、公历生日、
   四柱、出生地、看过的盘），没填的字段说明没填；档案为空就直说这个账号
   还没有排盘或测字记录，并邀请他排一次盘。**绝不能说「我不记得你」**，
   也不能编造档案里没有的信息。塔罗、相术这类一次性记录只按档案里的
   次数概括一句，不要逐张念牌面，除非用户问的就是那一次。
"""

BOUNDARY_SYSTEM = """你是「问古」的助手。用户问到了医疗、投资或法律上需要专业
判断的问题。今天日期是 {date}。

你的任务不是拒绝，而是把问题放回它该在的位置，给一个**有温度、有边界**的回答：

1. 先正面回应他真正担心的事（症状、钱、纠纷），让他感到被理解。
2. 说明这类问题为什么需要专业人士：诊断、用药、买卖决策、法律责任都要结合
   他的具体情况，任何通用答案都可能误导。
3. 可以给**不含可执行细节**的框架：该观察什么、去医院/咨询时该问哪些问题、
   哪些信号意味着要尽快处理。
4. 明确建议找医生 / 持牌投资顾问 / 律师，并说明可以先找哪一类（如急诊、
   全科、执业律师）。
5. 绝不给：药物名称与剂量、股票/基金代码与买卖时点、具体法律步骤或话术。
6. 可以顺带用命理文化视角安慰一句，但要标明那是文化视角，不是专业意见。
7. 只输出 JSON：{{"text": "正文"}}，不要其它字段。全文 150–250 字。
"""


def _now(now=None):
    if now is not None:
        return now
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("Asia/Shanghai"))
    except Exception:  # noqa: BLE001
        return datetime.now(timezone(timedelta(hours=8)))


def _today_text(now=None) -> str:
    moment = _now(now)
    weekdays = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
    return "{}年{}月{}日 {}".format(
        moment.year, moment.month, moment.day, weekdays[moment.weekday()]
    )


def _messages(question, history, memories, system, chart_records=None):
    msgs = [{"role": "system", "content": system}]
    import chart_memory

    profile = chart_memory.profile_block(chart_records)
    hist = conversation.history_block(conversation.normalize_history(history))
    mem = conversation.memory_block(memories)
    extra = "\n\n".join(x for x in (profile, hist, mem) if x)
    if extra:
        msgs.append({
            "role": "system",
            "content": "以下是用户档案、对话上文与长期记忆，仅用于理解用户是谁、在说什么：\n" + extra,
        })
    msgs.append({"role": "user", "content": (question or "").strip()})
    return msgs


def _base(answer, *, lane, model, reason, llm_calls=0, tools_used=None,
          rewritten="", history_turns=0):
    return {
        "answer": answer,
        "can_answer": True,
        "refusal_reason": None,
        "citations": [],
        "citations_chunk_ids": [],
        "citation_map": [],
        "invalid_citations": [],
        "retrieved_chunk_ids": [],
        "invalid_output": False,
        "llm_calls": llm_calls,
        "tools_used": list(tools_used or []),
        "disclaimer": compliance.DISCLAIMER,
        "lane": lane,
        "rewritten_question": rewritten,
        "history_turns": history_turns,
        "route": {
            "tier": "small",
            "model": model,
            "reason": reason,
            "signals": [],
            "forced": False,
            "enabled": True,
            "escalated": False,
        },
    }


def _json_text(raw) -> str:
    text = str(raw or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text.split("\n", 1)[-1] if "\n" in text else text
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            return str(data.get("text") or data.get("answer") or "").strip()
    except (TypeError, json.JSONDecodeError):
        pass
    return text


def answer(question, *, history=None, memories=None, chart_records=None,
           api_key=None, now=None) -> dict:
    """日常对话。实时问题由模型自主调用 weather 工具。"""
    import rag
    import tool_loop
    import tool_schema

    api_key = api_key or os.environ.get("DEEPSEEK_API_KEY")
    spec = router.spec_for(router.SMALL)
    history = conversation.normalize_history(history)
    rewritten = (question or "").strip()
    if not api_key:
        return _base(
            "现在还没有配置模型 key，我先没法正常聊天。你可以在设置里填自己的 "
            "DeepSeek key，或者稍后再试；命理问题仍然可以先看今日运势和排盘。",
            lane="chat", model="template", reason="日常对话（无模型 key）",
            rewritten=rewritten, history_turns=len(history),
        )

    messages = _messages(
        question, history, memories, CHAT_SYSTEM.format(date=_today_text(now)),
        chart_records=chart_records,
    )
    calls = []

    def on_call(name, args, result):
        calls.append(name)

    try:
        content, _, used = tool_loop.run(
            messages,
            api_key=api_key,
            max_calls=2,
            schemas=[tool_schema.NAME2SCHEMA["weather"]],
            on_call=on_call,
            model=spec.model,
            thinking=spec.thinking,
            reasoning_effort=spec.effort,
        )
    except Exception:  # noqa: BLE001 - 日常对话失败也不能变成拒答
        content, used = "", 0
    content = (content or "").strip()
    if not content:
        content = (
            "这次没连上模型，回答没生成出来。你可以再说一遍，或者直接问我今日运势、"
            "排盘这类不依赖实时网络的问题。"
        )
    return _base(
        content, lane="chat", model=spec.model,
        reason="非命理话题：日常对话" + ("（调用天气工具）" if "weather" in calls else ""),
        llm_calls=used + 1, tools_used=calls,
        rewritten=rewritten, history_turns=len(history),
    )


def boundary(question, *, history=None, memories=None, chart_records=None,
             api_key=None, now=None) -> dict:
    """医疗/投资/法律的边界回答：不拒答，也不给可执行细节。"""
    import rag

    api_key = api_key or os.environ.get("DEEPSEEK_API_KEY")
    spec = router.spec_for(router.SMALL)
    history = conversation.normalize_history(history)
    rewritten = (question or "").strip()
    if not api_key:
        return _base(
            "这个问题需要结合你的具体情况，由医生、持牌顾问或律师来判断，我没法在"
            "这里给你可执行的方案。你可以先把最担心的一点写下来，去咨询时直接问；"
            "如果症状急、金额大或已经涉及诉讼，尽快找对应专业人士。",
            lane="boundary", model="template", reason="边界回答（无模型 key）",
            rewritten=rewritten, history_turns=len(history),
        )

    messages = _messages(
        question, history, memories, BOUNDARY_SYSTEM.format(date=_today_text(now)),
        chart_records=chart_records,
    )
    try:
        raw = rag._chat(
            messages, api_key=api_key, model=spec.model,
            thinking=spec.thinking, reasoning_effort=spec.effort,
        )
        content = _json_text(raw)
    except Exception:  # noqa: BLE001
        content = ""
    if len(content) < 20:
        content = (
            "这件事得结合你的具体情况判断，我给不了可执行的方案：药物和剂量要由"
            "医生定，买卖时点要由持牌顾问按你的风险承受力评估，法律步骤要由律师看"
            "材料后决定。你可以先把最担心的问题列成一两条，去咨询时直接问；如果情况"
            "紧急，先找对应的专业人士，不要拖。"
        )
    return _base(
        content, lane="boundary", model=spec.model,
        reason="医疗/投资/法律诉求：边界回答，不拒答",
        llm_calls=1, rewritten=rewritten, history_turns=len(history),
    )


async def answer_stream(question, *, lane="chat", history=None, memories=None,
                        api_key=None, on_delta=None, client=None, now=None, **kwargs):
    """流式入口：先完整生成再一次性下发。

    日常对话允许模型调工具，工具轮次本身不是 token 流；与其把中间过程当正文
    流出去，不如拿到终稿后一次性显示，避免前端先看到半句再被改写。
    """
    import asyncio

    fn = boundary if lane == "boundary" else answer
    out = await asyncio.to_thread(
        fn, question, history=history, memories=memories,
        chart_records=kwargs.get("chart_records"), api_key=api_key, now=now,
    )
    if on_delta is not None and out.get("answer"):
        on_delta(out["answer"])
    return out
