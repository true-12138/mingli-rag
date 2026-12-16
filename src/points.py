# -*- coding: utf-8 -*-
"""点数商业化：钱包、扣点、广告奖励。

规则：
- 每一位匿名访客（`X-Anonymous-Id`）首次出现时送 `MINGLI_POINTS_SIGNUP_BONUS` 点；
- 真正调用大模型的回答/解读每轮扣 `MINGLI_POINT_COST_PER_TURN` 点
  （语义缓存命中、需要补槽位、模型调用失败都不扣）；
- 访客自带 `X-DeepSeek-Key` 时走自己的模型额度，不扣点数（与每日额度规则一致）；
- 看一次激励视频广告奖励 `MINGLI_POINTS_AD_REWARD` 点，每人每天最多
  `MINGLI_POINTS_AD_DAILY_LIMIT` 次；平台回调按 `trans_id` 幂等入账。

开关：`MINGLI_POINTS_ENABLED`（默认开启；设为 0/false/off 关闭）。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from db import repo
from db.models import AdReward, PointLedger, PointOrder, PointWallet, utcnow

logger = logging.getLogger("mingli.points")

_TRUTHY = {"1", "true", "yes", "on"}
_FALSY = {"0", "false", "no", "off"}


def _env_int(name: str, default: int, minimum: int = 0) -> int:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        return max(minimum, int(raw))
    except ValueError:
        logger.warning("环境变量 %s=%r 不是整数，使用默认值 %s", name, raw, default)
        return default


def enabled() -> bool:
    raw = (os.environ.get("MINGLI_POINTS_ENABLED") or "1").strip().lower()
    return raw not in _FALSY


def cost_per_turn() -> int:
    return _env_int("MINGLI_POINT_COST_PER_TURN", 1, minimum=0)


def signup_bonus() -> int:
    return _env_int("MINGLI_POINTS_SIGNUP_BONUS", 10, minimum=0)


def ad_reward() -> int:
    return _env_int("MINGLI_POINTS_AD_REWARD", 5, minimum=1)


def ad_daily_limit() -> int:
    return _env_int("MINGLI_POINTS_AD_DAILY_LIMIT", 6, minimum=0)


def ad_mock_enabled() -> bool:
    return (os.environ.get("MINGLI_AD_MOCK") or "").strip().lower() in _TRUTHY


def pangle_security_key() -> str:
    return (os.environ.get("MINGLI_PANGLE_SECURITY_KEY") or "").strip()


def ad_provider() -> str:
    """当前广告奖励通道：pangle（已配回调密钥）/ mock（本地演示）/ none。"""
    if pangle_security_key():
        return "pangle"
    if ad_mock_enabled():
        return "mock"
    return "none"


# 点数套餐：价格单位是美分（Stripe 最小货币单位）。服务端为准，前端只展示。
POINT_PACKAGES: tuple[dict[str, Any], ...] = (
    {"id": "starter", "points": 50, "amount_cents": 499, "currency": "usd"},
    {"id": "standard", "points": 150, "amount_cents": 1199, "currency": "usd"},
    {"id": "pro", "points": 500, "amount_cents": 2999, "currency": "usd"},
)


def point_packages() -> list[dict[str, Any]]:
    return [dict(p) for p in POINT_PACKAGES]


def find_package(package_id: str) -> dict[str, Any] | None:
    key = (package_id or "").strip()
    return next((dict(p) for p in POINT_PACKAGES if p["id"] == key), None)


def stripe_secret_key() -> str:
    return (os.environ.get("MINGLI_STRIPE_SECRET_KEY") or "").strip()


def stripe_webhook_secret() -> str:
    return (os.environ.get("MINGLI_STRIPE_WEBHOOK_SECRET") or "").strip()


def stripe_mock_enabled() -> bool:
    return (os.environ.get("MINGLI_STRIPE_MOCK") or "").strip().lower() in _TRUTHY


def purchase_provider() -> str:
    """点数购买通道：mock（本地演示）/ stripe（已配 Secret Key）/ none。"""
    if stripe_mock_enabled():
        return "mock"
    if stripe_secret_key():
        return "stripe"
    return "none"


def adsense_client_id() -> str:
    """Google AdSense 发布商 ID（如 ca-pub-1234567890123456），非法值按未配置处理。"""
    raw = (os.environ.get("MINGLI_ADSENSE_CLIENT_ID") or "").strip()
    return raw if re.fullmatch(r"ca-pub-\d{10,20}", raw) else ""


def adsense_slot_id() -> str:
    raw = (os.environ.get("MINGLI_ADSENSE_SLOT_ID") or "").strip()
    return raw if re.fullmatch(r"\d{6,20}", raw) else ""


def info() -> dict[str, Any]:
    """给 `/health` 用的公开配置摘要（不发余额、不碰库）。"""
    return {
        "enabled": enabled(),
        "cost_per_turn": cost_per_turn(),
        "signup_bonus": signup_bonus(),
        "ad_reward": ad_reward(),
        "ad_daily_limit": ad_daily_limit(),
        "ad_provider": ad_provider(),
        "ad_mock_enabled": ad_mock_enabled(),
        "ad_pangle_configured": bool(pangle_security_key()),
        "purchase_provider": purchase_provider(),
        "stripe_mock_enabled": stripe_mock_enabled(),
        "stripe_webhook_configured": bool(stripe_webhook_secret()),
        "adsense_client_id": adsense_client_id(),
        "adsense_slot_id": adsense_slot_id(),
    }


def _anon(anonymous_id: str | None) -> str:
    return (anonymous_id or "demo").strip()[:64] or "demo"


def _day_start(now: datetime | None = None) -> datetime:
    now = now or utcnow()
    return now.astimezone(timezone.utc).replace(
        hour=0, minute=0, second=0, microsecond=0
    )


def _get_or_create_wallet(
    session: Session, anonymous_id: str | None
) -> tuple[Any, PointWallet]:
    """取用户钱包；第一次来就开户并发放注册赠送点数。"""
    user = repo.get_or_create_user(session, _anon(anonymous_id))
    wallet = session.scalar(select(PointWallet).where(PointWallet.user_id == user.id))
    if wallet is not None:
        return user, wallet

    bonus = signup_bonus()
    wallet = PointWallet(user_id=user.id, balance=bonus)
    session.add(wallet)
    try:
        session.flush()
        if bonus > 0:
            session.add(
                PointLedger(
                    user_id=user.id,
                    delta=bonus,
                    reason="signup",
                    ref=None,
                    balance_after=bonus,
                )
            )
        session.commit()
        session.refresh(wallet)
        return user, wallet
    except IntegrityError:
        # 并发首次访问：另一个请求已经开户，回滚后读它的。
        session.rollback()
        wallet = session.scalar(select(PointWallet).where(PointWallet.user_id == user.id))
        if wallet is None:
            raise
        return user, wallet


def _ad_count_today(session: Session, user_id: int) -> int:
    start = _day_start()
    return int(
        session.scalar(
            select(func.count(AdReward.id)).where(
                AdReward.user_id == user_id, AdReward.created_at >= start
            )
        )
        or 0
    )


def wallet_info(session: Session, anonymous_id: str | None) -> dict[str, Any]:
    """给 `/v1/points/me` 用的钱包快照。功能关闭时不碰数据库。"""
    provider = ad_provider()
    base: dict[str, Any] = {
        "enabled": False,
        "balance": 0,
        "cost_per_turn": cost_per_turn(),
        "signup_bonus": signup_bonus(),
        "ad_reward": ad_reward(),
        "ad_daily_limit": ad_daily_limit(),
        "ad_today": 0,
        "ad_remaining_today": 0,
        "ad_provider": provider,
        "ad_mock_enabled": ad_mock_enabled(),
        "ad_pangle_configured": bool(pangle_security_key()),
        "packages": point_packages(),
        "purchase_provider": purchase_provider(),
        "stripe_mock_enabled": stripe_mock_enabled(),
        "stripe_webhook_configured": bool(stripe_webhook_secret()),
        "adsense_client_id": adsense_client_id(),
        "adsense_slot_id": adsense_slot_id(),
    }
    if not enabled():
        return base

    user, wallet = _get_or_create_wallet(session, anonymous_id)
    today = _ad_count_today(session, user.id) if provider != "none" else 0
    limit = ad_daily_limit()
    base.update(
        {
            "enabled": True,
            "balance": int(wallet.balance),
            "ad_today": today,
            "ad_remaining_today": max(0, limit - today),
        }
    )
    return base


def _insufficient(cost: int, balance: int) -> HTTPException:
    return HTTPException(
        status_code=402,
        detail="点数不足（需要 {} 点，当前 {} 点）。看广告领点数后再试。".format(
            cost, balance
        ),
        headers={"X-Points-Balance": str(balance), "X-Points-Cost": str(cost)},
    )


def ensure_affordable(
    session: Session,
    anonymous_id: str | None,
    x_deepseek_key: str | None = None,
    cost: int | None = None,
) -> int | None:
    """调用模型前的余额检查；不够直接 402，够了返回本次要扣的点数。

    返回 None 表示这次不扣点（功能关闭 / 自带 key / 单轮成本为 0）。
    """
    if x_deepseek_key or not enabled():
        return None
    amount = cost_per_turn() if cost is None else cost
    if amount <= 0:
        return None
    _user, wallet = _get_or_create_wallet(session, anonymous_id)
    if int(wallet.balance) < amount:
        raise _insufficient(amount, int(wallet.balance))
    return amount


def charge(
    session: Session,
    anonymous_id: str | None,
    x_deepseek_key: str | None = None,
    reason: str = "chat",
    ref: str | None = None,
    cost: int | None = None,
) -> int | None:
    """扣点并记流水，返回扣后余额；不扣点时返回 None。

    用一条带 `balance >= cost` 条件的 UPDATE 原子扣减，并发请求不会扣成负数。
    """
    if x_deepseek_key or not enabled():
        return None
    amount = cost_per_turn() if cost is None else cost
    if amount <= 0:
        return None
    user, wallet = _get_or_create_wallet(session, anonymous_id)
    result = session.execute(
        update(PointWallet)
        .where(PointWallet.user_id == user.id, PointWallet.balance >= amount)
        .values(balance=PointWallet.balance - amount, updated_at=utcnow())
    )
    if result.rowcount != 1:
        session.rollback()
        balance = session.scalar(
            select(PointWallet.balance).where(PointWallet.user_id == user.id)
        )
        raise _insufficient(amount, int(balance or 0))
    new_balance = int(
        session.scalar(
            select(PointWallet.balance).where(PointWallet.user_id == user.id)
        )
        or 0
    )
    session.add(
        PointLedger(
            user_id=user.id,
            delta=-amount,
            reason=(reason or "chat")[:32],
            ref=(str(ref)[:128] if ref else None),
            balance_after=new_balance,
        )
    )
    session.commit()
    return new_balance


class AdLimitError(Exception):
    """今日广告奖励次数已达上限。"""


class AdTransConflict(Exception):
    """同一个 trans_id 被另一个用户使用。"""


def credit_ad_reward(
    session: Session,
    anonymous_id: str | None,
    trans_id: str,
    provider: str = "mock",
) -> tuple[int, bool]:
    """广告看完入账，返回 (余额, 是否本次新入账)。

    同一 `trans_id` 重复回调只入账一次；每日次数上限按用户自然日（UTC）计。
    """
    trans_id = (trans_id or "").strip()[:128]
    if not trans_id:
        raise ValueError("trans_id 不能为空")
    user, wallet = _get_or_create_wallet(session, anonymous_id)
    existing = session.scalar(select(AdReward).where(AdReward.trans_id == trans_id))
    if existing is not None:
        current = session.scalar(
            select(PointWallet.balance).where(PointWallet.user_id == user.id)
        )
        if existing.user_id != user.id:
            raise AdTransConflict(trans_id)
        return int(current or 0), False

    limit = ad_daily_limit()
    if limit <= 0:
        raise AdLimitError(trans_id)
    reward = ad_reward()
    try:
        session.add(
            AdReward(
                provider=(provider or "mock")[:32],
                trans_id=trans_id,
                user_id=user.id,
                reward=reward,
            )
        )
        session.flush()
        # 同一事务里再数一次今日次数（含刚插入这条），防止并发绕过上限。
        if _ad_count_today(session, user.id) > limit:
            session.rollback()
            raise AdLimitError(trans_id)
        session.execute(
            update(PointWallet)
            .where(PointWallet.user_id == user.id)
            .values(balance=PointWallet.balance + reward, updated_at=utcnow())
        )
        new_balance = int(
            session.scalar(
                select(PointWallet.balance).where(PointWallet.user_id == user.id)
            )
            or 0
        )
        session.add(
            PointLedger(
                user_id=user.id,
                delta=reward,
                reason="ad_reward",
                ref=trans_id,
                balance_after=new_balance,
            )
        )
        session.commit()
        return new_balance, True
    except IntegrityError:
        session.rollback()
        existing = session.scalar(select(AdReward).where(AdReward.trans_id == trans_id))
        if existing is not None and existing.user_id == user.id:
            current = session.scalar(
                select(PointWallet.balance).where(PointWallet.user_id == user.id)
            )
            return int(current or 0), False
        if existing is not None:
            raise AdTransConflict(trans_id) from None
        raise


class OrderNotFound(Exception):
    """订单不存在。"""


class OrderNotPayable(Exception):
    """订单不是 pending 状态，无法完成支付。"""


def create_pending_order(
    session: Session, anonymous_id: str | None, package_id: str
) -> tuple[PointOrder, dict[str, Any]]:
    """创建一笔待支付订单；套餐只能从服务端目录里取，不信客户端传的价格/点数。"""
    package = find_package(package_id)
    if package is None:
        raise ValueError("unknown package")
    user, _wallet = _get_or_create_wallet(session, anonymous_id)
    order = PointOrder(
        user_id=user.id,
        package_id=package["id"],
        points=package["points"],
        amount_cents=package["amount_cents"],
        currency=package["currency"],
        provider="stripe",
        status="pending",
    )
    session.add(order)
    session.commit()
    session.refresh(order)
    return order, package


def complete_order(
    session: Session, order_id: int, session_id: str | None = None
) -> tuple[int, bool]:
    """把 pending 订单置为 paid 并加点，返回 (余额, 是否本次新入账)。

    条件 UPDATE 只在 pending 上成功；重复 webhook / 并发回调只入账一次。
    """
    order = session.get(PointOrder, int(order_id))
    if order is None:
        raise OrderNotFound(str(order_id))
    if session_id and not order.provider_session_id:
        order.provider_session_id = str(session_id)[:255]
        session.commit()
    result = session.execute(
        update(PointOrder)
        .where(PointOrder.id == order.id, PointOrder.status == "pending")
        .values(status="paid", paid_at=utcnow())
    )
    if result.rowcount != 1:
        session.rollback()
        order = session.get(PointOrder, int(order_id))
        if order is None:
            raise OrderNotFound(str(order_id))
        if order.status == "paid":
            balance = session.scalar(
                select(PointWallet.balance).where(PointWallet.user_id == order.user_id)
            )
            return int(balance or 0), False
        raise OrderNotPayable(str(order_id))

    session.execute(
        update(PointWallet)
        .where(PointWallet.user_id == order.user_id)
        .values(balance=PointWallet.balance + order.points, updated_at=utcnow())
    )
    new_balance = int(
        session.scalar(
            select(PointWallet.balance).where(PointWallet.user_id == order.user_id)
        )
        or 0
    )
    session.add(
        PointLedger(
            user_id=order.user_id,
            delta=order.points,
            reason="purchase",
            ref="order:{}".format(order.id),
            balance_after=new_balance,
        )
    )
    session.commit()
    return new_balance, True


def stripe_api_post(
    path: str, data: dict[str, Any], secret: str, timeout: float = 15.0
) -> dict[str, Any]:
    """调用 Stripe REST API（application/x-www-form-urlencoded）。

    测试里 monkeypatch 这个函数，不联网也能验证下单参数。
    """
    body = urllib.parse.urlencode(data).encode("utf-8")
    request = urllib.request.Request(
        "https://api.stripe.com/v1" + path,
        data=body,
        headers={
            "Authorization": "Bearer {}".format(secret),
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as resp:  # noqa: S310 - 固定 https 域名
        return json.loads(resp.read().decode("utf-8"))


def verify_stripe_signature(
    secret: str,
    payload: bytes,
    header: str | None,
    tolerance: int = 300,
    now: float | None = None,
) -> bool:
    """校验 Stripe webhook 的 `Stripe-Signature` 头。

    签名是 HMAC-SHA256(`t.payload`)；同时校验时间戳，过期签名拒收。
    """
    if not secret or not header:
        return False
    timestamp: int | None = None
    signatures: list[str] = []
    for part in header.split(","):
        key, _, value = part.strip().partition("=")
        if key == "t":
            try:
                timestamp = int(value)
            except ValueError:
                return False
        elif key == "v1":
            signatures.append(value)
    if timestamp is None or not signatures:
        return False
    current = time.time() if now is None else now
    if abs(current - timestamp) > tolerance:
        return False
    signed = "{}.".format(timestamp).encode("utf-8") + payload
    expected = hmac.new(secret.encode("utf-8"), signed, hashlib.sha256).hexdigest()
    return any(hmac.compare_digest(expected, sig) for sig in signatures)


def pangle_sign(security_key: str, trans_id: str) -> str:
    """穿山甲服务端奖励回调签名：sha256("<SecurityKey>:<trans_id>")。"""
    return hashlib.sha256("{}:{}".format(security_key, trans_id).encode("utf-8")).hexdigest()


def verify_pangle_sign(security_key: str, trans_id: str, sign: str | None) -> bool:
    if not security_key or not trans_id or not sign:
        return False
    expected = pangle_sign(security_key, trans_id)
    return hmac.compare_digest(expected, (sign or "").strip().lower())
