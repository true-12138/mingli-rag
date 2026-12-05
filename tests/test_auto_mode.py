# -*- coding: utf-8 -*-
"""通道自动选择：rag / agent / multi 由题目和附盘决定，不该由前端写死。

前端一直传 ``mode="rag"``，后端如果照收，命理题永远只跑一轮检索——模型
没机会自己决定查哪本书、要不要排盘。这组用例锁住：

- 普通命理题 → 单 Agent（检索是它的工具）；
- 深问/评价类且附盘 → 多智能体；
- 日常/今日运势/边界 → 单轮通道（不进 Agent，不冷拒答）；
- 客户端显式传 agent/multi 仍然是强制覆盖；
- ``MINGLI_LANE_AGENT=off`` 能退回单轮检索。
"""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import api
import api_conversations
import dispatch
import lanes
from db.base import Base, get_session, make_engine

BAZI_PARAMS = {
    "year": 1995, "month": 8, "day": 20,
    "hour": 14, "minute": 30, "gender": "male",
}

CHART = {"kind": "bazi", "sizhu": {"年": "乙亥"}, "day_master": "甲"}


def _plan(path):
    return SimpleNamespace(path=path)


def _mode(question="甲木日主是什么意思", *, lane=lanes.RAG, requested="rag",
          chart_path="rag"):
    info = {"lane": lane}
    return api_conversations._effective_mode(_plan(chart_path), info, requested)


# ---------- 决策本身 ----------


def test_classical_question_runs_single_agent_by_default(monkeypatch):
    monkeypatch.delenv("MINGLI_LANE_AGENT", raising=False)
    assert _mode("甲木日主是什么意思") == "agent"


def test_deep_question_with_chart_runs_multi(monkeypatch):
    monkeypatch.delenv("MINGLI_LANE_AGENT", raising=False)
    assert _mode("为什么我这盘事业起伏大", chart_path="multi") == "multi"


def test_daily_and_boundary_lanes_stay_on_single_shot(monkeypatch):
    monkeypatch.delenv("MINGLI_LANE_AGENT", raising=False)
    assert _mode("今日运势如何", lane=lanes.DAILY) == "rag"
    assert _mode("我该吃什么药", lane=lanes.BOUNDARY) == "rag"


def test_explicit_client_mode_still_wins(monkeypatch):
    monkeypatch.delenv("MINGLI_LANE_AGENT", raising=False)
    assert _mode("甲木日主是什么意思", requested="multi") == "multi"
    assert _mode("今日运势如何", lane=lanes.DAILY, requested="agent") == "agent"


def test_kill_switch_falls_back_to_single_shot(monkeypatch):
    monkeypatch.setenv("MINGLI_LANE_AGENT", "off")
    assert _mode("甲木日主是什么意思") == "rag"


def test_plan_and_execution_are_reconciled():
    """计划说「检索问答」而执行用 Agent，算路径一致，不该刷满不匹配日志。"""
    plan = dispatch.plan("甲木日主是什么意思")
    assert plan.path == "rag"
    same = dispatch.compare(plan, actual_task="ask", actual_mode="agent",
                            actual_tier=None)
    assert same["path_match"] is True
    # 计划要检索、实际跑成多智能体并不是路线对了：仍然记不匹配。
    other = dispatch.compare(plan, actual_task="ask", actual_mode="multi",
                             actual_tier=None)
    assert other["path_match"] is False


def test_boundary_answer_counts_as_the_sensitive_plan():
    """产品口径是不拒答：敏感诉求由边界通道回答，不算走错路。"""
    plan = dispatch.plan("我该吃什么药")
    assert plan.path == "refuse"
    got = dispatch.compare(plan, actual_task="ask", actual_mode="rag",
                           actual_tier=None)
    assert got["path_match"] is True


# ---------- 接口层：请求真的换了通道 ----------


def _result(answer="测试回答"):
    return {
        "can_answer": True,
        "answer": answer,
        "citations": [1],
        "citations_chunk_ids": [1],
        "invalid_citations": [],
        "invalid_output": False,
        "refusal_reason": None,
        "retrieved_chunk_ids": [1],
        "rewritten_question": "独立问题",
        "history_turns": 0,
        "llm_calls": 2,
    }


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.delenv("MINGLI_API_TOKEN", raising=False)
    monkeypatch.delenv("MINGLI_LANE_AGENT", raising=False)

    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)
    TestingSession = sessionmaker(bind=engine, expire_on_commit=False)

    def override_session():
        session = TestingSession()
        try:
            yield session
        finally:
            session.close()

    api.app.dependency_overrides[get_session] = override_session
    with TestClient(api.app) as test_client:
        test_client.app.state.testing_session = TestingSession
        yield test_client
    api.app.dependency_overrides.clear()
    Base.metadata.drop_all(engine)


def _ask(client, question, **payload):
    conv = client.post(
        "/v1/conversations", json={}, headers={"X-Anonymous-Id": "auto-1"},
    ).json()
    body = dict(question=question, **payload)
    return client.post(
        f"/v1/conversations/{conv['id']}/chat", json=body,
        headers={"X-Anonymous-Id": "auto-1"},
    )


def test_plain_fortune_question_goes_to_agent(client, monkeypatch):
    called = {}

    def fake_agent(question, **kwargs):
        called["agent"] = (question, kwargs)
        return _result("Agent 回答")

    def fake_rag(*args, **kwargs):
        called["rag"] = True
        return _result()

    monkeypatch.setattr(api_conversations.agent, "agent_answer", fake_agent)
    monkeypatch.setattr(api_conversations.rag, "answer", fake_rag)

    r = _ask(client, "甲木日主是什么意思")
    assert r.status_code == 200, r.text
    assert r.json()["answer"] == "Agent 回答"
    assert "rag" not in called
    assert called["agent"][1].get("chart_records") is not None


def test_deep_question_with_chart_goes_to_multi(client, monkeypatch):
    called = {}

    def fake_multi(question, **kwargs):
        called["multi"] = question
        return _result("多智能体回答")

    monkeypatch.setattr(
        api_conversations.agent_multi, "agent_answer", fake_multi
    )
    r = _ask(client, "为什么我这盘事业起伏大", chart=CHART)
    assert r.status_code == 200, r.text
    assert r.json()["answer"] == "多智能体回答"
    assert called["multi"] == "为什么我这盘事业起伏大"


def test_saved_chart_is_echoed_into_the_agent_prompt(client, monkeypatch):
    """排盘记录要进 Agent 的用户档案，否则「你还记得我吗」还是答不出。"""
    import api_conversations as api_conv
    import db.repo as repo

    session = client.app.state.testing_session()
    try:
        user = repo.get_or_create_user(session, "auto-1")
        chart = {"kind": "bazi", "input": dict(BAZI_PARAMS)}
        repo.save_chart_record(
            session, user, None, "bazi",
            chart_memory_params(chart),
            "八字 · 四柱 乙亥 甲申 甲子 辛未 · 日主甲木",
        )
    finally:
        session.close()

    seen = {}

    def fake_agent(question, **kwargs):
        seen["records"] = kwargs.get("chart_records")
        return _result("记得。")

    monkeypatch.setattr(api_conv.agent, "agent_answer", fake_agent)
    r = _ask(client, "甲木日主是什么意思")
    assert r.status_code == 200, r.text
    kinds = [rec.kind for rec in seen["records"] or []]
    assert "bazi" in kinds


def chart_memory_params(chart):
    import chart_memory

    return chart_memory.params(chart)
