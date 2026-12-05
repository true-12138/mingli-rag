# -*- coding: utf-8 -*-
"""用户档案：排盘/测字记录要能让助手答出「我记得你」。

用户报的问题：记忆页里有排盘、测字记录，问「你还记得我吗」却答不记得。
根因是聊天链路只传了 user_memories（要用户说「记住」才写），从没把
chart_records 传进 prompt。这组用例锁住修好后的接线：

- `profile_block` 带得出姓名、公历生日、出生地；
- `chat_reply` / `rag._delegate` 收得到 records；
- 「今日运势」没带盘时用落库参数重算八字盘；
- 「你还记得我吗」不被当成「拿盘问古籍」。
"""
import json
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import chart_memory  # noqa: E402
import chat_reply  # noqa: E402
import daily  # noqa: E402
import lanes  # noqa: E402
import rag  # noqa: E402
from fortune.bazi import paipan  # noqa: E402

BAZI_PARAMS = {
    "year": 1995, "month": 8, "day": 20,
    "hour": 14, "minute": 30, "gender": "male",
}

RECORDS = [
    {
        "kind": "bazi",
        "chart_digest": "八字 · 四柱 乙亥 甲申 甲子 辛未 · 日主甲木",
        "created_at": "2026-11-20",
        "params_json": json.dumps(BAZI_PARAMS),
    },
    {
        "kind": "name",
        "chart_digest": "姓名 · 李明 · 三才木火土",
        "params_json": json.dumps({"surname": "李", "given": "明"}),
    },
    {
        "kind": "astro",
        "chart_digest": "星盘 · 上升狮子",
        "params_json": json.dumps({
            "solar": "1995-08-20T14:30", "tz": "Asia/Shanghai",
            "lat": 22.5, "lon": 114.0, "city": "深圳",
        }),
    },
]


def test_profile_block_carries_identity():
    block = chart_memory.profile_block(RECORDS)
    lines = block.splitlines()
    assert lines[0] == chart_memory.PROFILE_HEAD
    assert "不是古籍证据" in lines[0]
    assert "1995年8月20日 14:30 男" in block
    assert "四柱 乙亥 甲申 甲子 辛未" in block
    assert "李明" in block
    assert "出生地 深圳" in block


def test_profile_block_is_bounded_and_empty_without_records():
    assert chart_memory.profile_block([]) == ""
    assert chart_memory.profile_block(None) == ""
    many = [
        {"kind": "tarot", "chart_digest": "塔罗 · 第%d条" % i}
        for i in range(chart_memory.MAX_PROFILE_RECORDS + 4)
    ]
    block = chart_memory.profile_block(many)
    # 光有一次性记录时，只留一行次数概括，不逐条念牌面
    assert len(block.splitlines()) == 2
    assert "塔罗 %d 次" % len(many) in block
    assert "第0条" not in block


def test_identity_records_win_over_recent_tarot():
    """当天抽几组牌，不能把生日、四柱挤出档案，也不能念牌面。"""
    cards = [
        {"kind": "tarot", "chart_digest": "塔罗 · 正义正位、宝剑4正位",
         "created_at": "2026-11-23", "params_json": "{}"}
        for _ in range(3)
    ]
    block = chart_memory.profile_block(cards + RECORDS)
    assert "1995年8月20日 14:30 男" in block
    assert "李明" in block
    assert "正义正位" not in block
    assert "塔罗 3 次（最近 2026-11-23）" in block
    assert block.splitlines()[-1].startswith("- 一次性记录")


def test_profile_block_collapses_duplicate_identity_records():
    dup = [RECORDS[0], dict(RECORDS[0], created_at="2026-11-01")]
    block = chart_memory.profile_block(dup)
    assert sum(1 for line in block.splitlines() if line.startswith("- 八字")) == 1


def test_profile_block_accepts_orm_rows():
    row = SimpleNamespace(
        kind="bazi",
        chart_digest="八字 · 四柱 甲子",
        created_at=datetime(2026, 11, 20, 9, 30),
        params_json=json.dumps({"year": 1990, "month": 5, "day": 15, "gender": "female"}),
    )
    block = chart_memory.profile_block([row])
    assert "1990年5月15日" in block
    assert "女" in block
    assert "2026-11-20" in block


def test_rebuild_bazi_uses_saved_params():
    chart = chart_memory.rebuild_bazi(RECORDS)
    expected = paipan(1995, 8, 20, 14, 30, "male")
    assert chart["kind"] == "bazi"
    assert chart["sizhu"] == expected["sizhu"]
    assert chart["day_master"] == expected["day_master"]


def test_rebuild_bazi_ignores_broken_records():
    assert chart_memory.rebuild_bazi([]) is None
    assert chart_memory.rebuild_bazi(None) is None
    assert chart_memory.rebuild_bazi([
        {"kind": "bazi", "chart_digest": "八字 · 坏数据", "params_json": "{not json"},
    ]) is None


# ---------- 接线：records 要真的进 prompt ----------


def test_chat_prompt_includes_user_profile(monkeypatch):
    import tool_loop

    seen = {}

    def fake_run(messages, **kwargs):
        seen["messages"] = messages
        return "记得：你排过一张八字盘，也测过「李明」这个名字。", messages, 1

    monkeypatch.setattr(tool_loop, "run", fake_run)
    out = chat_reply.answer("你还记得我吗", api_key="test-key",
                            chart_records=RECORDS)
    assert out["can_answer"] is True
    joined = "\n".join(m["content"] for m in seen["messages"])
    assert "1995年8月20日 14:30 男" in joined
    assert "李明" in joined
    # 档案必须标明不是证据，不能拿去当古籍依据
    assert chart_memory.PROFILE_HEAD in joined


def test_chat_prompt_without_records_has_no_profile(monkeypatch):
    import tool_loop

    seen = {}

    def fake_run(messages, **kwargs):
        seen["messages"] = messages
        return "好的。", messages, 1

    monkeypatch.setattr(tool_loop, "run", fake_run)
    chat_reply.answer("帮我写一句祝福", api_key="test-key")
    joined = "\n".join(m["content"] for m in seen["messages"])
    assert chart_memory.PROFILE_HEAD not in joined


def test_rag_delegates_records_to_chat_lane(monkeypatch):
    got = {}

    def fake_chat(question, *, history=None, memories=None, chart_records=None,
                  api_key=None, now=None):
        got["records"] = chart_records
        return {"answer": "记得。", "can_answer": True, "citations": [],
                "llm_calls": 1, "lane": "chat"}

    monkeypatch.setattr(chat_reply, "answer", fake_chat)
    out = rag.answer("你还记得我吗", api_key="test-key", chart_records=RECORDS)
    assert out["lane"] == lanes.CHAT
    assert got["records"] == RECORDS


def test_daily_without_chart_uses_saved_bazi(monkeypatch):
    seen = {}

    def fake_daily(question, **kwargs):
        seen.update(kwargs)
        return {"answer": "今日辛丑。", "can_answer": True, "citations": [],
                "llm_calls": 1}

    monkeypatch.setattr(daily, "answer", fake_daily)
    out = rag.answer("今日运势如何", api_key="test-key", chart_records=RECORDS)
    assert out["lane"] == lanes.DAILY
    assert (seen.get("chart") or {}).get("kind") == "bazi"


# ---------- 路由：记忆问题不是「拿盘问古籍」 ----------


@pytest.mark.parametrize("question", [
    "你还记得我吗",
    "你记得我的生日吗",
    "我是谁",
    "我叫什么",
    "我的八字是什么",
    "我上次那张盘是什么",
])
def test_memory_questions_route_to_chat_even_with_chart(question):
    info = lanes.route(question, chart={"kind": "bazi", "day_master": "甲"})
    assert info["lane"] == lanes.CHAT


def test_classical_question_with_chart_stays_rag():
    info = lanes.route("我这盘怎么样", chart={"kind": "bazi", "day_master": "甲"})
    assert info["lane"] == lanes.RAG
