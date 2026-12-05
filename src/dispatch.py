# -*- coding: utf-8 -*-
"""把「意图」翻译成「计划」：走哪条路、用哪档模型、为什么。

这一层只做决策，不执行。执行仍由调用方按原路径完成，所以可以先跑
``shadow``：每轮都算一份计划，但不动真实路由；计划与实际结果一起写进
响应的 ``router_plan`` 并落一条对比日志，攒够样本再切 ``on``。

计划里的 path
-------------
- ``read``    整盘解读（盘面是主证据）
- ``refuse``  敏感医疗/投资/法律诉求：确定性拒答，不调模型
- ``light``   问候、系统问题：小模型直接答，不检索
- ``rag``     普通检索问答
- ``multi``   深问 + 附盘：多段综合（成本高，仅在有盘时建议）

为什么深问无盘不直接上 multi：多智能体一次要跑 5–10 个模型调用，
纯文本深问用大模型 + 检索已经够；只有盘面需要跨章节综合时才值得。

开关
----
``MINGLI_DISPATCH=off|shadow|on``，默认 ``shadow``。``on`` 的执行接线
尚未完成，现阶段一律按 shadow 运行并打一条警告——不假装已经接管路由。
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass

import envelope
import intent as intent_mod
import vision

OFF = "off"
SHADOW = "shadow"
ON = "on"
STAGES = (OFF, SHADOW, ON)

DEFAULT_STAGE = SHADOW


def _env(name: str, default: str = "") -> str:
    value = os.environ.get(name)
    return value.strip() if value is not None and value.strip() else default


def requested_stage() -> str:
    raw = _env("MINGLI_DISPATCH", DEFAULT_STAGE).lower()
    return raw if raw in STAGES else DEFAULT_STAGE


def stage() -> str:
    """当前生效阶段。``on`` 还没接线，按 shadow 执行。"""
    requested = requested_stage()
    return OFF if requested == OFF else SHADOW


def enabled() -> bool:
    return stage() != OFF


@dataclass(frozen=True)
class Plan:
    path: str
    tier: str
    intent: intent_mod.Intent
    reason: str
    signals: tuple[str, ...] = ()
    requested_mode: str = "rag"
    requested_tier: str = "auto"
    vision_features: tuple[str, ...] = ()

    def as_dict(self) -> dict:
        return {
            "path": self.path,
            "tier": self.tier,
            "reason": self.reason,
            "signals": list(self.signals),
            "intent": self.intent.as_dict(),
            "requested_mode": self.requested_mode,
            "requested_tier": self.requested_tier,
            "vision_features": list(self.vision_features),
            "stage": stage(),
        }


def _with_requested_tier(tier: str, requested: str) -> tuple[str, tuple[str, ...]]:
    if requested in ("small", "large"):
        return requested, ("请求强制档位：" + requested,)
    return tier, ()


def plan(
    question: str,
    *,
    task: str = "ask",
    mode: str = "rag",
    tier: str = "auto",
    chart: dict | None = None,
    image=None,
    history: list | None = None,
    parser=None,
) -> Plan:
    """算出本轮建议计划。纯函数：不读写库、不调模型（除非显式传 parser）。"""
    found = intent_mod.classify(
        question, task=task, chart=chart, history=history, parser=parser
    )
    signals: list[str] = list(found.signals)

    if found.name == intent_mod.SENSITIVE_ADVICE:
        return Plan(
            path="refuse", tier="small", intent=found,
            reason="敏感诉求：确定性拒答，不生成可执行建议",
            signals=tuple(signals), requested_mode=mode, requested_tier=tier,
        )

    if task == "read":
        return Plan(
            path="read", tier="large", intent=found,
            reason="整体解读：盘面是主证据",
            signals=tuple(signals), requested_mode=mode, requested_tier=tier,
        )

    features: tuple[str, ...] = ()
    if image is not None:
        if vision.enabled():
            features = vision.features(image)
            signals.append("视觉特征：{} 项".format(len(features)))
        else:
            signals.append("图片未启用视觉（照片默认不上传）")

    if found.name in (intent_mod.GREET, intent_mod.META):
        return Plan(
            path="light", tier="small", intent=found,
            reason="轻问答：不需要检索",
            signals=tuple(signals), requested_mode=mode, requested_tier=tier,
        )

    chosen_tier = "auto"
    path = "rag"
    reason = "默认检索问答"

    if found.name == intent_mod.FORTUNE_EVAL:
        path = "multi" if chart else "rag"
        chosen_tier = "large"
        reason = "评价类问题 + 附盘：按总论综合作答" if chart else "评价类问题：大模型检索作答"
    elif found.name == intent_mod.DEEP:
        path = "multi" if chart else "rag"
        chosen_tier = "large"
        reason = "深问 + 附盘：多段综合" if chart else "深问：大模型检索作答"
    elif found.name == intent_mod.DEFINITION:
        chosen_tier = "small"
        reason = "单跳释义：小模型检索作答"
    elif found.name == intent_mod.FOLLOWUP:
        reason = "上下文追问：检索补足指代"

    chosen_tier, tier_signals = _with_requested_tier(chosen_tier, tier)
    signals.extend(tier_signals)

    return Plan(
        path=path, tier=chosen_tier, intent=found, reason=reason,
        signals=tuple(signals), requested_mode=mode, requested_tier=tier,
        vision_features=features,
    )


# 计划侧与执行侧的对应关系。计划描述「该怎么答」，执行可能用不同的部件：
# - 计划说「检索问答」，执行由单 Agent 承担，检索只是它调用的一个工具；
# - 计划说「敏感诉求」，产品口径是边界回答而不是拒答，执行落到单轮通道
#   （chat_reply.boundary），不是真的照计划拒答。
PATH_EQUIVALENT = {("rag", "agent"), ("refuse", "rag")}


def compare(plan: Plan, *, actual_task: str, actual_mode: str,
            actual_tier: str | None) -> dict:
    """计划 vs 实际。用户显式指定的模式/档位不参与对应维度的对账。"""
    actual_path = "read" if actual_task == "read" else actual_mode
    mode_forced = plan.requested_mode in ("agent", "multi")
    tier_forced = plan.requested_tier in ("small", "large")
    return {
        "actual_path": actual_path,
        "actual_tier": actual_tier,
        "path_match": (
            None
            if mode_forced
            else actual_path == plan.path
            or (plan.path, actual_path) in PATH_EQUIVALENT
        ),
        "tier_match": (
            None
            if tier_forced or plan.tier == "auto" or actual_tier in (None, "auto")
            else plan.tier == actual_tier
        ),
        "mode_forced": mode_forced,
        "tier_forced": tier_forced,
    }


def attach(
    result: dict,
    plan: Plan,
    *,
    chart: dict | None = None,
    actual_task: str = "ask",
    actual_mode: str = "rag",
    actual_tier: str | None = None,
    logger: logging.Logger | None = None,
) -> dict:
    """把计划、意图、雷达和对比结果挂到响应上；不改变任何已有字段。

    ``off`` 时完全不动；``shadow`` 只加字段和日志；``on`` 尚未接线，
    同样按 shadow 处理并提示。
    """
    if not enabled() or not isinstance(result, dict):
        return result

    log = logger or logging.getLogger(__name__)
    if requested_stage() == ON:
        log.warning("MINGLI_DISPATCH=on 尚未接线，本轮按 shadow 运行")

    comparison = compare(
        plan, actual_task=actual_task, actual_mode=actual_mode,
        actual_tier=actual_tier,
    )
    envelope.decorate(result, chart=chart, intent=plan.intent)
    result["router_plan"] = dict(plan.as_dict(), compare=comparison)

    log.info(
        "router %s plan=%s/%s actual=%s/%s path_match=%s tier_match=%s intent=%s",
        stage(), plan.path, plan.tier, comparison["actual_path"],
        comparison["actual_tier"], comparison["path_match"],
        comparison["tier_match"], plan.intent.name,
    )
    return result
