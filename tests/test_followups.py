# -*- coding: utf-8 -*-
"""追问模板：零模型调用，只从盘面真实字段与已确认记忆里拼问句。

守的几条：
1. 没有合法盘面就不出「结合这张盘」的追问；
2. 记忆只取已确认的 fact，且长度、换行都受限——pending 与偏好不当事实用；
3. 刚问过的话不再重复提；
4. 每一条都是问句，不回显成结论。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import followups  # noqa: E402


BAZI = {
    "kind": "bazi",
    "sizhu": {"年柱": "乙亥", "月柱": "甲申", "日柱": "甲子", "时柱": "辛未"},
    "day_master": "甲木",
    "wuxing_missing": ["火"],
    "current_dayun": {"ganzhi": "丁亥"},
}

TAROT = {
    "kind": "tarot",
    "spread": "three",
    "cards": [
        {"name": "愚者", "position": "", "orientation": "正位"},
        {"name": "女祭司", "position": "现在", "orientation": "逆位"},
    ],
}


def test_no_chart_no_chips():
    assert followups.suggest(None) == []
    assert followups.suggest("八字") == []
    assert followups.suggest({}) == []


def test_bazi_chips_come_from_real_fields():
    out = followups.suggest(BAZI)
    assert 1 <= len(out) <= followups.MAX_ITEMS
    texts = [item["text"] for item in out]
    joined = "".join(texts)
    assert "丁亥" in joined          # 当前大运
    assert "甲木" in joined          # 日主
    assert "缺火" in joined          # 五行缺
    for item in out:
        assert item["text"].endswith(("？",))     # 是问句
        assert item["why"].startswith("chart:")   # 依据标签


def test_chip_never_invents_fields():
    """盘里没有的大运不提：模板只读现有字段。"""
    bare = {"kind": "bazi", "sizhu": {"日柱": "甲子"}}
    for item in followups.suggest(bare):
        assert "大运" not in item["text"]


def test_confirmed_fact_memory_comes_first():
    memories = [
        {"kind": "preference", "key": "preferred_book", "value": "《三命通会》"},
        {"kind": "fact", "key": "job", "value": "正在准备求职面试"},
    ]
    out = followups.suggest(BAZI, memories)
    assert out[0]["why"] == "memory:job"
    assert "正在准备求职面试" in out[0]["text"]


def test_only_confirmed_short_facts_are_used():
    memories = [
        {"kind": "preference", "key": "a", "value": "以后优先查三命通会"},
        {"kind": "fact", "key": "short", "value": "在求职"},          # 太短
        {"kind": "fact", "key": "long", "value": "很" * 41},          # 太长
        {"kind": "fact", "key": "multiline", "value": "第一行\n第二行"},
    ]
    out = followups.suggest(BAZI, memories)
    assert all(not item["why"].startswith("memory:") for item in out)


def test_pending_value_never_leaks():
    """ORM 行上 pending_value 未确认：只认 value，不认 pending。"""
    class Row:
        kind = "fact"
        key = "job"
        value = "正在准备求职面试"
        pending_value = "已经拿到 offer"

    out = followups.suggest(BAZI, [Row()])
    joined = "".join(item["text"] for item in out)
    assert "正在准备求职面试" in joined
    assert "拿到 offer" not in joined


def test_limit_is_respected():
    assert len(followups.suggest(BAZI, limit=1)) == 1
    assert len(followups.suggest(BAZI, limit=2)) == 2
    out = followups.suggest(
        BAZI,
        [{"kind": "fact", "key": "job", "value": "正在准备求职面试"}],
        limit=1,
    )
    assert out == [{"text": "你提过「正在准备求职面试」，要不要结合这张盘具体说说？",
                    "why": "memory:job"}]


def test_question_just_asked_is_not_repeated():
    out = followups.suggest(BAZI, question="日主甲木的性格底色怎么理解？")
    assert all("日主甲木" not in item["text"] for item in out)


def test_tarot_without_position_still_readable():
    out = followups.suggest(TAROT)
    texts = [item["text"] for item in out]
    assert "「愚者」这张牌怎么解读？" in texts
    assert "这几张牌之间有什么呼应？" in texts


def test_physiognomy_uses_self_reported_features():
    card = {
        "kind": "physiognomy",
        "subject": "面相",
        "features": {"脸型": "方脸", "眉形": "剑眉"},
    }
    texts = [item["text"] for item in followups.suggest(card)]
    assert any("方脸" in text for text in texts)
