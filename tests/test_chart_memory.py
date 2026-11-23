# -*- coding: utf-8 -*-
"""盘面摘要与「此前看过的盘」：只存认盘字段，绝不带出生信息。

合规边界（用户 B 点拍板）：盘面落库只存「参数 + 摘要」。
摘要本身也不能把出生时刻、经纬度带出去——那是可识别到个人的信息。
"""
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import chart_memory  # noqa: E402
from fortune.bazi import paipan  # noqa: E402


BAZI = {
    "kind": "bazi",
    "sizhu": {"年柱": "乙亥", "月柱": "甲申", "日柱": "甲子", "时柱": "辛未"},
    "day_master": "甲木",
    "wuxing_missing": ["火"],
    "current_dayun": {"ganzhi": "丁亥"},
}


def test_bazi_digest_keeps_recognition_fields():
    digest = chart_memory.summarize(BAZI)
    assert digest.startswith("八字")
    assert "乙亥 甲申 甲子 辛未" in digest
    assert "甲木" in digest
    assert "缺火" in digest
    assert "丁亥" in digest
    assert len(digest) <= chart_memory.MAX_CHARS


def test_real_chart_never_leaks_birth_input():
    """真实排盘结果里有 input（出生日期/钟点/性别），摘要一个字都不能带。"""
    chart = paipan(1995, 8, 20, 14, 30, "male")
    digest = chart_memory.summarize(chart)
    assert digest
    solar = str(chart["input"]["solar"]).strip()
    assert solar and solar not in digest
    for field in ("year", "month", "day", "hour", "minute"):
        value = chart["input"].get(field)
        if value is None:
            continue
        # 单独的数字可能巧合出现在四柱里，只检查带上下文的出生日期串。
        assert "%d-%02d-%02d" % (
            chart["input"]["year"], chart["input"]["month"], chart["input"]["day"]
        ) not in digest


def test_other_kinds_have_digests():
    astro = {"kind": "astro", "asc": {"sign": "狮子"},
             "planets": [{"name": "太阳", "sign": "处女"},
                         {"name": "月亮", "sign": "双鱼"}]}
    assert chart_memory.summarize(astro).startswith("星盘")
    assert "上升狮子" in chart_memory.summarize(astro)

    tarot = {"kind": "tarot", "spread": "three",
             "cards": [{"name": "愚者", "orientation": "正位"}]}
    text = chart_memory.summarize(tarot)
    assert text.startswith("塔罗") and "愚者 正位" in text

    name = {"kind": "name", "full": "李明", "sancai": {"combo": "木火土"},
            "wuge": {"ren": {"num": 16}}}
    text = chart_memory.summarize(name)
    assert "李明" in text and "三才木火土" in text and "人格16" in text

    face = {"kind": "physiognomy", "subject": "面相",
            "features": {"脸型": "方脸", "眉形": "剑眉"}}
    assert chart_memory.summarize(face) == "面相 · 2 项自述特征"


def test_invalid_chart_is_empty():
    assert chart_memory.summarize(None) == ""
    assert chart_memory.summarize("八字") == ""
    assert chart_memory.summarize({"kind": "ziwei"}) == ""


def test_long_digest_is_truncated():
    big = dict(BAZI)
    big["sizhu"] = {k: "甲子" * 200 for k in BAZI["sizhu"]}
    assert len(chart_memory.summarize(big)) <= chart_memory.MAX_CHARS


def test_history_block_header_and_limit():
    records = [
        {"chart_digest": "八字 · 四柱 甲子", "created_at": "2026-11-20"},
        {"chart_digest": ""},                       # 空摘要跳过
        {"digest": "星盘 · 上升狮子"},              # 老字段名也认
        {"chart_digest": "塔罗 · 三张"},
        {"chart_digest": "姓名 · 李明"},
        {"chart_digest": "手相 · 2 项自述特征"},
        {"chart_digest": "多出来的第六条"},
    ]
    block = chart_memory.history_block(records)
    lines = block.splitlines()
    assert lines[0] == "【此前看过的盘（只用于认出用户在说哪张盘，不作为回答证据）】"
    assert "2026-11-20 八字 · 四柱 甲子" in block
    assert "姓名 · 李明" in block
    assert "多出来的第六条" not in block
    assert len(lines) == 1 + chart_memory.MAX_RECORDS


def test_history_block_accepts_orm_rows():
    rows = [SimpleNamespace(chart_digest="八字 · 四柱 甲子",
                            created_at=datetime(2026, 11, 20, 9, 30))]
    block = chart_memory.history_block(rows)
    assert "2026-11-20 八字 · 四柱 甲子" in block


def test_history_block_empty_when_nothing_usable():
    assert chart_memory.history_block([]) == ""
    assert chart_memory.history_block([{"chart_digest": ""}]) == ""
    assert chart_memory.history_block(None) == ""
