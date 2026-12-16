# -*- coding: utf-8 -*-
"""点数商业化 + 广告奖励回调测试：不调模型、不联网，用内存 SQLite。"""
import hashlib
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import api
import api_conversations
import api_fortune
import gate
import semcache
from db.base import Base, get_session, make_engine
from db.models import AdReward, PointLedger, PointWallet


def _rag_result():
    return {
        "can_answer": True,
        "answer": "测试回答 [1]",
        "citations": [1],
        "citations_chunk_ids": [1],
        "invalid_citations": [],
        "invalid_output": False,
        "refusal_reason": None,
        "retrieved_chunk_ids": [1],
        "rewritten_question": "独立问题",
        "history_turns": 1,
        "llm_calls": 2,
    }


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.delenv("MINGLI_API_TOKEN", raising=False)
    monkeypatch.delenv("MINGLI_REDIS_URL", raising=False)
    monkeypatch.setenv("MINGLI_LANE_AGENT", "off")
    monkeypatch.delenv("MINGLI_POINTS_ENABLED", raising=False)
    monkeypatch.delenv("MINGLI_POINT_COST_PER_TURN", raising=False)
    monkeypatch.delenv("MINGLI_POINTS_SIGNUP_BONUS", raising=False)
    monkeypatch.delenv("MINGLI_POINTS_AD_REWARD", raising=False)
    monkeypatch.delenv("MINGLI_POINTS_AD_DAILY_LIMIT", raising=False)
    monkeypatch.delenv("MINGLI_PANGLE_SECURITY_KEY", raising=False)
    monkeypatch.delenv("MINGLI_STRIPE_SECRET_KEY", raising=False)
    monkeypatch.delenv("MINGLI_STRIPE_WEBHOOK_SECRET", raising=False)
    monkeypatch.delenv("MINGLI_STRIPE_MOCK", raising=False)
    monkeypatch.delenv("MINGLI_ADSENSE_CLIENT_ID", raising=False)
    monkeypatch.delenv("MINGLI_ADSENSE_SLOT_ID", raising=False)
    monkeypatch.delenv("MINGLI_PUBLIC_BASE_URL", raising=False)
    monkeypatch.delenv("MINGLI_STRIPE_SUCCESS_URL", raising=False)
    monkeypatch.delenv("MINGLI_STRIPE_CANCEL_URL", raising=False)
    monkeypatch.setenv("MINGLI_AD_MOCK", "1")
    gate.reset_for_tests()
    semcache.reset_for_tests()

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
    test_client = TestClient(api.app)
    test_client.db_session_factory = TestingSession
    yield test_client
    api.app.dependency_overrides.clear()
    Base.metadata.drop_all(engine)


def _create(client, anon="anon-1"):
    r = client.post(
        "/v1/conversations", json={}, headers={"X-Anonymous-Id": anon}
    )
    assert r.status_code == 201, r.text
    return r.json()


def test_me_creates_wallet_with_signup_bonus(client):
    r = client.get("/v1/points/me", headers={"X-Anonymous-Id": "p1"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["enabled"] is True
    assert body["balance"] == 10
    assert body["cost_per_turn"] == 1
    assert body["signup_bonus"] == 10
    assert body["ad_reward"] == 5
    assert body["ad_daily_limit"] == 6
    assert body["ad_remaining_today"] == 6
    # 再查一次不会重复送
    assert client.get("/v1/points/me", headers={"X-Anonymous-Id": "p1"}).json()["balance"] == 10
    with client.db_session_factory() as s:
        rows = s.scalars(select(PointLedger)).all()
        assert [(x.reason, x.delta, x.balance_after) for x in rows] == [("signup", 10, 10)]


def test_points_can_be_disabled(client, monkeypatch):
    monkeypatch.setenv("MINGLI_POINTS_ENABLED", "0")
    body = client.get("/v1/points/me", headers={"X-Anonymous-Id": "off-1"}).json()
    assert body["enabled"] is False
    assert body["balance"] == 0
    # 关闭时不限制对话，也不建钱包
    conv = _create(client, "off-1")
    monkeypatch.setattr(api_conversations.rag, "answer", lambda *a, **k: _rag_result())
    r = client.post(
        f"/v1/conversations/{conv['id']}/chat",
        json={"question": "什么是羊刃？"},
        headers={"X-Anonymous-Id": "off-1"},
    )
    assert r.status_code == 200, r.text
    with client.db_session_factory() as s:
        assert s.scalars(select(PointWallet)).all() == []


def test_chat_deducts_one_point_and_writes_ledger(client, monkeypatch):
    monkeypatch.setattr(api_conversations.rag, "answer", lambda *a, **k: _rag_result())
    conv = _create(client, "p2")
    headers = {"X-Anonymous-Id": "p2"}
    r = client.post(
        f"/v1/conversations/{conv['id']}/chat",
        json={"question": "什么是羊刃？"},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    assert client.get("/v1/points/me", headers=headers).json()["balance"] == 9
    with client.db_session_factory() as s:
        last = s.scalars(select(PointLedger).order_by(PointLedger.id.desc())).first()
        assert (last.reason, last.delta, last.balance_after) == ("chat", -1, 9)
        assert last.ref


def test_insufficient_points_returns_402_without_calling_model(client, monkeypatch):
    monkeypatch.setenv("MINGLI_POINTS_SIGNUP_BONUS", "0")
    calls = []
    monkeypatch.setattr(
        api_conversations.rag, "answer", lambda *a, **k: calls.append(1) or _rag_result()
    )
    conv = _create(client, "p3")
    r = client.post(
        f"/v1/conversations/{conv['id']}/chat",
        json={"question": "什么是羊刃？"},
        headers={"X-Anonymous-Id": "p3"},
    )
    assert r.status_code == 402
    assert "点数不足" in r.json()["detail"]
    assert calls == []


def test_chat_stream_deducts_before_streaming(client, monkeypatch):
    async def fake_rag_stream(question, **kwargs):
        if kwargs.get("on_delta"):
            kwargs["on_delta"]("流式回答")
        return _rag_result()

    monkeypatch.setattr(api_conversations.rag, "answer_stream", fake_rag_stream)
    conv = _create(client, "p4")
    headers = {"X-Anonymous-Id": "p4"}
    with client.stream(
        "POST",
        f"/v1/conversations/{conv['id']}/chat/stream",
        json={"question": "什么是羊刃？"},
        headers=headers,
    ) as resp:
        assert resp.status_code == 200
        body = "".join(resp.iter_text())
    assert "done" in body
    assert client.get("/v1/points/me", headers=headers).json()["balance"] == 9


def test_chat_stream_rejects_when_no_points(client, monkeypatch):
    monkeypatch.setenv("MINGLI_POINTS_SIGNUP_BONUS", "0")
    conv = _create(client, "p5")
    r = client.post(
        f"/v1/conversations/{conv['id']}/chat/stream",
        json={"question": "什么是羊刃？"},
        headers={"X-Anonymous-Id": "p5"},
    )
    assert r.status_code == 402


def test_deepseek_key_bypasses_points(client, monkeypatch):
    monkeypatch.setattr(api_conversations.rag, "answer", lambda *a, **k: _rag_result())
    conv = _create(client, "p6")
    headers = {"X-Anonymous-Id": "p6", "X-DeepSeek-Key": "sk-visitor"}
    r = client.post(
        f"/v1/conversations/{conv['id']}/chat",
        json={"question": "什么是羊刃？"},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    assert client.get("/v1/points/me", headers={"X-Anonymous-Id": "p6"}).json()["balance"] == 10


def test_reading_step_does_not_charge_non_ready(client):
    r = client.post(
        "/v1/reading/step",
        json={"message": "你好"},
        headers={"X-Anonymous-Id": "p7"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "need_intent"
    assert client.get("/v1/points/me", headers={"X-Anonymous-Id": "p7"}).json()["balance"] == 10


def test_fortune_read_charges_one_point(client, monkeypatch):
    def fake_read(chart, question=None, user_note=None, temperature=0.7, api_key=None,
                  top_k=5, memories=None, history=None, chart_records=None):
        return {
            "kind": chart["kind"],
            "summary": "测试解读",
            "sections": [{"title": "结构", "content": "内容"}],
            "disclaimer": "仅供文化参考",
            "parse_error": False,
        }

    monkeypatch.setattr(api_fortune.interpret, "read", fake_read)
    r = client.post(
        "/v1/fortune/read",
        json={"kind": "tarot", "params": {"spread": "single", "seed": 42}},
        headers={"X-Anonymous-Id": "p8"},
    )
    assert r.status_code == 200, r.text
    assert client.get("/v1/points/me", headers={"X-Anonymous-Id": "p8"}).json()["balance"] == 9


def test_ad_reward_mock_idempotent_and_daily_cap(client, monkeypatch):
    monkeypatch.setenv("MINGLI_POINTS_SIGNUP_BONUS", "0")
    monkeypatch.setenv("MINGLI_POINTS_AD_REWARD", "5")
    monkeypatch.setenv("MINGLI_POINTS_AD_DAILY_LIMIT", "2")
    headers = {"X-Anonymous-Id": "ad-1"}

    r1 = client.post("/v1/points/ad/reward", json={"trans_id": "t1"}, headers=headers)
    assert r1.status_code == 200, r1.text
    assert r1.json()["credited"] is True
    assert r1.json()["balance"] == 5
    assert r1.json()["ad_today"] == 1

    # 同一 trans_id 重放：不重复加点
    r1b = client.post("/v1/points/ad/reward", json={"trans_id": "t1"}, headers=headers)
    assert r1b.status_code == 200
    assert r1b.json()["credited"] is False
    assert r1b.json()["balance"] == 5

    r2 = client.post("/v1/points/ad/reward", json={"trans_id": "t2"}, headers=headers)
    assert r2.json()["balance"] == 10
    assert r2.json()["ad_remaining_today"] == 0

    r3 = client.post("/v1/points/ad/reward", json={"trans_id": "t3"}, headers=headers)
    assert r3.status_code == 429
    assert "上限" in r3.json()["detail"]
    assert client.get("/v1/points/me", headers=headers).json()["balance"] == 10

    with client.db_session_factory() as s:
        assert len(s.scalars(select(AdReward)).all()) == 2
        reasons = [x.reason for x in s.scalars(select(PointLedger)).all()]
        assert reasons.count("ad_reward") == 2


def test_ad_reward_mock_requires_explicit_flag(client, monkeypatch):
    monkeypatch.delenv("MINGLI_AD_MOCK", raising=False)
    r = client.post(
        "/v1/points/ad/reward",
        json={"trans_id": "t1"},
        headers={"X-Anonymous-Id": "ad-2"},
    )
    assert r.status_code == 403


def _pangle_sign(key, trans_id):
    return hashlib.sha256(f"{key}:{trans_id}".encode("utf-8")).hexdigest()


def test_pangle_callback_verifies_sign_and_is_idempotent(client, monkeypatch):
    monkeypatch.setenv("MINGLI_POINTS_SIGNUP_BONUS", "0")
    monkeypatch.setenv("MINGLI_POINT_COST_PER_TURN", "1")
    monkeypatch.setenv("MINGLI_POINTS_AD_REWARD", "5")
    monkeypatch.setenv("MINGLI_PANGLE_SECURITY_KEY", "sk_pangle_test")
    monkeypatch.delenv("MINGLI_AD_MOCK", raising=False)
    headers = {"X-Anonymous-Id": "u-pangle"}

    me = client.get("/v1/points/me", headers=headers).json()
    assert me["ad_provider"] == "pangle"

    bad = client.get(
        "/v1/points/ad/callback",
        params={
            "user_id": "u-pangle", "extra": "u-pangle", "trans_id": "tx-1",
            "reward_name": "points", "reward_amount": "999", "sign": "0" * 64,
        },
    )
    assert bad.status_code == 200
    assert bad.json() == {"isValid": False}
    assert client.get("/v1/points/me", headers=headers).json()["balance"] == 0

    good_params = {
        "user_id": "ignored-if-extra", "extra": "u-pangle", "trans_id": "tx-1",
        "reward_name": "points", "reward_amount": "999",
        "sign": _pangle_sign("sk_pangle_test", "tx-1"),
    }
    good = client.get("/v1/points/ad/callback", params=good_params)
    assert good.status_code == 200
    assert good.json() == {"isValid": True}
    # 奖励以服务端配置为准（5），不信回调里的 999
    assert client.get("/v1/points/me", headers=headers).json()["balance"] == 5

    # 平台重试同一 trans_id：仍然回 isValid true，但不重复加点
    again = client.get("/v1/points/ad/callback", params=good_params)
    assert again.json() == {"isValid": True}
    assert client.get("/v1/points/me", headers=headers).json()["balance"] == 5

    # 同一个 trans_id 换别人来领：拒绝
    other = dict(good_params, extra="u-other", user_id="u-other")
    stolen = client.get("/v1/points/ad/callback", params=other)
    assert stolen.json() == {"isValid": False}


def test_pangle_callback_returns_503_when_not_configured(client):
    r = client.get("/v1/points/ad/callback", params={"trans_id": "x", "sign": "y"})
    assert r.status_code == 503
    assert r.json() == {"isValid": False}


def test_chat_endpoint_charges_and_bypasses_on_deepseek_key(client, monkeypatch):
    monkeypatch.setattr(api.rag, "answer", lambda *a, **k: _rag_result())
    headers = {"X-Anonymous-Id": "p9", "X-No-Cache": "1"}
    r = client.post("/chat", json={"question": "什么是羊刃？"}, headers=headers)
    assert r.status_code == 200, r.text
    assert client.get("/v1/points/me", headers={"X-Anonymous-Id": "p9"}).json()["balance"] == 9

    keyed = dict(headers, **{"X-DeepSeek-Key": "sk-visitor"})
    r2 = client.post("/chat", json={"question": "什么是羊刃？"}, headers=keyed)
    assert r2.status_code == 200, r2.text
    assert client.get("/v1/points/me", headers={"X-Anonymous-Id": "p9"}).json()["balance"] == 9


def test_reading_ready_charges_and_insufficient_blocks(client, monkeypatch):
    import api_reading

    def fake_step(**kwargs):
        return {
            "status": "ready",
            "intent": "daily",
            "message": "今日运势",
            "answer": "测试解读",
            "reading": {"summary": "s", "sections": [], "basis": "b", "disclaimer": "d"},
        }

    monkeypatch.setattr(api_reading.reading_flow, "step", fake_step)
    monkeypatch.setattr(api_reading, "_remember", lambda *a, **k: None)
    headers = {"X-Anonymous-Id": "p10"}
    r = client.post("/v1/reading/step", json={"message": "今天运势"}, headers=headers)
    assert r.status_code == 200, r.text
    assert client.get("/v1/points/me", headers=headers).json()["balance"] == 9

    monkeypatch.setenv("MINGLI_POINTS_SIGNUP_BONUS", "0")
    r2 = client.post("/v1/reading/step", json={"message": "今天运势"}, headers={"X-Anonymous-Id": "p11"})
    assert r2.status_code == 402
    assert "点数不足" in r2.json()["detail"]
