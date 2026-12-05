# -*- coding: utf-8 -*-
"""双人合盘：把两张确定性排盘算成一组可解释的匹配维度。

这里做的是**结构比较**，不是“合不合”的判决：

- 八字：日主五行生克、日支六合/三合/六冲/六害/相刑、五行互补、生肖关系；
- 星盘：太阳/月亮/上升的元素组合、金星火星的跨盘相位、沟通与稳定维度；
- 姓名：人格五行生克、三才配置、五格吉凶（现代五格体系，不是古籍）。

输出统一为 ``{score, dimensions, highlights, frictions, summary}``，
``interpret.read`` 再结合古籍片段讲成人话。分数只用于排序和展示，
不传进 prompt 当“命运结论”。
"""
from __future__ import annotations

from itertools import product
from typing import Any

GAN_ELEMENT = {
    "甲": "木", "乙": "木", "丙": "火", "丁": "火", "戊": "土",
    "己": "土", "庚": "金", "辛": "金", "壬": "水", "癸": "水",
}
ZHI_ELEMENT = {
    "寅": "木", "卯": "木", "巳": "火", "午": "火",
    "申": "金", "酉": "金", "亥": "水", "子": "水",
    "辰": "土", "戌": "土", "丑": "土", "未": "土",
}
SHENG = {"木": "火", "火": "土", "土": "金", "金": "水", "水": "木"}
KE = {"木": "土", "土": "水", "水": "火", "火": "金", "金": "木"}

LIU_HE = {frozenset(p) for p in (
    ("子", "丑"), ("寅", "亥"), ("卯", "戌"), ("辰", "酉"), ("巳", "申"), ("午", "未"),
)}
LIU_CHONG = {frozenset(p) for p in (
    ("子", "午"), ("丑", "未"), ("寅", "申"), ("卯", "酉"), ("辰", "戌"), ("巳", "亥"),
)}
LIU_HAI = {frozenset(p) for p in (
    ("子", "未"), ("丑", "午"), ("寅", "巳"), ("卯", "辰"), ("申", "亥"), ("酉", "戌"),
)}
SAN_HE = (
    {"申", "子", "辰"}, {"亥", "卯", "未"}, {"寅", "午", "戌"}, {"巳", "酉", "丑"},
)
XING = {frozenset(p) for p in (
    ("子", "卯"), ("寅", "巳"), ("巳", "申"), ("申", "寅"),
    ("丑", "戌"), ("戌", "未"), ("未", "丑"),
)}


def _rel(x: str, y: str) -> str:
    if x == y:
        return "同"
    if SHENG.get(x) == y:
        return "x生y"
    if SHENG.get(y) == x:
        return "y生x"
    if KE.get(x) == y:
        return "x克y"
    if KE.get(y) == x:
        return "y克x"
    return "平"


def _branch_score(a: str, b: str) -> tuple[int, str, str]:
    """返回 (分数, 关系名, 说明)。"""
    pair = frozenset((a, b))
    if a == b:
        return 64, "同支", "日支相同，节奏接近，也容易在同一个点上固执。"
    if pair in LIU_HE:
        return 86, "六合", "日支六合，日常相处容易有默契，很多话不用解释。"
    if any(a in group and b in group for group in SAN_HE):
        return 80, "三合", "日支三合，遇到事情容易站在同一边。"
    if pair in LIU_CHONG:
        return 42, "六冲", "日支相冲，生活节奏和边界感容易顶牛，需要把话说开。"
    if pair in LIU_HAI:
        return 50, "六害", "日支相害，小事上容易互相消耗，别把情绪憋着。"
    if pair in XING:
        return 48, "相刑", "日支相刑，争执时容易翻旧账，约定好冷静时间会有帮助。"
    return 60, "平", "日支之间没有明显的合冲，关系更多靠后天相处。"


def _zodiac_delta(a: str, b: str) -> tuple[int, list[str], list[str]]:
    """生肖关系按年支算。传进来的是生肖名，先折回地支。"""
    animal_to_zhi = {
        "鼠": "子", "牛": "丑", "虎": "寅", "兔": "卯", "龙": "辰", "蛇": "巳",
        "马": "午", "羊": "未", "猴": "申", "鸡": "酉", "狗": "戌", "猪": "亥",
    }
    a, b = animal_to_zhi.get(a, a), animal_to_zhi.get(b, b)
    if not a or not b:
        return 0, [], []
    high, low = [], []
    pair = frozenset((a, b))
    if pair in LIU_HE:
        high.append("生肖六合，长辈缘和家庭场合通常比较顺。")
        return 8, high, low
    if any(a in group and b in group for group in SAN_HE):
        high.append("生肖三合，做事容易互相搭把手。")
        return 5, high, low
    if pair in LIU_CHONG:
        low.append("生肖相冲，节日和家庭安排上容易各有各的想法。")
        return -10, high, low
    if pair in LIU_HAI:
        low.append("生肖相害，遇到分歧时容易冷处理。")
        return -5, high, low
    if pair in XING:
        low.append("生肖相刑，别在气头上做共同决定。")
        return -4, high, low
    return 0, high, low


def _cosine(a: dict[str, int], b: dict[str, int]) -> float:
    keys = ("木", "火", "土", "金", "水")
    dot = sum(int(a.get(k, 0)) * int(b.get(k, 0)) for k in keys)
    na = sum(int(a.get(k, 0)) ** 2 for k in keys) ** 0.5
    nb = sum(int(b.get(k, 0)) ** 2 for k in keys) ** 0.5
    return dot / (na * nb) if na and nb else 0.5


def _compat_bazi(a: dict[str, Any], b: dict[str, Any], subject: str) -> dict[str, Any]:
    a_sizhu = a.get("sizhu") or {}
    b_sizhu = b.get("sizhu") or {}
    a_day = str(a_sizhu.get("日柱") or "")
    b_day = str(b_sizhu.get("日柱") or "")
    a_dm = GAN_ELEMENT.get(a_day[:1], "土")
    b_dm = GAN_ELEMENT.get(b_day[:1], "土")
    a_zhi = a_day[1:2]
    b_zhi = b_day[1:2]

    rel = _rel(a_dm, b_dm)
    dm_score, dm_note = {
        "同": (62, "日主同五行，彼此容易理解，但也容易互不相让。"),
        "x生y": (78, "你的日主生对方的日主，你更容易主动付出、照顾对方。"),
        "y生x": (72, "对方的日主生你的日主，对方更容易在你身上花心思。"),
        "x克y": (56, "你的日主克对方的日主，关系里你更容易想主导。"),
        "y克x": (58, "对方的日主克你的日主，你会更常感到被推着走。"),
    }.get(rel, (60, "两人日主五行关系平缓。"))

    branch, branch_name, branch_note = _branch_score(a_zhi, b_zhi)

    wa = a.get("wuxing") or {}
    wb = b.get("wuxing") or {}
    ma = set(a.get("wuxing_missing") or [])
    mb = set(b.get("wuxing_missing") or [])
    cover = 0
    for e in ma:
        if int(wb.get(e, 0)) >= 2:
            cover += 8
    for e in mb:
        if int(wa.get(e, 0)) >= 2:
            cover += 8
    # 两人都缺的五行：分数用个数，文案要写出缺哪几行，所以留着集合本身。
    gap = ma & mb
    same_gap = len(gap)
    cos = _cosine(wa, wb)
    complement = 58 + min(cover, 16) - (6 if same_gap else 0)
    if cos > 0.92:
        complement -= 4
    complement = int(max(35, min(92, complement)))

    zodiac, zodiac_high, zodiac_low = _zodiac_delta(
        str(a.get("shengxiao") or ""), str(b.get("shengxiao") or "")
    )
    # 生肖取的是年支，这里用干支年的地支；没有就直接按生肖名查不到，给中性分。
    stable = int(round(branch * 0.60 + (62 + zodiac) * 0.25 + complement * 0.15))
    attraction = int(round(dm_score * 0.55 + branch * 0.45))

    communication = 62
    if rel in ("x生y", "y生x"):
        communication += 8
    if cos < 0.80:
        communication += 6
    if branch_name in ("六冲", "六害", "相刑"):
        communication -= 8
    communication = int(max(35, min(90, communication)))

    dims = [
        {"name": "吸引力", "score": attraction, "note": dm_note},
        {"name": "沟通方式", "score": communication, "note": "五行相似度 {:.0%}；{}".format(cos, branch_note)},
        {"name": "互补程度", "score": complement, "note": (
            "五行能互相补位，遇到缺口时更容易拉对方一把。" if cover >= 8 else
            "五行结构比较接近，同频但也容易一起忽略同一件事。" if same_gap else
            "五行互补不明显，更多靠分工和沟通。"
        )},
        {"name": "长期稳定", "score": stable, "note": branch_note},
    ]
    score = int(round(attraction * 0.30 + communication * 0.20 + complement * 0.25 + stable * 0.25))

    highlights = [branch_note] if branch_name in ("六合", "三合") else []
    if rel in ("x生y", "y生x"):
        highlights.append("日主相生，一方愿意先低头、先照顾，关系里有人情味。")
    if cover >= 8:
        highlights.append("五行互补：你缺的正好是对方多的，遇到事能补位。")
    highlights.extend(zodiac_high)
    if not highlights:
        highlights.append("盘面上没有特别强的合局，优势主要来自后天相处和共同经历。")

    frictions = []
    if branch_name in ("六冲", "六害", "相刑"):
        frictions.append(branch_note)
    if rel in ("x克y", "y克x"):
        frictions.append(dm_note)
    if same_gap:
        frictions.append("两人都偏缺「{}」，压力大时可能一起忽略同一类问题。".format("、".join(sorted(gap))))
    frictions.extend(zodiac_low)
    if not frictions:
        frictions.append("没有明显的结构性冲突，注意别把“合”当成不用沟通的理由。")

    return {
        "score": score,
        "dimensions": dims,
        "highlights": highlights,
        "frictions": frictions,
        "summary": _summary(subject, "八字", score, a_dm, b_dm, branch_name),
    }


ELEMENT_PAIR = {
    frozenset(("火", "风")): 85, frozenset(("土", "水")): 85,
    frozenset(("火", "土")): 55, frozenset(("火", "水")): 45,
    frozenset(("风", "土")): 50, frozenset(("风", "水")): 55,
}


def _element_pair(x: str, y: str) -> int:
    if x == y:
        return 70
    return ELEMENT_PAIR.get(frozenset((x, y)), 62)


def _aspect_score(lon_a: float, lon_b: float) -> int | None:
    diff = abs((lon_a - lon_b) % 360.0)
    diff = min(diff, 360.0 - diff)
    for angle, score, orb in ((0, 82, 8), (60, 75, 4), (90, 48, 6), (120, 85, 6), (180, 55, 8)):
        if abs(diff - angle) <= orb:
            return score
    return None


def _planet(chart: dict[str, Any], name: str) -> dict[str, Any] | None:
    return next((p for p in chart.get("planets") or [] if p.get("name") == name), None)


def _compat_astro(a: dict[str, Any], b: dict[str, Any], subject: str) -> dict[str, Any]:
    from .astro import ELEMENTS

    def sun(chart):
        return _planet(chart, "太阳") or {}

    def moon(chart):
        return _planet(chart, "月亮") or {}

    def merc(chart):
        return _planet(chart, "水星") or {}

    def venus(chart):
        return _planet(chart, "金星") or {}

    def mars(chart):
        return _planet(chart, "火星") or {}

    def elem(p):
        return ELEMENTS.get(str(p.get("sign") or ""), "")

    sun_pair = _element_pair(elem(sun(a)), elem(sun(b)))
    moon_pair = _element_pair(elem(moon(a)), elem(moon(b)))
    merc_pair = _element_pair(elem(merc(a)), elem(merc(b)))
    asc_pair = _element_pair(
        ELEMENTS.get(str((a.get("asc") or {}).get("sign") or ""), ""),
        ELEMENTS.get(str((b.get("asc") or {}).get("sign") or ""), ""),
    )

    def cross(p1, p2):
        name1, name2 = p1.get("name"), p2.get("name")
        if not name1 or not name2:
            return None
        return _aspect_score(float(p1.get("lon") or 0), float(p2.get("lon") or 0))

    attraction_aspects = [
        cross(venus(a), mars(b)), cross(mars(a), venus(b)),
        cross(sun(a), sun(b)), cross(venus(a), venus(b)),
    ]
    attraction_hits = [x for x in attraction_aspects if x is not None]
    attraction = int(round(
        sum(attraction_hits) / len(attraction_hits) * 0.55 + sun_pair * 0.25 + asc_pair * 0.20
        if attraction_hits else sun_pair * 0.6 + asc_pair * 0.4
    ))

    mood_aspect = cross(moon(a), moon(b))
    mood = int(round(moon_pair * 0.65 + (mood_aspect if mood_aspect is not None else 60) * 0.35))

    comm_aspect = cross(merc(a), merc(b))
    communication = int(round(merc_pair * 0.65 + (comm_aspect if comm_aspect is not None else 60) * 0.35))

    def element_mix(chart):
        counts = chart.get("elements") or {}
        return [float(counts.get(k) or 0) for k in ("火", "土", "风", "水")]

    def mix_similarity(x, y):
        """元素分布余弦相似度；两边各自总量相同，天然落在 0~1。"""
        dot = sum(i * j for i, j in zip(x, y))
        norm = (sum(i * i for i in x) ** 0.5) * (sum(j * j for j in y) ** 0.5)
        if not norm:
            return 62.0
        return 40 + dot / norm * 55

    mix_pair = mix_similarity(element_mix(a), element_mix(b))
    stability = int(round(mix_pair * 0.20 + moon_pair * 0.40 + asc_pair * 0.40))

    dims = [
        {"name": "吸引力", "score": max(30, min(95, attraction)),
         "note": "太阳元素组合与金星/火星跨盘相位共同决定第一眼的化学反应。"},
        {"name": "情绪默契", "score": max(30, min(95, mood)),
         "note": "月亮星座元素 {} / {}：{}".format(
             elem(moon(a)), elem(moon(b)),
             "情绪表达方式接近，容易接住对方。" if moon_pair >= 75 else "情绪表达节奏不同，需要把需求说出来。")},
        {"name": "沟通方式", "score": max(30, min(95, communication)),
         "note": "水星元素与跨盘相位；差异大不代表不能聊，只代表要更明确。"},
        {"name": "长期稳定", "score": max(30, min(95, stability)),
         "note": "上升/月亮元素与整体元素分布决定日常节奏；分布接近更省力，差异大更有新鲜感。"},
    ]
    score = int(round(
        dims[0]["score"] * 0.30 + dims[1]["score"] * 0.25
        + dims[2]["score"] * 0.20 + dims[3]["score"] * 0.25
    ))
    highlights = []
    if sun_pair >= 85:
        highlights.append("太阳元素相生，相处时容易觉得“对方懂我的节奏”。")
    if moon_pair >= 85:
        highlights.append("月亮元素和谐，情绪低落时更容易被接住。")
    if any(x in (82, 85) for x in attraction_hits):
        highlights.append("金星/火星有和谐相位，吸引力和行动节奏比较合拍。")
    if not highlights:
        highlights.append("盘面没有特别强的和谐相位，优势更多来自共同经历和主动表达。")
    frictions = []
    if moon_pair < 60:
        frictions.append("月亮元素差异大，一个想立刻说开、一个想先消化，容易误会。")
    if any(x == 48 for x in attraction_hits):
        frictions.append("金星/火星有四分相，热度够但节奏容易拧着来。")
    if not frictions:
        frictions.append("没有明显的跨盘硬相位，注意别把新鲜感当成长期默契。")
    return {
        "score": score,
        "dimensions": dims,
        "highlights": highlights,
        "frictions": frictions,
        "summary": _summary(subject, "星盘", score, elem(sun(a)), elem(sun(b)), "跨盘相位"),
    }


def _name_level_score(level: str) -> int:
    text = str(level or "")
    if "大吉" in text:
        return 82
    if "吉" in text:
        return 72
    if "凶" in text:
        return 42
    return 60


def _compat_name(a: dict[str, Any], b: dict[str, Any], subject: str) -> dict[str, Any]:
    wa = str(((a.get("wuge") or {}).get("ren") or {}).get("wuxing") or "")
    wb = str(((b.get("wuge") or {}).get("ren") or {}).get("wuxing") or "")
    rel = _rel(wa, wb)
    base = {"同": 64, "x生y": 80, "y生x": 76, "x克y": 52, "y克x": 55}.get(rel, 60)
    level_a = _name_level_score(str((a.get("sancai") or {}).get("level") or ""))
    level_b = _name_level_score(str((b.get("sancai") or {}).get("level") or ""))
    lvl = int(round((level_a + level_b) / 2))

    a_chars = {str(c.get("wuxing") or "") for c in a.get("chars") or [] if c.get("wuxing")}
    b_chars = {str(c.get("wuxing") or "") for c in b.get("chars") or [] if c.get("wuxing")}
    overlap = len(a_chars & b_chars) / max(1, len(a_chars | b_chars))
    complement = int(round(55 + (1 - overlap) * 28))
    communication = int(round(base * 0.65 + lvl * 0.35))
    stable = int(round(lvl * 0.55 + complement * 0.45))
    attraction = int(round(base * 0.7 + lvl * 0.3))
    dims = [
        {"name": "吸引力", "score": attraction, "note": "人格五行关系：{}".format(rel)},
        {"name": "沟通方式", "score": communication, "note": "三才吉凶与人格五行的组合。"},
        {"name": "互补程度", "score": complement, "note": "两人用字五行的重合度 {:.0%}。".format(overlap)},
        {"name": "长期稳定", "score": stable, "note": "姓名合盘是现代五格体系的延伸，只作参考。"},
    ]
    score = int(round(attraction * 0.3 + communication * 0.25 + complement * 0.2 + stable * 0.25))
    highlights = []
    if rel in ("x生y", "y生x"):
        highlights.append("人格五行相生，名字的气场上有一方愿意先付出。")
    if lvl >= 72:
        highlights.append("两人的三才配置都偏吉，名字读起来也比较顺。")
    if not highlights:
        highlights.append("姓名层面没有明显加分项，重点看现实中的相处。")
    frictions = []
    if rel in ("x克y", "y克x"):
        frictions.append("人格五行相克，意见不合时容易各说各的。")
    if lvl < 55:
        frictions.append("至少一方的三才配置偏弱，别把名字当成关系的主要解释。")
    if not frictions:
        frictions.append("姓名合盘能说的有限，别用它替代真实沟通。")
    return {
        "score": score,
        "dimensions": dims,
        "highlights": highlights,
        "frictions": frictions,
        "summary": _summary(subject, "姓名", score, wa, wb, "人格五行"),
    }


def _summary(subject: str, system: str, score: int, a: str, b: str, key: str) -> str:
    if score >= 80:
        tone = "整体匹配度偏高"
    elif score >= 70:
        tone = "整体比较合"
    elif score >= 60:
        tone = "整体中等，需要磨合"
    elif score >= 50:
        tone = "差异比较明显，需要主动沟通"
    else:
        tone = "结构差异较大，别硬套“合不合”"
    return "按{}看，{}（{} 分）。核心看点是{}：{}与{}的关系。分数只是观察角度，不是结论。".format(
        system, tone, score, key, a or "?", b or "?"
    )


def compatibility(system: str, a: dict[str, Any], b: dict[str, Any], subject: str = "姻缘") -> dict[str, Any]:
    """算双人合盘。system: bazi / astro / name。"""
    system = str(system or "").strip()
    if system == "bazi":
        data = _compat_bazi(a, b, subject)
    elif system == "astro":
        data = _compat_astro(a, b, subject)
    elif system == "name":
        data = _compat_name(a, b, subject)
    else:
        raise ValueError("不支持的合盘体系：%s" % system)

    score = int(data["score"])
    level = ("很合" if score >= 82 else "比较合" if score >= 72 else
             "中等" if score >= 62 else "需要磨合" if score >= 52 else "差异较大")
    return {
        "kind": "compat",
        "system": system,
        "subject": subject,
        "score": score,
        "level": level,
        "dimensions": data["dimensions"],
        "highlights": data["highlights"],
        "frictions": data["frictions"],
        "summary": data["summary"],
    }
