# -*- coding: utf-8 -*-
"""点数与广告奖励接口。

- `GET  /v1/points/me`：当前匿名用户的点数余额、每轮消耗、广告奖励配置；
- `POST /v1/points/ad/reward`：模拟看完广告领点（仅 `MINGLI_AD_MOCK=1` 时开放）；
- `GET  /v1/points/ad/callback`：字节穿山甲（Pangle）激励视频服务端奖励回调，
  无需 Bearer token，靠 `sign = sha256("<SecurityKey>:<trans_id>")` 验签。

穿山甲激励视频目前只支持原生 App（Android / iOS / HarmonyOS），H5 不能直接
挂它的广告 SDK：线上需要把前端包成 App 或迁到抖音小程序，再在穿山甲后台创建
应用和激励视频广告位、把 SecurityKey 配到 `MINGLI_PANGLE_SECURITY_KEY`。
本文件先把「回调验签 → 按 trans_id 幂等加点」这条服务端链路做好。
"""
from __future__ import annotations

import json
import logging
import os
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

import points
from db.base import get_session
from db.models import PointOrder
from guards import _require_token

logger = logging.getLogger("mingli.api.points")

# 需要 Bearer token 的接口（前端通过 Nginx 自动带 token）
router = APIRouter(
    prefix="/v1/points",
    tags=["points"],
    dependencies=[Depends(_require_token)],
)

# 平台服务器回调：不带 Bearer token，靠签名校验
public_router = APIRouter(prefix="/v1/points", tags=["points"])


class AdRewardRequest(BaseModel):
    trans_id: str | None = Field(default=None, max_length=128)


class CheckoutRequest(BaseModel):
    package_id: str = Field(min_length=1, max_length=32)


_WALLET_KEYS = (
    "enabled",
    "balance",
    "cost_per_turn",
    "signup_bonus",
    "ad_reward",
    "ad_daily_limit",
    "ad_today",
    "ad_remaining_today",
    "ad_provider",
    "ad_mock_enabled",
    "ad_pangle_configured",
    "packages",
    "purchase_provider",
    "stripe_mock_enabled",
    "stripe_webhook_configured",
    "adsense_client_id",
    "adsense_slot_id",
)


def _wallet_fields(info: dict[str, Any]) -> dict[str, Any]:
    return {k: info.get(k) for k in _WALLET_KEYS}


def _anonymous(x_anonymous_id: str | None) -> str:
    return (x_anonymous_id or "demo").strip()[:64] or "demo"


@router.get("/me")
def points_me(
    x_anonymous_id: str | None = Header(default=None, alias="X-Anonymous-Id"),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    return points.wallet_info(session, _anonymous(x_anonymous_id))


@router.post("/ad/reward")
def claim_ad_reward(
    req: AdRewardRequest | None = None,
    x_anonymous_id: str | None = Header(default=None, alias="X-Anonymous-Id"),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """模拟广告看完领点。只有服务端显式开了 `MINGLI_AD_MOCK=1` 才接受。"""
    if not points.enabled():
        raise HTTPException(status_code=400, detail="点数功能未开启")
    if not points.ad_mock_enabled():
        raise HTTPException(
            status_code=403,
            detail="模拟广告领奖未开启：线上请接入穿山甲激励视频并走 /v1/points/ad/callback 回调",
        )
    trans_id = ((req.trans_id if req else None) or "mock-{}".format(uuid.uuid4().hex)).strip()
    try:
        balance, credited = points.credit_ad_reward(
            session, _anonymous(x_anonymous_id), trans_id, provider="mock"
        )
    except points.AdLimitError:
        raise HTTPException(
            status_code=429,
            detail="今日广告领点数已达上限（{} 次），明天再来。".format(
                points.ad_daily_limit()
            ),
        ) from None
    except points.AdTransConflict:
        raise HTTPException(status_code=409, detail="该广告记录已被其他用户领取") from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    info = points.wallet_info(session, _anonymous(x_anonymous_id))
    return {
        "ok": True,
        "credited": credited,
        "reward": points.ad_reward(),
        **_wallet_fields(info),
    }


def _public_base_url(request: Request) -> str:
    configured = (os.environ.get("MINGLI_PUBLIC_BASE_URL") or "").strip().rstrip("/")
    if configured.startswith(("http://", "https://")):
        return configured
    origin = (request.headers.get("origin") or "").strip().rstrip("/")
    if origin.startswith(("http://", "https://")):
        return origin
    return "https://example.com"


@router.post("/checkout")
def create_checkout(
    req: CheckoutRequest,
    request: Request,
    x_anonymous_id: str | None = Header(default=None, alias="X-Anonymous-Id"),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """创建点数套餐支付：真实模式返回 Stripe Checkout 跳转地址。

    - `MINGLI_STRIPE_MOCK=1`：本地演示，直接完成订单并加点，不联网；
    - 配了 `MINGLI_STRIPE_SECRET_KEY`：创建 pending 订单并调 Stripe
      `/v1/checkout/sessions`，支付成功后由 `/v1/points/stripe/webhook` 入账；
    - 都没配：503。
    """
    if not points.enabled():
        raise HTTPException(status_code=400, detail="点数功能未开启")
    package = points.find_package(req.package_id)
    if package is None:
        raise HTTPException(status_code=422, detail="未知点数套餐")
    anon = _anonymous(x_anonymous_id)
    provider = points.purchase_provider()
    if provider == "none":
        raise HTTPException(
            status_code=503,
            detail="支付尚未接入：请配置 MINGLI_STRIPE_SECRET_KEY（或本地演示开 MINGLI_STRIPE_MOCK=1）",
        )

    if provider == "mock":
        order, _pkg = points.create_pending_order(session, anon, package["id"])
        balance, credited = points.complete_order(session, order.id)
        info = points.wallet_info(session, anon)
        return {
            "ok": True,
            "provider": "mock",
            "mock": True,
            "credited": credited,
            "reward": order.points,
            "order_id": order.id,
            "package_id": package["id"],
            "balance": balance,
            **_wallet_fields(info),
        }

    base = _public_base_url(request)
    success_url = (
        os.environ.get("MINGLI_STRIPE_SUCCESS_URL") or "{}/?checkout=success".format(base)
    ).strip()
    cancel_url = (
        os.environ.get("MINGLI_STRIPE_CANCEL_URL") or "{}/?checkout=cancel".format(base)
    ).strip()
    order, _pkg = points.create_pending_order(session, anon, package["id"])
    data = {
        "mode": "payment",
        "success_url": success_url,
        "cancel_url": cancel_url,
        "client_reference_id": str(order.id),
        "line_items[0][quantity]": 1,
        "line_items[0][price_data][currency]": package["currency"],
        "line_items[0][price_data][unit_amount]": package["amount_cents"],
        "line_items[0][price_data][product_data][name]": "Wengu {} points".format(
            package["points"]
        ),
        "metadata[order_id]": str(order.id),
        "metadata[anonymous_id]": anon,
        "metadata[package_id]": package["id"],
    }
    try:
        stripe_session = points.stripe_api_post(
            "/checkout/sessions", data, points.stripe_secret_key()
        )
    except Exception:  # noqa: BLE001 - 上游网络/鉴权错误统一回 502
        logger.exception("stripe checkout session failed order=%s", order.id)
        order.status = "canceled"
        session.commit()
        raise HTTPException(
            status_code=502, detail="创建 Stripe 支付页失败，请稍后再试"
        ) from None

    checkout_url = stripe_session.get("url")
    session_id = stripe_session.get("id")
    if not checkout_url:
        logger.error("stripe checkout returned no url: %s", stripe_session)
        order.status = "canceled"
        session.commit()
        raise HTTPException(status_code=502, detail="Stripe 未返回支付地址")
    order.provider_session_id = str(session_id)[:255] if session_id else None
    session.commit()
    return {
        "ok": True,
        "provider": "stripe",
        "checkout_url": checkout_url,
        "order_id": order.id,
        "package_id": package["id"],
        "session_id": session_id,
    }


@public_router.post("/stripe/webhook")
async def stripe_webhook(
    request: Request, session: Session = Depends(get_session)
) -> dict[str, Any]:
    """Stripe Checkout 支付成功回调：验签 → 幂等完成订单 → 加点。

    不读客户端身份，`anonymous_id` 只来自已验签的 `metadata`，
    实际订单按 `order_id` 查库；金额和会话 ID 与订单不一致时拒绝入账。
    """
    secret = points.stripe_webhook_secret()
    if not secret:
        return JSONResponse({"error": "webhook not configured"}, status_code=503)
    payload = await request.body()
    signature = request.headers.get("stripe-signature")
    if not points.verify_stripe_signature(secret, payload, signature):
        logger.warning("stripe webhook signature rejected")
        raise HTTPException(status_code=400, detail="invalid signature")
    try:
        event = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail="invalid payload") from None

    if event.get("type") not in (
        "checkout.session.completed",
        "checkout.session.async_payment_succeeded",
    ):
        return {"received": True}
    obj = ((event.get("data") or {}).get("object") or {})
    if obj.get("payment_status") != "paid":
        logger.info("stripe webhook ignored unpaid session=%s", obj.get("id"))
        return {"received": True}
    metadata = obj.get("metadata") or {}
    order_raw = metadata.get("order_id") or obj.get("client_reference_id")
    try:
        order_id = int(order_raw)
    except (TypeError, ValueError):
        logger.warning("stripe webhook missing order_id session=%s", obj.get("id"))
        return {"received": True}

    order = session.get(PointOrder, order_id)
    if order is None:
        logger.warning("stripe webhook order not found order=%s", order_id)
        return {"received": True}
    session_id = obj.get("id")
    if order.provider_session_id and session_id:
        if order.provider_session_id != str(session_id):
            logger.warning(
                "stripe webhook session mismatch order=%s expected=%s got=%s",
                order_id, order.provider_session_id, session_id,
            )
            raise HTTPException(status_code=400, detail="session mismatch")
    amount_total = obj.get("amount_total")
    if amount_total is not None and int(amount_total) != order.amount_cents:
        logger.warning(
            "stripe webhook amount mismatch order=%s expected=%s got=%s",
            order_id, order.amount_cents, amount_total,
        )
        raise HTTPException(status_code=400, detail="amount mismatch")
    try:
        balance, credited = points.complete_order(session, order_id, session_id)
    except points.OrderNotFound:
        return {"received": True}
    except points.OrderNotPayable:
        logger.info("stripe webhook order not payable order=%s", order_id)
        return {"received": True}
    except Exception:  # noqa: BLE001 - 让 Stripe 稍后重试
        logger.exception("stripe webhook failed order=%s", order_id)
        raise HTTPException(status_code=500, detail="webhook processing failed") from None
    logger.info(
        "stripe webhook accepted order=%s credited=%s balance=%s",
        order_id, credited, balance,
    )
    return {"received": True}


@public_router.api_route("/ad/callback", methods=["GET", "POST"])
async def pangle_ad_callback(
    request: Request, session: Session = Depends(get_session)
) -> JSONResponse:
    """穿山甲激励视频服务端奖励回调。

    查询参数（穿山甲文档）：`user_id`、`trans_id`、`reward_name`、`reward_amount`、
    `extra`、`sign`。我们按 `sign == sha256("{SecurityKey}:{trans_id}")` 验签，
    用户身份取 `extra`（客户端原样带回的匿名 ID），没有则用 `user_id`，
    奖励点数只认服务端配置 `MINGLI_POINTS_AD_REWARD`，不信回调里的数量。
    同一 `trans_id` 重试只入账一次；成功与重复都回 `{"isValid": true}`。
    """
    key = points.pangle_security_key()
    if not key:
        return JSONResponse({"isValid": False}, status_code=503)
    qp = request.query_params
    trans_id = (qp.get("trans_id") or "").strip()
    sign = qp.get("sign")
    if not trans_id or not points.verify_pangle_sign(key, trans_id, sign):
        logger.warning("pangle callback signature rejected trans_id=%s", trans_id[:64])
        return JSONResponse({"isValid": False})
    anon = (qp.get("extra") or qp.get("user_id") or "").strip()
    if not anon:
        return JSONResponse({"isValid": False})

    import asyncio

    try:
        balance, credited = await asyncio.to_thread(
            points.credit_ad_reward, session, anon, trans_id, "pangle"
        )
    except points.AdLimitError:
        logger.info("pangle callback ad daily limit reached user=%s", anon[:64])
        return JSONResponse({"isValid": False})
    except points.AdTransConflict:
        return JSONResponse({"isValid": False})
    except Exception:  # noqa: BLE001 - 数据库异常让平台稍后重试
        logger.exception("pangle callback failed trans_id=%s", trans_id[:64])
        return JSONResponse({"isValid": False}, status_code=500)
    logger.info(
        "pangle callback accepted user=%s trans_id=%s credited=%s balance=%s",
        anon[:64], trans_id[:64], credited, balance,
    )
    return JSONResponse({"isValid": True})
