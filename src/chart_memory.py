# -*- coding: utf-8 -*-
"""盘面摘要：只留「用来认出这张盘」的几个字段。

完整盘面不落库：`chart_records` 只存重算这张盘白名单内的参数（出生年月日时、
性别、城市 / 经纬度、塔罗 seed 这类）和下面这段摘要，不存四柱十神、宫位、
解读正文。参数只属于该用户，随会话级联删除，记忆页可单独删除——用户问
「你还记得我吗」时要答得出自己填过的生日，靠的就是这些参数，所以它们是有意
保留的，不是「不出库」。

- 只从盘面里挑公开的解读字段（四柱、日主、上升、牌名……），
  绝不带 `input`（出生日期、钟点、经纬度）；
- 摘要同时会进 prompt 的「此前看过的盘」一段，所以必须短：长了既占预算，
  又容易让模型把摘要当成证据。

摘要只用于**认出是哪张盘**，不是回答依据；引用仍然只能来自本轮检索到的片段。

例外：`profile_block` 另有一段「用户档案」，会带上用户自己填过的姓名、
公历生日、出生地——用户问「你还记得我吗」时要答得出这些，光靠摘要答不出。
这些字段只从**该用户自己的**落库记录里取，只进该用户自己的 prompt，
不写日志、不进检索、不跨用户；展示口径仍由前端「我的记忆」页控制。

档案还分两类：身份类（八字/星盘/测字）进正文，一次性记录（塔罗/相术）
只留一行次数概括。两类混排按时间截断时，当天抽的几组牌会把生日、四柱
挤出档案，用户问「记得我吗」却被回了一段牌面。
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
            bits.append("%d 项识别特征" % len(features))
    else:
        return ""

    return _join(bits, limit)


# 进 prompt 的「此前看过的盘」最多带几条：再多也不是记忆，而是一份清单。
MAX_RECORDS = 5

# 每种盘重算所需的参数白名单。只收这几项，别的一律不落库。
PARAM_KEYS = {
    "bazi": ("year", "month", "day", "hour", "minute", "gender", "city", "lon", "tz"),
    "astro": ("solar", "tz", "lat", "lon", "city"),
    "tarot": ("spread", "seed"),
    "name": ("surname", "given"),
}


def params(chart):
    """从盘面里挑出能重算这张盘的参数；相术与非法盘返回 None。

    相术没有可重算的参数，识别特征原文也不属于「参数」，
    所以一条都不存——摘要里只留「N 项识别特征」。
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



def _record_fields(record):
    """取一条记录的 (kind, digest, created, params_dict)。新旧字段名都认。"""
    if isinstance(record, dict):
        kind = _clean(record.get("kind"))
        digest = _clean(record.get("chart_digest") or record.get("digest"))
        created = _clean(record.get("created_at"))
        raw = record.get("params_json") or record.get("params")
    else:
        kind = _clean(getattr(record, "kind", ""))
        digest = _clean(getattr(record, "chart_digest", ""))
        created_at = getattr(record, "created_at", None)
        created = created_at.strftime("%Y-%m-%d") if created_at else ""
        raw = getattr(record, "params_json", None)
    data = {}
    if isinstance(raw, str):
        try:
            import json

            data = json.loads(raw)
        except Exception:
            data = {}
    elif isinstance(raw, dict):
        data = raw
    return kind, digest, created, data if isinstance(data, dict) else {}


GENDER_LABEL = {"male": "男", "female": "女"}

PROFILE_HEAD = "【用户档案（用户本人在本站排盘/测字留下的记录，只用于认出用户是谁；不是古籍证据，也不据此下命理断言）】"

# 档案最多带几条身份记录：记忆页通常也就几条，多了反而稀释。
MAX_PROFILE_RECORDS = 6

# 档案分两类，不能混在一张单子里按时间倒序截断：
# - 身份类：八字、星盘、测字——用户填过的姓名、生日、出生地，问「你还记得我吗」
#   要答的就是这些，而且长期不变；
# - 一次性类：塔罗、相术——一次抽取，不是「你是谁」的一部分。
# 以前两类混排取最近 6 条，用户当天抽了几组塔罗就把身份记录挤出档案，
# 模型张口就念牌面，答非所问。
IDENTITY_KINDS = ("bazi", "astro", "name")
ONEOFF_KINDS = ("tarot", "physiognomy")


def _birth_text(data):
    """八字记录参数 → 「1995年8月20日 14:30 男」。缺日期就返回空串。"""
    try:
        year = int(data.get("year"))
        month = int(data.get("month"))
        day = int(data.get("day"))
    except (TypeError, ValueError):
        return ""
    text = "%d年%d月%d日" % (year, month, day)
    try:
        hour = int(data.get("hour") or 0)
        minute = int(data.get("minute") or 0)
    except (TypeError, ValueError):
        hour = minute = 0
    if hour or minute:
        text += " %02d:%02d" % (hour, minute)
    gender = GENDER_LABEL.get(_clean(data.get("gender")).lower())
    if gender:
        text += " " + gender
    return text


def _detail_text(kind, data):
    """每种记录里最能认出用户本人的那几项。"""
    if kind == "bazi":
        return _birth_text(data)
    if kind == "astro":
        solar = _clean(data.get("solar")).replace("T", " ")[:16]
        city = _clean(data.get("city"))
        bits = [solar]
        if city:
            bits.append("出生地 " + city)
        return " · ".join(bit for bit in bits if bit)
    if kind == "name":
        return "".join(_clean(data.get(k)) for k in ("surname", "given"))
    return ""


KIND_LABEL = {
    "bazi": "八字",
    "astro": "星盘",
    "tarot": "塔罗",
    "name": "测字",
    "physiognomy": "相术",
}


def _oneoff_summary(records):
    """一次性记录只概括成一行：记「抽过几次」，不记牌面、不记断语。

    用户问「你还记得我吗」时，知道他今天抽过牌是加分的；把三组牌一张张
    念出来，是把「认出你」答成了「牌面复述」，还占了留给生日、四柱的位置。
    """
    counts, dates = {}, []
    for record in records:
        kind, _digest, created, _data = _record_fields(record)
        if kind not in ONEOFF_KINDS:
            continue
        counts[kind] = counts.get(kind, 0) + 1
        if created:
            dates.append(created)
    if not counts:
        return ""
    parts = ["%s %d 次" % (KIND_LABEL.get(kind, kind), n) for kind, n in counts.items()]
    text = "、".join(parts)
    if dates:
        text += "（最近 %s）" % max(dates)
    return "- 一次性记录 · " + text


def profile_block(records):
    """把用户自己的排盘/测字记录拼成一段「我是谁」的档案。

    和 `history_block` 的区别：那一段只说「看过哪些盘」，这一段带上了用户
    本人填过的姓名、公历生日、出生地——因为用户就是在问「你还记得我吗」。
    两段进 prompt 时都显式标注「不是证据」。

    顺序：先身份类（八字/星盘/测字，同一张盘重复排只留一条），再一次
    性记录一行概括。不再按时间倒序把所有种类混排截断。
    """
    items = list(records or [])
    lines, seen = [], set()
    for record in items:
        if len(lines) >= MAX_PROFILE_RECORDS:
            break
        kind, digest, created, data = _record_fields(record)
        if kind not in IDENTITY_KINDS:
            continue
        detail = _detail_text(kind, data)
        key = (kind, detail or digest)
        if key in seen:
            continue
        seen.add(key)
        bits = [KIND_LABEL.get(kind, kind or "记录")]
        if detail:
            bits.append(detail)
        if digest:
            bits.append(digest)
        if created:
            bits.append(created)
        lines.append("- " + " · ".join(bit for bit in bits if bit))
    extra = _oneoff_summary(items)
    if extra:
        lines.append(extra)
    if not lines:
        return ""
    return "\n".join([PROFILE_HEAD] + lines)


def rebuild_bazi(records):
    """用落库参数重算最近一张八字盘；没有可用记录或重算失败返回 None。

    今日运势要在用户只问「今日运势如何」、没带盘面时也接上他本人的日主，
    靠的就是这一步：参数是白名单内的六项，摘要里不含出生信息。
    """
    for record in records or []:
        kind, _, _, data = _record_fields(record)
        if kind != "bazi":
            continue
        try:
            from fortune.bazi import paipan

            return paipan(
                int(data["year"]),
                int(data["month"]),
                int(data["day"]),
                int(data.get("hour") or 0),
                int(data.get("minute") or 0),
                _clean(data.get("gender")) or "male",
                lon=data.get("lon"),
                tz=data.get("tz") or 8.0,
                city=_clean(data.get("city")) or None,
            )
        except Exception:
            continue
    return None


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
