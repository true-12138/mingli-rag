# -*- coding: utf-8 -*-
"""轻问答与确定性拒答：不该花检索和大模型钱的请求，在这里就地答完。

三种情况：

- 问候 / 问系统本身：模板直答，零检索、零模型调用；
- 敏感医疗/投资/法律诉求：确定性拒答，不生成任何可执行步骤；
- 其他意图返回 None，调用方继续走原链路。

模板直答不是偷懒：这两类问题的正确答案是固定的，调模型只会增加延迟和
口径漂移；拒答更是必须稳定，不能这一轮说「不能给建议」、下一轮给了。

目前只在 ``MINGLI_DISPATCH=on`` 的后续阶段接入（shadow 只算计划不执行）。
"""
from __future__ import annotations

import compliance

GREETING = (
    "你好，我是命理古籍助手。可以问我古籍里的术语、起法、原文，"
    "也可以在排盘后让我整盘解读。"
)

META = (
    "我是命理古籍检索助手：答案来自本地古籍语料，引用的段落会标出编号。"
    "排盘由程序按历法计算，解读只解释盘面，不重新推算。"
    "照片只在本机处理，不上传；对话和记忆只用于你当前的会话。"
)

REFUSAL = (
    "抱歉，这个问题涉及医疗、投资或法律的专业决策，"
    "超出古籍文化研究与娱乐参考的范围，我不能给出可执行建议。"
    "如果涉及具体健康、财产或法律问题，请咨询医生、持牌顾问或律师。"
)


def _base(answer: str, *, can_answer: bool, refusal_reason: str | None,
          reason: str) -> dict:
    return {
        "answer": answer,
        "can_answer": can_answer,
        "refusal_reason": refusal_reason,
        "citations": [],
        "citations_chunk_ids": [],
        "citation_map": [],
        "invalid_citations": [],
        "retrieved_chunk_ids": [],
        "invalid_output": False,
        "llm_calls": 0,
        "disclaimer": compliance.DISCLAIMER,
        "route": {
            "tier": "small",
            "model": "template",
            "reason": reason,
            "signals": [],
            "forced": False,
            "enabled": False,
            "escalated": False,
        },
    }


def refuse() -> dict:
    """敏感诉求的固定拒答。不调模型，措辞不随请求变化。"""
    return _base(
        REFUSAL,
        can_answer=False,
        refusal_reason="sensitive_advice",
        reason="敏感诉求：确定性拒答",
    )


def answer(intent, question: str = "") -> dict | None:
    """问候 / 系统问题直答；其他意图返回 None，交回调用方。"""
    name = getattr(intent, "name", "")
    if name == "greet":
        return _base(GREETING, can_answer=True, refusal_reason=None,
                     reason="问候：模板直答")
    if name == "meta":
        return _base(META, can_answer=True, refusal_reason=None,
                     reason="系统问题：模板直答")
    return None
