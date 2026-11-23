# -*- coding: utf-8 -*-
"""统一入口 orchestrator：装配 → 生成 → 归一化。

守的几条：
1. task=read 缺盘在开跑前就拒（接口才能返回 400 而不是空回答）；
2. 盘面先过 chart_context.normalize，半截盘不进 prompt；
3. 记忆/历史只用于个性化，`[n]` 引用仍然只能来自本轮检索片段；
4. 返回体是会话响应能直接吃下的形状：markdown 正文 + 摘要 + 模板追问。
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import orchestrator  # noqa: E402
from fortune import interpret  # noqa: E402


# 和 test_chart_context.CHART 同一张盘：normalize 认识的完整八字盘。
CHART = {
    "kind": "bazi",
    "sizhu": {"年柱": "乙亥", "月柱": "甲申", "日柱": "甲子", "时柱": "辛未"},
    "rizhu": "甲子",
    "day_master": "甲木",
    "shengxiao": "猪",
    "canggan": {"年柱": ["壬", "甲"], "月柱": ["庚", "壬", "戊"]},
    "shishen_gan": {"年柱": "劫财", "月柱": "比肩", "日柱": "日主", "时柱": "正官"},
    "shishen_zhi": {"年柱": ["偏印"], "月柱": ["七杀"], "日柱": ["正印"], "时柱": ["正财"]},
    "nayin": {"年柱": "山头火", "月柱": "泉中水", "日柱": "海中金", "时柱": "路旁土"},
    "wuxing": {"木": 3, "火": 0, "土": 2, "金": 2, "水": 1},
    "wuxing_missing": ["火"],
    "qiyun": {"years": 3, "months": 2, "days": 1, "forward": True},
    "dayun": [{"start_year": 1998, "start_age": 4, "ganzhi": "乙酉"}],
    "current_dayun": {"start_year": 2018, "start_age": 24, "ganzhi": "丁亥"},
}


HITS = [
    {"chunk_id": 101, "text": "甲木参天，脱胎要火。",
     "meta": {"book": "滴天髓", "volume": "上", "chapter": "天干"}},
]

READING = {
    "kind": "bazi",
    "summary": "日主甲木，盘里缺火。",
    "sections": [{"title": "性格", "content": "甲木喜疏泄 [1]。"}],
    "disclaimer": "仅供文化参考。",
    "parse_error": False,
    "citations_chunk_ids": [101],
    "citation_map": [{"marker": 1, "chunk_id": 101}],
    "invalid_citations": [],
    "retrieved_chunk_ids": [101],
}


# ---------- route / prepare ----------

def test_route_read_requires_valid_chart():
    assert orchestrator.route("read", CHART) == "read"
    assert orchestrator.route("ask", None) == "ask"
    assert orchestrator.route("ask", CHART) == "ask"
    with pytest.raises(orchestrator.ChartMissing):
        orchestrator.route("read", None)
    with pytest.raises(orchestrator.ChartMissing):
        orchestrator.route("read", {"kind": "bazi", "day_master": "甲木"})


def test_prepare_normalizes_and_trims_question():
    ctx = orchestrator.prepare(CHART, question="   ", history=[{"role": "user", "content": "x"}],
                               memories=[{"kind": "fact", "key": "job", "value": "正在求职"}])
    assert ctx.task == "ask"
    assert ctx.chart is CHART          # normalize 对合法盘原样返回
    assert ctx.question is None        # 空白问题不塞进 prompt
    assert len(ctx.history) == 1 and len(ctx.memories) == 1
    assert ctx.kind == "bazi"


def test_prepare_drops_invalid_chart_for_ask():
    ctx = orchestrator.prepare({"kind": "ziwei"}, task="ask")
    assert ctx.chart is None


def test_prepare_read_without_chart_raises():
    with pytest.raises(orchestrator.ChartMissing):
        orchestrator.prepare(None, task="read")


# ---------- read ----------

def _fake_read(chart, **kwargs):
    return dict(READING)


def test_read_shape_and_markdown(monkeypatch):
    monkeypatch.setattr(orchestrator.interpret, "read", _fake_read)
    ctx = orchestrator.prepare(CHART, task="read")
    out = orchestrator.read(ctx)

    assert out["kind"] == "read"
    assert out["task"] == "read"
    # Run.mode 只认 rag/agent/multi，「解读」由 task 表达
    assert out["mode"] == "rag"
    assert out["answer"] == "日主甲木，盘里缺火。\n\n## 性格\n\n甲木喜疏泄 [1]。\n\n仅供文化参考。"
    assert out["sections"] == READING["sections"]
    assert out["disclaimer"] == "仅供文化参考。"
    assert out["chart_digest"].startswith("八字")
    assert out["citation_map"] == [{"marker": 1, "chunk_id": 101}]
    # 追问是模板出的，零模型调用
    assert out["followups"]
    assert all("text" in item for item in out["followups"])


def test_read_forwards_history_and_memories(monkeypatch):
    seen = {}

    def fake_read(chart, **kwargs):
        seen.update(kwargs)
        seen["chart"] = chart
        return dict(READING)

    monkeypatch.setattr(orchestrator.interpret, "read", fake_read)
    memories = [{"kind": "fact", "key": "job", "value": "正在准备求职面试"}]
    ctx = orchestrator.prepare(CHART, history=[{"role": "user", "content": "上次聊过"}],
                               memories=memories, task="read")
    out = orchestrator.read(ctx, api_key="k", top_k=3)

    assert seen["chart"] is CHART
    assert seen["history"] == [{"role": "user", "content": "上次聊过"}]
    assert seen["memories"] == memories
    assert seen["api_key"] == "k"
    assert seen["top_k"] == 3
    # 记忆追问排在最前
    assert out["followups"][0]["why"] == "memory:job"


def test_read_without_chart_raises():
    with pytest.raises(orchestrator.ChartMissing):
        orchestrator.read(orchestrator.TurnContext())


def test_memory_text_can_never_become_a_citation():
    """模型若把记忆里的文字标成 [2]，只能落进 invalid，不会映射出 chunk。"""
    data = {"citations": [1, 2], "summary": "你提过「正在准备求职面试」[2]"}
    out = interpret._attach_citations(data, HITS)
    assert out["citations_chunk_ids"] == [101]
    assert out["citation_map"] == [{"marker": 1, "chunk_id": 101}]
    assert out["invalid_citations"] == [2]


def test_attach_followups_is_in_place():
    result = {"answer": "a"}
    returned = orchestrator.attach_followups(result, CHART, None, None)
    assert returned is result
    assert result["followups"]
    # 没有盘就不带「这张盘」的追问
    assert orchestrator.attach_followups({"answer": "a"}, None)["followups"] == []
