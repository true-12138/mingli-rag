# -*- coding: utf-8 -*-
"""对话式测算：槽位解析、问下一格、合盘与特征卡的边界。

这里不验证“算得准不准”（命理没有可证伪的答案），只验证产品承诺：
- 用户不用填表，一句一句把槽位补齐；
- 八字只问到城市，经纬度由服务端解析；
- 「不确定城市」不挡路，但必须留下警告；
- 客户端带回的面相特征只认词表内的词；
- 三个体系的合盘都给出结构一致的分数与四个维度。
"""
import sys
from datetime import timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import chat_reply
import daily
import reading_flow
import vision
from fortune.astro import natal_chart
from fortune.compat import _branch_score, compatibility
from fortune.name import build as build_name

BOTH_SLOTS = {
    "a": {
        "year": 1995, "month": 8, "day": 20,
        "hour": 14, "minute": 30, "hour_known": True,
        "gender": "male", "city": "北京",
    },
    "b": {
        "year": 1996, "month": 3, "day": 12,
        "hour": 9, "minute": 0, "hour_known": True,
        "gender": "female", "city": "上海",
    },
}

FAKE_READING = {
    "summary": "先说结论：整体中等，需要磨合。",
    "sections": [{"title": "相处", "content": "把话说明白，比猜对方在想什么有用。"}],
    "basis": "《三命通会》卷三：日支相冲者，宜缓不宜急。[1]",
    "disclaimer": "内容仅供文化参考。",
    "citations_chunk_ids": [11],
    "citation_map": [{"marker": 1, "chunk_id": 11}],
    "invalid_citations": [],
    "retrieved_chunk_ids": [11],
}


@pytest.fixture()
def fake_read(monkeypatch):
    """解读必须走模型；单测里换成固定结构，只测流程。"""
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    calls = []

    def read(chart, question=None, user_note=None, api_key=None, **kwargs):
        calls.append({
            "chart": chart, "question": question, "note": user_note,
            "memories": kwargs.get("memories"),
            "history": kwargs.get("history"),
            "chart_records": kwargs.get("chart_records"),
        })
        return dict(FAKE_READING)

    monkeypatch.setattr(reading_flow.interpret, "read", read)
    return calls


# ---------- 槽位解析 ----------

def test_need_intent_when_message_has_no_clue():
    result = reading_flow.step("你好")
    assert result["status"] == "need_intent"
    assert {option["value"] for option in result["options"]} == set(reading_flow.INTENTS)


def test_open_question_without_keywords_goes_to_chat(monkeypatch):
    """手打的开放式问题不能再被「想先问哪一类？」挡回来。"""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    seen = []

    def fake_chat(question, **kwargs):
        seen.append({"question": question, **kwargs})
        return {"answer": "「伤官见官」是传统命理里的说法，讲的是格局与官星的关系。"}

    monkeypatch.setattr(chat_reply, "answer", fake_chat)
    history = [{"role": "user", "content": "今天运势"}]
    memories = [{"kind": "fact", "key": "birth_time", "value": "1995 年 8 月 20 日"}]
    result = reading_flow.step(
        "「伤官见官」到底什么意思？", history=history, memories=memories,
    )
    assert result["status"] == "chat"
    assert result["intent"] == "chat"
    assert "伤官见官" in result["message"]
    assert seen[0]["question"] == "「伤官见官」到底什么意思？"
    assert seen[0]["history"] == history
    assert seen[0]["memories"] == memories


def test_chat_followup_with_carried_intent_keeps_chatting(monkeypatch):
    """上一轮是 chat 时前端会把 intent='chat' 带回来，追问不能退回 need_intent。"""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")

    def fake_chat(question, **kwargs):
        return {"answer": "两者不一样，伤官佩印多了印星来制。"}

    monkeypatch.setattr(chat_reply, "answer", fake_chat)
    result = reading_flow.step("那和伤官佩印有什么区别", intent="chat")
    assert result["status"] == "chat"
    assert result["intent"] == "chat"


def test_chat_intent_yields_when_new_message_hits_a_feature():
    result = reading_flow.step("帮我看看财运", intent="chat")
    assert result["status"] == "choose_system"
    assert result["intent"] == "wealth"


def test_empty_message_still_asks_for_intent():
    result = reading_flow.step("", intent="chat")
    assert result["status"] == "need_intent"


def test_relation_intent_asks_love_or_friendship():
    result = reading_flow.step("想看看", intent="relation")
    assert result["status"] == "choose_relation"
    assert result["intent"] == "relation"


def test_friend_words_choose_friendship_without_extra_turn():
    result = reading_flow.step("帮我看看和朋友合不合", intent="relation")
    assert result["status"] == "choose_system"
    assert result["relation"] == "friendship"


def test_bazi_only_asks_for_city_not_coordinates():
    result = reading_flow.step(
        "我是1995年8月20日下午2点出生的，男",
        intent="chart",
        system="bazi",
    )
    assert result["status"] == "need_input"
    assert result["field"] == "city"
    assert "城市" in result["message"]
    assert "经纬度" in result["message"]


def test_city_answer_is_accepted_and_flow_continues(fake_read):
    slots = {
        "a": {
            "year": 1995, "month": 8, "day": 20,
            "hour": 14, "minute": 30, "hour_known": True,
            "gender": "male",
        }
    }
    result = reading_flow.step(
        "北京", intent="chart", system="bazi", slots=slots, person="a",
    )
    assert result["status"] == "ready"
    assert result["warnings"] == []
    assert result["system"] == "bazi"
    assert "【依据】" in result["answer"]
    assert result["citations_chunk_ids"] == [11]


def test_unknown_city_does_not_block_but_warns(fake_read):
    slots = {
        "a": {
            "year": 1995, "month": 8, "day": 20,
            "hour": 14, "minute": 30, "hour_known": True,
            "gender": "male", "city": "洛水镇",
        }
    }
    result = reading_flow.step(
        "", intent="chart", system="bazi", slots=slots, person="a",
    )
    assert result["status"] == "ready"
    assert any("洛水镇" in note for note in result["warnings"])


def test_unknown_city_choice_sets_warning_for_astro(fake_read):
    slots = {
        "a": {
            "year": 1995, "month": 8, "day": 20,
            "hour": 14, "minute": 30, "hour_known": True,
            "gender": "male",
        }
    }
    result = reading_flow.step(
        "不确定", intent="chart", system="astro", slots=slots, person="a",
    )
    assert result["status"] == "ready"
    assert result["warnings"] == ["你：出生城市不确定，上升和宫位按北京计算。"]


def test_time_uncertain_falls_back_to_noon():
    result = reading_flow.step(
        "1995年8月20日", intent="chart", system="bazi",
    )
    assert result["status"] == "need_input"
    assert result["field"] == "time"
    follow = reading_flow.step(
        "不记得", intent="chart", system="bazi", slots=result["slots"], person="a",
    )
    assert follow["status"] == "need_input"
    assert follow["field"] == "gender"


def test_name_flow_needs_no_birth_time(fake_read):
    result = reading_flow.step("我叫李明", intent="chart", system="name")
    assert result["status"] == "ready"
    assert result["system"] == "name"
    assert result["followups"]


def test_two_people_dates_in_one_sentence_are_split(fake_read):
    slots = {
        "a": {
            "year": 1995, "month": 8, "day": 20,
            "hour": 14, "minute": 30, "hour_known": True,
            "gender": "male", "city": "北京",
        }
    }
    result = reading_flow.step(
        "对方是1996年3月12日上午9点，女，上海",
        intent="relation", relation="love", system="bazi", slots=slots, person="b",
    )
    assert result["status"] == "ready"
    assert result["relation"] == "love"


# ---------- 每日运势 ----------

def test_daily_answers_without_asking_for_system(monkeypatch):
    """点「每日运势」不该先被问八字/星盘/姓名；历法事实谁都能算。"""
    calls = []

    def fake_answer(question, **kwargs):
        calls.append({"question": question, **kwargs})
        return {
            "answer": "今天日主受生，适合把拖了两天的小事收尾。",
            "daily": {"date": "2026年11月29日 星期日", "ganzhi": "丙子月 丁未日"},
            "disclaimer": "内容仅供文化参考。",
        }

    monkeypatch.setattr(daily, "answer", fake_answer)
    result = reading_flow.step("今天运势怎么样", intent="daily")
    assert result["status"] == "ready"
    assert result["intent"] == "daily"
    assert result["answer"] == "今天日主受生，适合把拖了两天的小事收尾。"
    assert result["citations_chunk_ids"] == []
    assert calls[0]["question"] == "今天运势怎么样"


def test_daily_tomorrow_uses_tomorrow_calendar(monkeypatch):
    seen = []

    def fake_answer(question, **kwargs):
        seen.append(kwargs.get("now"))
        return {"answer": "明天再说。", "daily": {}, "disclaimer": ""}

    monkeypatch.setattr(daily, "answer", fake_answer)
    reading_flow.step("明天运势如何", intent="daily")
    assert seen[0] is not None
    assert seen[0].date() == daily._now().date() + timedelta(days=1)


def test_daily_uses_stored_chart_when_slots_absent(monkeypatch):
    """只问「今日运势」、没带槽位时，用落库参数重算日主，而不是每次从零。"""
    records = [{
        "kind": "bazi",
        "params": {
            "year": 1995, "month": 8, "day": 20, "hour": 14,
            "minute": 30, "gender": "male", "city": "北京",
        },
        "digest": "八字 · 乙亥 甲申 丙子 乙未",
    }]
    seen = []

    def fake_answer(question, **kwargs):
        seen.append(kwargs.get("chart"))
        return {"answer": "按你的日主看。", "daily": {}, "disclaimer": ""}

    monkeypatch.setattr(daily, "answer", fake_answer)
    result = reading_flow.step("今日运势", intent="daily", chart_records=records)
    assert result["status"] == "ready"
    assert seen[0] and seen[0].get("kind") == "bazi"


# ---------- 记忆问题 ----------

def test_memory_question_is_answered_instead_of_asking_again(monkeypatch):
    """用户点过每日运势再问「你忘了我吗」，必须直答档案，不能再问口径。"""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    seen = []

    def fake_chat(question, **kwargs):
        seen.append({"question": question, **kwargs})
        return {"answer": "记得，你 1995 年 8 月 20 日出生在北京，我之前给你排过八字。"}

    monkeypatch.setattr(chat_reply, "answer", fake_chat)
    memories = [{"kind": "fact", "key": "birth_time", "value": "我的出生时间：1995 年 8 月 20 日，男，出生在北京"}]
    result = reading_flow.step(
        "你忘了我吗", intent="daily", memories=memories,
        history=[{"role": "user", "content": "每日运势"}],
    )
    assert result["status"] == "chat"
    assert "记得" in result["message"]
    assert "哪种方式" not in result["message"]
    assert seen[0]["memories"] == memories
    assert seen[0]["history"] == [{"role": "user", "content": "每日运势"}]


def test_memory_question_without_key_recalls_profile_text(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    memories = [{"kind": "fact", "key": "birth_time", "value": "我的出生时间：1995 年 8 月 20 日"}]
    result = reading_flow.step("你还记得我吗", intent="daily", memories=memories)
    assert result["status"] == "chat"
    assert "1995 年 8 月 20 日" in result["message"]
    assert "哪种方式" not in result["message"]


def test_memory_question_with_empty_profile_is_honest(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    result = reading_flow.step("你忘了我吗", intent="daily")
    assert result["status"] == "chat"
    assert "还没有存到你的出生信息" in result["message"]


def test_unrelated_followup_after_daily_goes_to_chat(monkeypatch):
    """运势答完后问「你是谁」，不能再拿今天的黄历顶；接日常对话。"""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    daily_calls = []
    chat_calls = []

    def fake_daily(question, **kwargs):
        daily_calls.append(question)
        return {"answer": "今日运势", "daily": {}, "disclaimer": ""}

    def fake_chat(question, **kwargs):
        chat_calls.append(question)
        return {"answer": "我是「问古」，可以陪你看八字、聊日常。"}

    monkeypatch.setattr(daily, "answer", fake_daily)
    monkeypatch.setattr(chat_reply, "answer", fake_chat)
    result = reading_flow.step("你是谁", intent="daily")
    assert result["status"] == "chat"
    assert "问古" in result["message"]
    assert daily_calls == []
    assert chat_calls == ["你是谁"]


def test_followup_with_complete_chart_stays_with_the_chart(fake_read):
    """有完整盘面时，笼统追问仍按这张盘解读，不退化成日常闲聊。"""
    slots = {"a": dict(BOTH_SLOTS["a"])}
    result = reading_flow.step(
        "我最近工作怎么样", intent="daily", system="bazi", slots=slots,
    )
    assert result["status"] == "ready"
    assert result["intent"] == "chart"
    assert fake_read[-1]["question"] == "我最近工作怎么样"


# ---------- 追问 ----------

def test_followup_text_becomes_question_and_does_not_rewrite_slots(fake_read):
    slots = {"a": dict(BOTH_SLOTS["a"])}
    result = reading_flow.step(
        "2027年3月1日适合换工作吗", intent="chart", system="bazi", slots=slots,
    )
    assert result["status"] == "ready"
    # 整句就是这次的问题，不能每轮都退回默认问题。
    assert fake_read[-1]["question"] == "2027年3月1日适合换工作吗"
    # 问题里的日期不能被当成新的出生日期。
    assert result["slots"]["a"]["year"] == 1995
    assert result["slots"]["a"]["month"] == 8
    assert result["slots"]["a"]["day"] == 20


def test_ready_echoes_slots_so_frontend_keeps_them(fake_read):
    slots = {"a": dict(BOTH_SLOTS["a"])}
    result = reading_flow.step("", intent="chart", system="bazi", slots=slots)
    assert result["status"] == "ready"
    assert result["slots"]["a"]["city"] == "北京"
    assert result["chart_kind"] == "bazi"


# ---------- 合盘 ----------

def test_relation_needs_both_people(fake_read):
    slots = {"a": dict(BOTH_SLOTS["a"])}
    result = reading_flow.step(
        "", intent="relation", relation="love", system="bazi", slots=slots, person="a",
    )
    assert result["status"] == "need_input"
    assert result["person"] == "b"
    assert result["field"] == "date"


def test_relation_ready_returns_compat_digest(fake_read):
    result = reading_flow.step(
        "", intent="relation", relation="love", system="bazi",
        slots={key: dict(value) for key, value in BOTH_SLOTS.items()}, person="b",
    )
    assert result["status"] == "ready"
    assert result["system"] == "bazi"
    assert "合盘" in result["chart_digest"]
    # 合盘的回答里必须带两个人的盘，而不是只算一个人
    assert set(fake_read[-1]["chart"]["people"]) == {"a", "b"}


@pytest.mark.parametrize("system", ["bazi", "astro", "name"])
def test_compat_systems_share_the_same_shape(system):
    if system == "bazi":
        a, b = reading_flow._build_chart("bazi", BOTH_SLOTS["a"]), reading_flow._build_chart(
            "bazi", BOTH_SLOTS["b"],
        )
    elif system == "astro":
        a = natal_chart(1995, 8, 20, 14, 30, lat=39.9, lon=116.4, city="北京")
        b = natal_chart(1996, 3, 12, 9, 0, lat=31.23, lon=121.47, city="上海")
    else:
        a, b = build_name("李", "明"), build_name("王", "芳")
    chart = compatibility(system, a, b, subject="姻缘")
    assert chart["kind"] == "compat"
    assert chart["system"] == system
    assert 0 <= chart["score"] <= 100
    assert len(chart["dimensions"]) == 4
    assert chart["highlights"] and chart["frictions"]
    assert str(chart["score"]) in chart["summary"]


def test_compat_is_deterministic_and_system_is_checked():
    a, b = build_name("李", "明"), build_name("王", "芳")
    assert compatibility("name", a, b)["score"] == compatibility("name", a, b)["score"]
    with pytest.raises(ValueError):
        compatibility("tarot", a, b)


def test_bazi_compat_names_the_elements_both_lack():
    """两人都缺同一行时，摩擦项要写出缺的是哪几行。

    这里曾经把 ``len(ma & mb)`` 当成集合去 join，真实的双人合盘直接 TypeError。
    手写两张同缺「火」的盘，保证这条路径被走到。
    """
    a = {
        "sizhu": {"日柱": "癸未"},
        "wuxing": {"木": 3, "火": 0, "土": 4, "金": 2, "水": 3},
        "wuxing_missing": ["火"],
        "shengxiao": "猪",
    }
    b = {
        "sizhu": {"日柱": "甲子"},
        "wuxing": {"木": 4, "火": 0, "土": 2, "金": 1, "水": 3},
        "wuxing_missing": ["火"],
        "shengxiao": "鼠",
    }
    chart = compatibility("bazi", a, b, subject="友谊")
    assert any("火" in line and "都偏缺" in line for line in chart["frictions"])


def test_branch_pair_scoring_distinguishes_he_and_chong():
    he = _branch_score("子", "丑")
    chong = _branch_score("子", "午")
    assert he[1] == "六合" and chong[1] == "六冲"
    assert he[0] > chong[0]


# ---------- 面相 / 手相 ----------

def test_face_without_image_asks_for_upload():
    result = reading_flow.step("看看我的面相", intent="face")
    assert result["status"] == "need_image"
    assert result["upload"] == "face"
    assert result["quick_replies"] == ["怎么拍更准？"]


def test_vision_payload_accepts_only_known_features(fake_read):
    result = reading_flow.step(
        "",
        intent="face",
        vision_payload={
            "features": {"脸型": "面圆", "眉形": "我瞎写的", "耳形": "招风耳"},
            "notes": ["额头饱满"],
        },
    )
    assert result["status"] == "ready"
    chart = fake_read[-1]["chart"]
    assert chart["features"] == {"脸型": "面圆"}
    assert chart["note"] == "额头饱满"


def test_vision_payload_with_no_valid_feature_asks_again():
    result = reading_flow.step(
        "", intent="face", vision_payload={"features": {"脸型": "随便"}},
    )
    assert result["status"] == "need_image"


def test_palm_uses_palm_vocabulary(fake_read):
    result = reading_flow.step(
        "", intent="palm", vision_payload={"features": {"掌纹": "纹深", "脸型": "面圆"}},
    )
    assert result["status"] == "ready"
    assert fake_read[-1]["chart"]["features"] == {"掌纹": "纹深"}
    assert fake_read[-1]["chart"]["subject"] == "手相"


def test_vision_rejects_empty_or_oversized_image_without_loading_model():
    with pytest.raises(vision.VisionError):
        vision.analyze(b"", "face")
    with pytest.raises(vision.VisionError):
        vision.analyze(b"x" * (vision.MAX_IMAGE_BYTES + 1), "face")
