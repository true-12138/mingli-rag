# -*- coding: utf-8 -*-
"""统一响应信封：不管走哪条路，成稿回答都带同样几样东西。

- ``intent``：这一轮认成了什么意图（前端暂时不用，排障与评测要用）；
- ``radar``：盘面能量雷达数据（五行 / 四元素），前端预留位直接吃这份结构；
- ``disclaimer``：合规免责声明，只有原来没有时才补，不覆盖解读模块自己的
  那句更具语境的话。

这里的函数只增不改：已有字段一个都不动，老前端忽略新键即可。雷达数据在
有合法盘面时才有；没有盘就不给空壳，前端按缺省隐藏。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import compliance

WUXING = ("木", "火", "土", "金", "水")
ELEMENTS = ("火", "土", "风", "水")
# 八个字（四干四支），五行计数最大就是 8；前端进度条也按这个上限。
WUXING_MAX = 8


@dataclass(frozen=True)
class Radar:
    title: str
    max: float
    points: tuple[tuple[str, float], ...]

    def as_dict(self) -> dict:
        return {
            "title": self.title,
            "max": self.max,
            "points": [{"name": name, "value": value} for name, value in self.points],
        }


def _num(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return number if number > 0 else 0.0


def _radar(title: str, names: tuple[str, ...], values: dict, top: float) -> Radar:
    return Radar(
        title=title,
        max=top,
        points=tuple((name, _num(values.get(name))) for name in names),
    )


def radar_for(chart: dict | None) -> Radar | None:
    """盘面 → 雷达数据。只认八字与星盘；其他盘种没有合适的维度，返回 None。"""
    if not isinstance(chart, dict):
        return None
    kind = chart.get("kind")
    if kind == "bazi":
        values = chart.get("wuxing")
        if not isinstance(values, dict):
            return None
        return _radar("五行能量", WUXING, values, WUXING_MAX)
    if kind == "astro":
        values = chart.get("elements")
        if not isinstance(values, dict):
            return None
        planets = chart.get("planets")
        count = len(planets) if isinstance(planets, list) else 0
        if count <= 0:
            count = int(sum(_num(values.get(name)) for name in ELEMENTS)) or 1
        return _radar("元素能量", ELEMENTS, values, float(count))
    return None


def decorate(result: dict, *, chart: dict | None = None, intent=None) -> dict:
    """原地补 ``intent`` / ``radar`` / ``disclaimer``，已有值不覆盖。"""
    if not isinstance(result, dict):
        return result
    if intent is not None:
        result.setdefault("intent", intent.as_dict())
    radar = radar_for(chart)
    if radar is not None:
        result.setdefault("radar", radar.as_dict())
    result.setdefault("disclaimer", compliance.DISCLAIMER)
    return result
