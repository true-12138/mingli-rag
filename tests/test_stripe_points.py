# -*- coding: utf-8 -*-
"""海外变现链路测试：Stripe 点数套餐（mock / 真实下单 / webhook 验签幂等）+ AdSense 配置。"""
import hashlib
import hmac
import json
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import api
import gate
import points
import semcache
from db.base import Base, get_session, make_engine
from db.models import PointLedger, PointOrder


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.delenv("MINGLI_API_TOKEN", raising=False)
    monkeypatch.delenv("MINGLI_REDIS_URL", raising=False)
    monkeypatch.setenv("MINGLI_LANE_AGENT", "off")
    for name in (
        "MINGLI_POINTS_ENABLED",
        "MINGLI_POINT_COST_PER_TURN",
        "MINGLI_POINTS_SIGNUP_BONUS",
        "MINGLI_POINTS_AD_REWARD",
        "MINGLI_POINTS_AD_DAILY_LIMIT",
        "MINGLI_PANGLE_SECURITY_KEY",
        "MINGLI_AD_MOCK",
        "MINGLI_STRIPE_SECRET_KEY",
        "MINGLI_STRIPE_WEBHOOK_SECRET",
        "MINGLI_STRIPE_MOCK",
        "MINGLI_ADSENSE_CLIENT_ID",
        "MINGLI_ADSENSE_SLOT_ID",
        "MINGLI_PUBLIC_BASE_URL",
        "MINGLI_STRIPE_SUCCESS_URL",
        "MINGLI_STRIPE_CANCEL_URL",
    ):
        monkeypatch.delenv(name, raising=False)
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


def _sign(secret, payload: bytes, timestamp: int | None = None) -> str:
    ts = int(time.time()) if timestamp is None else timestamp
    sig = hmac.new(
        secret.encode("utf-8"), f"{ts}.".encode("utf-8") + payload, hashlib.sha256
    ).hexdigest()
    return f"t={ts},v1={sig}"


def _event(order_id: int, session_id: str = "cs_test_1", **overrides) -> dict:
    obj = {
        "id": session_id,
        "object": "checkout.session",
        "payment_status": "paid",
        "amount_total": 499,
        "currency": "usd",
        "client_reference_id": str(order_id),
        "metadata": {
            "order_id": str(order_id),
            "anonymous_id": "buyer-1",
            "package_id": "starter",
        },
    }
    obj.update(overrides)
    return {
        "id": "evt_test_1",
        "type": "checkout.session.completed",
        "data": {"object": obj},
    }


def _post_webhook(client, event, secret="whsec_test", signature=None):
    payload = json.dumps(event).encode("utf-8")
    headers = {"Stripe-Signature": signature or _sign(secret, payload)}
    return client.post(
        "/v1/points/stripe/webhook",
        content=payload,
        headers={**headers, "Content-Type": "application/json"},
    )


def test_me_exposes_packages_and_adsense_config(client, monkeypatch):
    monkeypatch.setenv("MINGLI_ADSENSE_CLIENT_ID", "ca-pub-1234567890123456")
    monkeypatch.setenv("MINGLI_ADSENSE_SLOT_ID", "1234567890")
    body = client.get("/v1/points/me", headers={"X-Anonymous-Id": "cfg-1"}).json()
    assert body["purchase_provider"] == "none"
    assert [p["id"] for p in body["packages"]] == ["starter", "standard", "pro"]
    assert body["packages"][0] == {
        "id": "starter", "points": 50, "amount_cents": 499, "currency": "usd",
    }
    assert body["adsense_client_id"] == "ca-pub-1234567890123456"
    assert body["adsense_slot_id"] == "1234567890"


def test_adsense_invalid_ids_are_ignored(client, monkeypatch):
    monkeypatch.setenv("MINGLI_ADSENSE_CLIENT_ID", "ca-pub-x;alert(1)")
    monkeypatch.setenv("MINGLI_ADSENSE_SLOT_ID", "abc")
    body = client.get("/v1/points/me", headers={"X-Anonymous-Id": "cfg-2"}).json()
    assert body["adsense_client_id"] == ""
    assert body["adsense_slot_id"] == ""


def test_checkout_503_when_not_configured(client):
    r = client.post(
        "/v1/points/checkout",
        json={"package_id": "starter"},
        headers={"X-Anonymous-Id": "b0"},
    )
    assert r.status_code == 503
    assert "支付尚未接入" in r.json()["detail"]


def test_checkout_rejects_unknown_package(client, monkeypatch):
    monkeypatch.setenv("MINGLI_STRIPE_MOCK", "1")
    r = client.post(
        "/v1/points/checkout",
        json={"package_id": "free-money"},
        headers={"X-Anonymous-Id": "b1"},
    )
    assert r.status_code == 422


def test_checkout_mock_credits_immediately_and_writes_ledger(client, monkeypatch):
    monkeypatch.setenv("MINGLI_STRIPE_MOCK", "1")
    headers = {"X-Anonymous-Id": "buyer-mock"}
    r = client.post(
        "/v1/points/checkout", json={"package_id": "standard"}, headers=headers
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True
    assert body["mock"] is True
    assert body["credited"] is True
    assert body["reward"] == 150
    assert body["balance"] == 160
    assert body["purchase_provider"] == "mock"
    # 再查 /me 余额一致，账本记一笔 purchase
    assert client.get("/v1/points/me", headers=headers).json()["balance"] == 160
    with client.db_session_factory() as s:
        order = s.scalars(select(PointOrder)).one()
        assert (order.status, order.points, order.amount_cents) == ("paid", 150, 1199)
        last = s.scalars(select(PointLedger).order_by(PointLedger.id.desc())).first()
        assert (last.reason, last.delta, last.balance_after) == (
            "purchase", 150, 160
        )
        assert last.ref == f"order:{order.id}"


def test_checkout_stripe_creates_session_and_pending_order(client, monkeypatch):
    monkeypatch.setenv("MINGLI_STRIPE_SECRET_KEY", "sk_test_123")
    monkeypatch.setenv("MINGLI_PUBLIC_BASE_URL", "https://wengu.example.com/")
    calls = []

    def fake_post(path, data, secret, timeout=15.0):
        calls.append((path, data, secret))
        return {"id": "cs_test_abc", "url": "https://checkout.stripe.com/c/pay/cs_test_abc"}

    monkeypatch.setattr(points, "stripe_api_post", fake_post)
    r = client.post(
        "/v1/points/checkout",
        json={"package_id": "pro"},
        headers={"X-Anonymous-Id": "buyer-stripe"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["provider"] == "stripe"
    assert body["checkout_url"] == "https://checkout.stripe.com/c/pay/cs_test_abc"
    assert len(calls) == 1
    path, data, secret = calls[0]
    assert path == "/checkout/sessions"
    assert secret == "sk_test_123"
    assert data["mode"] == "payment"
    assert data["success_url"] == "https://wengu.example.com/?checkout=success"
    assert data["cancel_url"] == "https://wengu.example.com/?checkout=cancel"
    assert data["line_items[0][price_data][unit_amount]"] == 2999
    assert data["line_items[0][price_data][currency]"] == "usd"
    assert data["line_items[0][quantity]"] == 1
    assert data["metadata[anonymous_id]"] == "buyer-stripe"
    assert data["metadata[package_id]"] == "pro"
    assert data["client_reference_id"] == str(body["order_id"])
    # 下单后还没支付：余额不变，订单 pending 且记录了 session id
    assert client.get(
        "/v1/points/me", headers={"X-Anonymous-Id": "buyer-stripe"}
    ).json()["balance"] == 10
    with client.db_session_factory() as s:
        order = s.get(PointOrder, body["order_id"])
        assert order.status == "pending"
        assert order.provider_session_id == "cs_test_abc"


def test_checkout_stripe_upstream_failure_returns_502_and_cancels(client, monkeypatch):
    monkeypatch.setenv("MINGLI_STRIPE_SECRET_KEY", "sk_test_123")

    def boom(*a, **k):
        raise OSError("network down")

    monkeypatch.setattr(points, "stripe_api_post", boom)
    r = client.post(
        "/v1/points/checkout",
        json={"package_id": "starter"},
        headers={"X-Anonymous-Id": "buyer-fail"},
    )
    assert r.status_code == 502
    with client.db_session_factory() as s:
        order = s.scalars(select(PointOrder)).one()
        assert order.status == "canceled"


def _make_order_via_checkout(client, monkeypatch, anon="buyer-1", package="starter"):
    monkeypatch.setenv("MINGLI_STRIPE_MOCK", "1")
    r = client.post(
        "/v1/points/checkout", json={"package_id": package}, headers={"X-Anonymous-Id": anon}
    )
    assert r.status_code == 200, r.text
    order_id = r.json()["order_id"]
    monkeypatch.delenv("MINGLI_STRIPE_MOCK", raising=False)
    return order_id


def test_webhook_credits_once_and_is_idempotent(client, monkeypatch):
    monkeypatch.setenv("MINGLI_POINTS_SIGNUP_BONUS", "0")
    order_id = _make_order_via_checkout(client, monkeypatch, "buyer-wh")
    # 把 mock 已入账的订单复位成 pending、清掉 mock 账本，模拟真实「等支付回调」场景
    with client.db_session_factory() as s:
        from sqlalchemy import delete, update
        from db.models import PointWallet

        order = s.get(PointOrder, order_id)
        order.status = "pending"
        order.provider_session_id = None
        s.execute(delete(PointLedger))
        s.execute(update(PointWallet).values(balance=0))
        s.commit()
    monkeypatch.setenv("MINGLI_STRIPE_WEBHOOK_SECRET", "whsec_test")
    monkeypatch.setenv("MINGLI_STRIPE_SECRET_KEY", "sk_test_123")

    event = _event(order_id, session_id="cs_test_1")
    r = _post_webhook(client, event)
    assert r.status_code == 200, r.text
    assert r.json() == {"received": True}
    me = client.get("/v1/points/me", headers={"X-Anonymous-Id": "buyer-wh"}).json()
    assert me["balance"] == 50

    # Stripe 重试同一事件：不重复加点
    r2 = _post_webhook(client, event)
    assert r2.status_code == 200
    assert client.get(
        "/v1/points/me", headers={"X-Anonymous-Id": "buyer-wh"}
    ).json()["balance"] == 50
    with client.db_session_factory() as s:
        order = s.get(PointOrder, order_id)
        assert order.status == "paid"
        assert order.provider_session_id == "cs_test_1"
        purchases = [x for x in s.scalars(select(PointLedger)).all() if x.reason == "purchase"]
        assert len(purchases) == 1


def test_webhook_rejects_bad_or_expired_signature(client, monkeypatch):
    order_id = _make_order_via_checkout(client, monkeypatch)
    monkeypatch.setenv("MINGLI_STRIPE_WEBHOOK_SECRET", "whsec_test")
    event = _event(order_id)
    assert _post_webhook(client, event, signature="t=1,v1=deadbeef").status_code == 400
    stale = _sign("whsec_test", json.dumps(event).encode(), int(time.time()) - 3600)
    assert _post_webhook(client, event, signature=stale).status_code == 400
    wrong_key = _sign("whsec_other", json.dumps(event).encode())
    assert _post_webhook(client, event, signature=wrong_key).status_code == 400


def test_webhook_503_without_secret(client, monkeypatch):
    r = _post_webhook(client, {"type": "checkout.session.completed"})
    assert r.status_code == 503


def test_webhook_ignores_irrelevant_and_unpaid_events(client, monkeypatch):
    order_id = _make_order_via_checkout(client, monkeypatch)
    monkeypatch.setenv("MINGLI_STRIPE_WEBHOOK_SECRET", "whsec_test")

    other = {"id": "evt_x", "type": "customer.created", "data": {"object": {}}}
    assert _post_webhook(client, other).status_code == 200

    unpaid = _event(order_id, payment_status="unpaid")
    assert _post_webhook(client, unpaid).status_code == 200

    async_paid = _event(order_id, session_id="cs_test_async")
    async_paid["type"] = "checkout.session.async_payment_succeeded"
    assert _post_webhook(client, async_paid).status_code == 200
    # mock checkout 已经付过：再收到也算幂等，不重复加点
    assert client.get("/v1/points/me", headers={"X-Anonymous-Id": "buyer-1"}).json()["balance"] == 60


def test_webhook_rejects_amount_and_session_mismatch(client, monkeypatch):
    order_id = _make_order_via_checkout(client, monkeypatch)
    monkeypatch.setenv("MINGLI_STRIPE_WEBHOOK_SECRET", "whsec_test")
    wrong_amount = _event(order_id, amount_total=1)
    assert _post_webhook(client, wrong_amount).status_code == 400
    # 订单已在 mock 下单时写过 provider_session_id? mock 下单未写 session id，
    # 这里先把订单的 session 固定成 cs_test_1 再打一个不同 session
    with client.db_session_factory() as s:
        order = s.get(PointOrder, order_id)
        order.status = "pending"
        order.provider_session_id = "cs_test_1"
        s.commit()
    mismatch = _event(order_id, session_id="cs_test_other")
    assert _post_webhook(client, mismatch).status_code == 400


def test_verify_stripe_signature_handles_multiple_v1():
    secret = "whsec_test"
    payload = b'{"ok":true}'
    ts = int(time.time())
    sig = hmac.new(secret.encode(), f"{ts}.".encode() + payload, hashlib.sha256).hexdigest()
    header = f"t={ts},v1=0{'0'*63},v1={sig}"
    assert points.verify_stripe_signature(secret, payload, header) is True
    assert points.verify_stripe_signature(secret, payload, None) is False
