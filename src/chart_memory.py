# -*- coding: utf-8 -*-
"""盘面摘要：只留「用来认出这张盘」的几个字段。

盘面不落库这条边界不变：完整盘面和出生时刻都不出库——出生时间是可识别到
个人的信息，属于隐私。但用户需要能认出「上周看的那张八字」是哪一张，
所以允许存一段**摘要**：

- 只从盘面里挑公开的解读字段（四柱、日主、上升、牌名……），
  绝不带 `input`（出生日期、钟点、经纬度）；
- 摘要同时会进 prompt 的「此前看过的盘」一段，所以必须短：长了既占预算，
  又容易让模型把摘要当成证据。

摘要只用于**认出是哪张盘**，不是回答依据；引用仍然只能来自本轮检索到的片段。
"""
from __future__ import annotations

MAX_CHARS = 200


def _clean(value):
    return str(value or "").strip()


def _join(bits, limit=MAX_CHARS):
    text = " · ".join(bit for bit in bits if bit)
    if len(text) > limit:
        text = text[: limit - 1] + "…"
    return text


def summarize(chart, limit=MAX_CHARS):
    """盘面 → 一行摘要。不合法时返回空串，调用方按「没有摘要」处理。"""
    if not isinstance(chart, dict):
        return ""
    kind = chart.get("kind")
    bits = []

    if kind == "bazi":
        sizhu = chart.get("sizhu") or {}
        pillars = " ".join(_clean(v) for v in sizhu.values() if _clean(v))
        bits.append("八字")
        if pillars:
            bits.append("四柱 " + pillars)
        if _clean(chart.get("day_master")):
            bits.append("日主" + _clean(chart.get("day_master")))
        missing = [_clean(x) for x in (chart.get("wuxing_missing") or []) if _clean(x)]
        if missing:
            bits.append("缺" + "".join(missing))
        current = chart.get("current_dayun") or {}
        if _clean(current.get("ganzhi")):
            bits.append("当前大运" + _clean(current.get("ganzhi")))
    elif kind == "astro":
        bits.append("星盘")
        asc = (chart.get("asc") or {}).get("sign")
        if _clean(asc):
            bits.append("上升" + _clean(asc))
        for planet in chart.get("planets") or []:
            name = _clean(planet.get("name"))
            if name in ("太阳", "月亮"):
                bits.append(name + _clean(planet.get("sign")))
    elif kind == "tarot":
        cards = chart.get("cards") or []
        bits.append("塔罗")
        if _clean(chart.get("spread")):
            bits.append(_clean(chart.get("spread")))
        shown = [
            "{} {}".format(_clean(c.get("name")), _clean(c.get("orientation")))
            for c in cards[:5]
            if _clean(c.get("name"))
        ]
        if shown:
            bits.append(" / ".join(shown))
    elif kind == "name":
        bits.append("姓名")
        if _clean(chart.get("full")):
            bits.append(_clean(chart.get("full")))
        combo = _clean((chart.get("sancai") or {}).get("combo"))
        if combo:
            bits.append("三才" + combo)
        ren = (chart.get("wuge") or {}).get("ren") or {}
        if ren.get("num"):
            bits.append("人格%d" % int(ren["num"]))
    elif kind == "physiognomy":
        subject = _clean(chart.get("subject"))
        features = chart.get("features") or {}
        bits.append(subject or "相术")
        if isinstance(features, dict) and features:
            bits.append("%d 项自述特征" % len(features))
    else:
        return ""

    return _join(bits, limit)


# 进 prompt 的「此前看过的盘」最多带几条：再多也不是记忆，而是一份清单。
MAX_RECORDS = 5

# 每种盘重算所需的参数白名单。只收这几项，别的一律不落库。
PARAM_KEYS = {
    "bazi": ("year", "month", "day", "hour", "minute", "gender"),
    "astro": ("solar", "tz", "lat", "lon", "city"),
    "tarot": ("spread", "seed"),
    "name": ("surname", "given"),
}


def params(chart):
    """从盘面里挑出能重算这张盘的参数；相术与非法盘返回 None。

    相术没有可重算的参数，特征卡是用户自述的原文，不属于「参数」，
    所以一条都不存——摘要里只留「N 项自述特征」。
    """
    if not isinstance(chart, dict):
        return None
    kind = chart.get("kind")
    keys = PARAM_KEYS.get(kind)
    if not keys:
        return None
    source = chart.get("input")
    if not isinstance(source, dict):
        source = chart
    picked = {}
    for key in keys:
        value = source.get(key)
        if isinstance(value, (str, int, float)) and not isinstance(value, bool):
            value = value.strip() if isinstance(value, str) else value
            if value != "":
                picked[key] = value
    if kind == "tarot":
        # seed/spread 在盘面根上，不在 input 里
        for key in keys:
            value = chart.get(key)
            if isinstance(value, (str, int)) and not isinstance(value, bool):
                if value != "":
                    picked[key] = value
    return picked or None



def history_block(records):
    """把落库的盘面记录拼成 prompt 里的一段。

    `records` 可以是 ChartRecord 行，也可以是 dict（测试与老数据都能用）。
    显式标注「只用于认出是哪张盘」：模型不该拿一周前的摘要当论据。
    """
    lines = []
    for record in records or []:
        if len(lines) >= MAX_RECORDS:
            break
        if isinstance(record, dict):
            digest = _clean(record.get("chart_digest") or record.get("digest"))
            created = _clean(record.get("created_at"))
        else:
            digest = _clean(getattr(record, "chart_digest", ""))
            created_at = getattr(record, "created_at", None)
            created = created_at.strftime("%Y-%m-%d") if created_at else ""
        if not digest:
            continue
        lines.append(("- " + (created + " " if created else "") + digest).strip())
    if not lines:
        return ""
    head = "【此前看过的盘（只用于认出用户在说哪张盘，不作为回答证据）】"
    return "\n".join([head] + lines)
