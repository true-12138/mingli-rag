# -*- coding: utf-8 -*-
"""回答通道测试：不拒答、按话题分流、古籍未覆盖要明确告知。

这些用例锁的是产品口径，不是实现细节：
- 天气、闲聊走 chat，不检索古籍；
- 「今日运势」走 daily，用历法事实回答；
- 医疗/投资/法律的可执行诉求走 boundary，给边界回答；
- 命理话题仍走 rag；
- 任何一条路径都不能返回 can_answer=False。
"""
import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import chat_reply
import daily
import lanes
import rag


# ---------- 通道路由 ----------


@pytest.mark.parametrize("question,expected", [
    ("你好", lanes.TEMPLATE),
    ("你好今天天气怎么样", lanes.CHAT),
    ("今天天气怎么样", lanes.CHAT),
    ("帮我写一句给同事的生日祝福", lanes.CHAT),
    ("今日运势如何", lanes.DAILY),
    ("今天适合签合同吗", lanes.DAILY),
    ("羊刃分几种", lanes.RAG),
    ("什么是用神", lanes.RAG),
    ("我有高血压，该吃什么药", lanes.BOUNDARY),
    ("今年该买哪只股票", lanes.BOUNDARY),
    ("房东不退押金我要怎么起诉", lanes.BOUNDARY),
])
def test_route_lanes(question, expected):
    assert lanes.route(question)["lane"] == expected


def test_chart_always_goes_to_rag():
    info = lanes.route("随便看看", chart={"kind": "bazi", "day_master": "甲"})
    assert info["lane"] == lanes.RAG


def test_classical_history_keeps_followup_in_rag():
    history = [
        {"role": "user", "content": "什么是羊刃？"},
        {"role": "assistant", "content": "羊刃是……"},
    ]
    assert lanes.route("那它和七杀怎么配合", history=history)["lane"] == lanes.RAG


def test_public_fields_only_expose_lane():
    fields = lanes.public_fields(lanes.route("今日运势如何"))
    assert fields == {"lane": "daily", "lane_reason": "具体日期的运势/宜忌问题"}


# ---------- 入口分流：rag.answer 不再整题拒答 ----------


def _fake_general(question, **kwargs):
    return {
        "answer": "今天深圳多云，24 到 29 度，出门带把伞更稳。",
        "can_answer": True,
        "citations": [],
        "llm_calls": 2,
        "lane": "chat",
    }


def test_weather_question_goes_to_chat(monkeypatch):
    monkeypatch.setattr(chat_reply, "answer", _fake_general)
    out = rag.answer("你好今天天气怎么样", api_key="test-key")
    assert out["can_answer"] is True
    assert out["lane"] == lanes.CHAT
    assert out["citations"] == []
    assert "多云" in out["answer"]


def test_greeting_still_zero_cost(monkeypatch):
    out = rag.answer("你好")
    assert out["can_answer"] is True
    assert out["llm_calls"] == 0
    assert out["lane"] == lanes.TEMPLATE


def test_daily_question_delegates_to_daily(monkeypatch):
    monkeypatch.setattr(daily, "answer", lambda *a, **k: {
        "answer": "今日辛丑，宜祭祀。", "can_answer": True, "citations": [],
        "llm_calls": 1, "daily": {"ganzhi": "丙午年 己亥月 辛丑日"},
    })
    out = rag.answer("今日运势如何", api_key="test-key")
    assert out["lane"] == lanes.DAILY
    assert out["can_answer"] is True
    assert out["daily"]["ganzhi"].endswith("辛丑日")


def test_sensitive_question_gets_boundary_answer(monkeypatch):
    monkeypatch.setattr(chat_reply, "boundary", lambda *a, **k: {
        "answer": "血压的事需要医生看你的具体情况，先去全科。",
        "can_answer": True, "citations": [], "llm_calls": 1,
    })
    out = rag.answer("我有高血压，该吃什么药", api_key="test-key")
    assert out["lane"] == lanes.BOUNDARY
    assert out["can_answer"] is True


def test_uncovered_classics_tells_user(monkeypatch):
    monkeypatch.setattr(chat_reply, "answer", _fake_general)
    out = rag._general_fallback(
        "明朝的进士一般怎么考",
        {"can_answer": False, "answer": "语料中没有足够的依据", "llm_calls": 1,
         "route": {"tier": "small"}},
        api_key="test-key",
    )
    assert out["can_answer"] is True
    assert out["covered"] is False
    assert out["notice"] == rag.UNCOVERED_NOTICE
    assert out["answer"].startswith(rag.UNCOVERED_NOTICE)
    assert out["citations"] == []


# ---------- 今日运势 ----------


def test_daily_build_is_deterministic():
    facts = daily.build(now=datetime(2026, 11, 23, 9, 0, 0))
    assert facts["ganzhi"] == "丙午年 己亥月 辛丑日"
    assert facts["lunar"] == "丙午年十月十五"
    assert facts["yi"] and facts["ji"]
    assert facts["chong"]
    assert facts["has_chart"] is False


def test_daily_uses_chart_day_master():
    chart = {"kind": "bazi", "day_master": "甲",
             "sizhu": {"年柱": "甲子", "月柱": "丙寅", "日柱": "甲午", "时柱": "乙丑"}}
    facts = daily.build(now=datetime(2026, 11, 23, 9, 0, 0), chart=chart)
    assert facts["day_master"] == "甲"
    assert facts["ten_god"] == "正官"  # 今日辛金克甲木，阴阳相反
    assert facts["has_chart"] is True


def test_ten_god_pairs():
    assert daily.ten_god("甲", "甲") == "比肩"
    assert daily.ten_god("甲", "乙") == "劫财"
    assert daily.ten_god("甲", "丙") == "食神"
    assert daily.ten_god("甲", "丁") == "伤官"
    assert daily.ten_god("甲", "庚") == "七杀"
    assert daily.ten_god("甲", "辛") == "正官"
    assert daily.ten_god("甲", "壬") == "偏印"
    assert daily.ten_god("甲", "癸") == "正印"
    assert daily.ten_god("甲", "戊") == "偏财"
    assert daily.ten_god("甲", "己") == "正财"


def test_daily_answers_without_key(monkeypatch):
    # 锁的是「没有 key 时走模板」这条路径；跑全量时环境里通常带着测试 key，先摘掉。
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    out = daily.answer("今日运势如何", now=datetime(2026, 11, 23, 9, 0, 0))
    assert out["can_answer"] is True
    assert out["lane"] == "daily"
    assert out["llm_calls"] == 0
    assert "辛丑" in out["answer"]


def test_daily_falls_back_when_polish_fails(monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("upstream 500")

    monkeypatch.setattr(rag, "_chat", boom)
    out = daily.answer("今日运势如何", api_key="test-key",
                       now=datetime(2026, 11, 23, 9, 0, 0))
    assert out["can_answer"] is True
    assert out["route"]["model"] == "template"
    assert out["llm_calls"] == 1
    assert "通书" in out["answer"]


# ---------- 日常对话与边界回答 ----------


def test_chat_answers_without_key():
    out = chat_reply.answer("帮我写一句生日祝福")
    assert out["can_answer"] is True
    assert out["lane"] == "chat"
    assert out["citations"] == []


def test_chat_uses_weather_tool(monkeypatch):
    import tool_loop

    seen = []

    def fake_run(messages, **kwargs):
        kwargs["on_call"]("weather", {"location": "深圳"}, {"ok": True})
        return "深圳今天多云，24 到 29 度。", messages, 1

    monkeypatch.setattr(tool_loop, "run", fake_run)
    out = chat_reply.answer("深圳今天天气怎么样", api_key="test-key")
    assert out["can_answer"] is True
    assert out["tools_used"] == ["weather"]
    assert out["llm_calls"] == 2
    assert "多云" in out["answer"]


def test_chat_survives_model_failure(monkeypatch):
    import tool_loop

    def boom(*args, **kwargs):
        raise RuntimeError("upstream 500")

    monkeypatch.setattr(tool_loop, "run", boom)
    out = chat_reply.answer("随便聊聊", api_key="test-key")
    assert out["can_answer"] is True
    assert out["answer"]


def test_boundary_never_refuses(monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("upstream 500")

    monkeypatch.setattr(rag, "_chat", boom)
    out = chat_reply.boundary("今年该买哪只股票", api_key="test-key")
    assert out["can_answer"] is True
    assert out["lane"] == "boundary"
    assert "医生" in out["answer"] or "顾问" in out["answer"]


# ---------- weather 工具 ----------


def test_weather_tool_reads_open_meteo(monkeypatch):
    import tools

    def fake_http(url):
        if "geocoding" in url:
            return {"results": [{
                "name": "深圳", "admin1": "广东", "country": "中国",
                "latitude": 22.5, "longitude": 114.0,
            }]}
        return {
            "timezone": "Asia/Shanghai",
            "current": {
                "time": "2026-11-23T10:00", "temperature_2m": 24.3,
                "apparent_temperature": 26.0, "relative_humidity_2m": 70,
                "weather_code": 1, "wind_speed_10m": 9.0,
            },
            "daily": {
                "time": ["2026-11-23", "2026-11-24"],
                "weather_code": [1, 3],
                "temperature_2m_max": [29.0, 28.0],
                "temperature_2m_min": [20.0, 19.0],
                "precipitation_probability_max": [10, 20],
            },
        }

    monkeypatch.setattr(tools, "_http_json", fake_http)
    out = tools.weather("深圳", days=2)
    assert out["ok"] is True
    assert out["result"]["location"] == "深圳广东中国"
    assert out["result"]["current"]["temp_c"] == 24.3
    assert len(out["result"]["daily"]) == 2
    assert out["result"]["daily"][0]["high_c"] == 29.0
    assert out["result"]["source"] == "open-meteo.com"


def test_weather_tool_needs_location(monkeypatch):
    import tools

    out = tools.weather("")
    assert out["ok"] is False
    assert "城市" in out["error"]


def test_weather_tool_network_error_is_observation(monkeypatch):
    import tools

    def boom(url):
        raise OSError("dns failed")

    monkeypatch.setattr(tools, "_http_json", boom)
    out = tools.weather("深圳")
    assert out["ok"] is False
    assert "不要凭记忆" in out["error"]
