# -*- coding: utf-8 -*-
"""Router 计划、对账、信封与轻问答：shadow 只加字段，不改行为。"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import dispatch  # noqa: E402
import envelope  # noqa: E402
import light  # noqa: E402
import vision  # noqa: E402

BAZI = {"kind": "bazi", "wuxing": {"木": 2, "火": 1, "土": 0, "金": 3, "水": 2}}
ASTRO = {
    "kind": "astro",
    "elements": {"火": 4, "土": 2, "风": 1, "水": 3},
    "planets": [{}, {}, {}, {}, {}, {}, {}, {}, {}, {}],
}


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv("MINGLI_DISPATCH", raising=False)
    monkeypatch.delenv("MINGLI_VISION", raising=False)


def test_default_stage_is_shadow():
    assert dispatch.stage() == dispatch.SHADOW
    assert dispatch.enabled() is True


def test_off_disables(monkeypatch):
    monkeypatch.setenv("MINGLI_DISPATCH", "off")
    assert dispatch.stage() == dispatch.OFF
    assert dispatch.enabled() is False


def test_on_is_not_wired_yet(monkeypatch):
    # 还没接管真实路由：请求 on 也按 shadow 跑，不假装已经生效。
    monkeypatch.setenv("MINGLI_DISPATCH", "on")
    assert dispatch.requested_stage() == dispatch.ON
    assert dispatch.stage() == dispatch.SHADOW


def test_sensitive_plan_refuses_without_model():
    plan = dispatch.plan("今年该买哪只股票")
    assert plan.path == "refuse"
    assert plan.intent.name == "sensitive_advice"


def test_read_plan():
    plan = dispatch.plan("整体解读", task="read", chart=BAZI)
    assert (plan.path, plan.tier) == ("read", "large")


def test_greet_plan_is_light():
    plan = dispatch.plan("你好")
    assert (plan.path, plan.tier) == ("light", "small")


def test_deep_plan_depends_on_chart():
    with_chart = dispatch.plan("为什么财星旺反而不好", chart=BAZI)
    assert (with_chart.path, with_chart.tier) == ("multi", "large")
    without = dispatch.plan("为什么财星旺反而不好")
    assert (without.path, without.tier) == ("rag", "large")


def test_evaluation_plan_is_never_refused():
    # 「我的命好不好」不是敏感诉求：有盘走多段综合，没盘也要检索作答，
    # 计划里唯一的拒答路径只留给敏感诉求。
    with_chart = dispatch.plan("我的命好不好", chart=BAZI)
    assert (with_chart.path, with_chart.tier) == ("multi", "large")
    assert with_chart.intent.name == "fortune_eval"
    without = dispatch.plan("我的命好不好")
    assert (without.path, without.tier) == ("rag", "large")


def test_definition_plan_uses_small():
    plan = dispatch.plan("用神是什么意思")
    assert (plan.path, plan.tier) == ("rag", "small")


def test_lookup_plan_keeps_auto():
    plan = dispatch.plan("随便问问")
    assert (plan.path, plan.tier) == ("rag", "auto")


def test_forced_tier_wins():
    plan = dispatch.plan("用神是什么意思", tier="large")
    assert plan.tier == "large"
    assert any("请求强制档位" in s for s in plan.signals)


def test_image_with_vision_off_is_flagged():
    plan = dispatch.plan("看看这张照片", image="local-path")
    assert any("未启用视觉" in s for s in plan.signals)
    assert plan.vision_features == ()


def test_compare_marks_forced_dimensions_na():
    plan = dispatch.plan("为什么财星旺反而不好", chart=BAZI,
                         mode="agent", tier="small")
    result = dispatch.compare(
        plan, actual_task="ask", actual_mode="agent", actual_tier="small",
    )
    assert result["mode_forced"] is True
    assert result["tier_forced"] is True
    assert result["path_match"] is None
    assert result["tier_match"] is None


def test_compare_records_mismatch():
    plan = dispatch.plan("为什么财星旺反而不好", chart=BAZI)
    result = dispatch.compare(
        plan, actual_task="ask", actual_mode="rag", actual_tier="small",
    )
    assert result["path_match"] is False
    assert result["tier_match"] is False


def test_attach_off_changes_nothing(monkeypatch):
    monkeypatch.setenv("MINGLI_DISPATCH", "off")
    result = {"answer": "x"}
    dispatch.attach(result, dispatch.plan("你好"))
    assert result == {"answer": "x"}


def test_attach_shadow_adds_fields_without_overwriting():
    result = {"answer": "x", "disclaimer": "解读模块自己的提醒"}
    plan = dispatch.plan("你好", chart=BAZI)
    dispatch.attach(result, plan, chart=BAZI, actual_task="ask", actual_mode="rag")
    assert result["answer"] == "x"
    assert result["disclaimer"] == "解读模块自己的提醒"
    assert result["intent"]["name"] == "greet"
    assert result["radar"]["title"] == "五行能量"
    assert result["radar"]["max"] == 8
    assert result["router_plan"]["path"] == "light"
    assert result["router_plan"]["compare"]["actual_path"] == "rag"


def test_bazi_radar_points_cover_five_elements():
    radar = envelope.radar_for(BAZI)
    assert [p[0] for p in radar.points] == list(envelope.WUXING)
    assert dict(radar.points)["金"] == 3


def test_astro_radar_uses_planet_count_as_max():
    radar = envelope.radar_for(ASTRO)
    assert [p[0] for p in radar.points] == list(envelope.ELEMENTS)
    assert radar.max == 10


def test_radar_only_for_bazi_and_astro():
    assert envelope.radar_for({"kind": "name"}) is None
    assert envelope.radar_for(None) is None


def test_vision_is_off_by_default():
    assert vision.enabled() is False
    assert vision.features("local-path") == ()


def test_light_refusal_is_deterministic_and_safe():
    result = light.refuse()
    assert result["can_answer"] is False
    assert result["refusal_reason"] == "sensitive_advice"
    assert result["llm_calls"] == 0
    assert "医生" in result["answer"] and "律师" in result["answer"]
    # 拒答不能给出任何可执行建议
    for word in ("剂量", "股票代码", "诉讼步骤"):
        assert word not in result["answer"]


def test_light_greets_without_model():
    result = light.answer(type("I", (), {"name": "greet"})())
    assert result["can_answer"] is True
    assert result["llm_calls"] == 0
    assert light.answer(type("I", (), {"name": "lookup"})()) is None


def test_rag_greeting_is_template_answered_not_refused(monkeypatch):
    """「你好」不能走成「语料中没有依据」的冷拒答：这条链路不检索、不调模型。"""
    import rag as rag_mod

    def no_call(*args, **kwargs):
        raise AssertionError("问候不该检索或调模型")

    monkeypatch.setattr(rag_mod, "retrieve_one", no_call)
    monkeypatch.setattr(rag_mod, "_chat", no_call)

    out = rag_mod.answer("你好")
    assert out["can_answer"] is True
    assert out["llm_calls"] == 0
    assert out["citations"] == []
    assert out["route"]["model"] == "template"
    assert "命理古籍助手" in out["answer"]

    meta = rag_mod.answer("你是谁")
    assert meta["can_answer"] is True
    assert meta["route"]["model"] == "template"
    assert meta["llm_calls"] == 0


def test_rag_stream_greeting_emits_template_answer():
    """流式入口同样直答：先把整段模板当一次 delta 下发，前端按普通回答渲染。"""
    import asyncio
    import rag as rag_mod

    deltas = []
    out = asyncio.run(rag_mod.answer_stream("你好", on_delta=deltas.append))
    assert out["can_answer"] is True
    assert out["llm_calls"] == 0
    assert deltas == [out["answer"]]
