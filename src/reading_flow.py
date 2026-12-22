# -*- coding: utf-8 -*-
"""对话式测算流程：用聊天收集槽位，不摆表单。

产品约束（2026-11-24 版）：

- 用户不被要求填一张表，只回答一句一句的问题；
- 体系（八字 / 星盘 / 姓名）由用户自己选——三种体系的接受度不一样；
- 槽位齐了才排盘、检索古籍、调模型，缺什么就问一句人话；
- 服务端不存会话：前端每次把 `slots` 原样带回来，刷新和多标签页都不会丢。

一次 ``step`` 只做一件事：识别意图 → 选体系 → 解析这句话 → 问下一格 →
或者把算好的盘交给 ``fortune.interpret`` 讲成大白话。
"""
from __future__ import annotations

import logging
import os
import re
from datetime import timedelta
from typing import Any

from fortune import interpret
from fortune import name as name_fortune
from fortune.bazi import paipan as paipan_bazi
from fortune.astro import natal_chart
from fortune.compat import compatibility
from fortune.places import CITIES, lookup

import daily
import vision

logger = logging.getLogger(__name__)

SYSTEMS = ("bazi", "astro", "name")
INTENTS = ("daily", "relation", "wealth", "chart", "face", "palm")
RELATIONS = ("love", "friendship")

SYSTEM_META = {
    "bazi": {
        "label": "八字",
        "desc": "用出生年月日时排四柱，传统命理里最常见。",
    },
    "astro": {
        "label": "星盘",
        "desc": "用出生时间排本命盘，看太阳、月亮、上升和相位。",
    },
    "name": {
        "label": "姓名",
        "desc": "用姓名的五格与三才，不需要出生时间，最轻。",
    },
}

INTENT_META = {
    "daily": {"label": "每日运势", "desc": "结合今天的干支看状态与宜忌"},
    "relation": {"label": "关系分析", "desc": "姻缘或友谊，两个人的盘放在一起看"},
    "wealth": {"label": "财运分析", "desc": "看钱从哪来、容易从哪漏"},
    "chart": {"label": "起个盘", "desc": "整体看性格、关系、事业与当下阶段"},
    "face": {"label": "看面相", "desc": "上传一张正脸照，自动识别五官特征"},
    "palm": {"label": "看手相", "desc": "上传一张手掌照，自动识别掌形与掌纹"},
}

PERSON_LABELS = {"a": "你", "b": "对方"}
RELATION_LABELS = {"love": "恋人", "friendship": "朋友"}

DISCLAIMER = interpret.DISCLAIMER

MAX_IMAGE_NOTE = 120
COMPOUND_SURNAMES = {
    "欧阳", "司马", "上官", "诸葛", "东方", "皇甫", "尉迟", "公孙",
    "慕容", "司徒", "令狐", "宇文", "长孙", "夏侯", "南宫", "西门",
    "独孤", "轩辕", "端木", "百里",
}

SHICHEN = {
    "子": 0, "丑": 2, "寅": 4, "卯": 6, "辰": 8, "巳": 10,
    "午": 12, "未": 14, "申": 16, "酉": 18, "戌": 20, "亥": 22,
}
CN_DIGITS = {
    "零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}

FULL_DATE_RE = re.compile(
    r"(?P<y>\d{2,4})\s*[年\-/.]\s*(?P<m>\d{1,2})\s*[月\-/.]\s*(?P<d>\d{1,2})\s*[日号]?"
)
MONTH_DAY_RE = re.compile(r"(?P<m>\d{1,2})\s*月\s*(?P<d>\d{1,2})\s*[日号]?")
TIME_RE = re.compile(
    r"(?:(?P<period>凌晨|早上|早晨|上午|中午|下午|傍晚|晚上)\s*)?"
    r"(?P<h>\d{1,2}|[零〇一二两三四五六七八九十]{1,3})\s*[:：点时]\s*"
    r"(?P<mi>\d{1,2})?\s*(?P<half>半)?\s*分?"
)
UNKNOWN_RE = re.compile(
    r"(不知道|不记得|记不清|记不住|不清楚|忘了|不确定|大概|随便|无所谓)"
)
CITY_SUFFIX_RE = re.compile(
    r"(?:^|[，,。；;、\s]|出生在|出生于|生在|来自|在)([一-龥]{2,6})市"
)
CITY_WORD_RE = re.compile(r"^[一-龥]{2,12}$")
CITY_PREFIX_RE = re.compile(r"^(?:我)?(?:出生在|出生于|生在|来自|在|是)")
CITY_SUFFIX_WORD_RE = re.compile(r"(?:出生|出生地|人|的)+$")
QUESTION_RE = re.compile(
    r"(?:想问|想看看|帮我看看|帮我算算|想算算|看看|问一下|咨询)[:：]?\s*(.+)$"
)
# 判断「这句话是不是还在问今天」：前端会把上一轮的 intent 原样带回来，
# 旧 daily 不能套到用户的新问题上。
DAILY_HINT_RE = re.compile(
    r"今天|今日|明天|后天|昨天|每日|运势|宜忌|黄历|通书|这周|本周|这个月"
)
# 「你忘了我吗」不含「记得」，单靠 lanes 的旧词表匹配不到，这里补上。
MEMORY_RE = re.compile(
    r"记得(我|你|吗|不记得)|还记不记得|"
    r"忘了(我|你|吗)|忘记(我|了)?|把我忘|"
    r"我是谁|我叫什么|我的名字|我姓什么|"
    r"我的(生日|出生地|出生时间|八字)(是|为|多少|在哪|哪天)|"
    r"我出生在|上次(那|这)?张盘|上一次看的盘"
)
# 纯寒暄只回一组入口按钮；其余没命中测算关键词的输入都按日常对话答，
# 不能再统一弹「想先看哪一类？」——那样问什么都是同一句。
GREETING_RE = re.compile(
    r"^(?:你好|您好|嗨|hi|hello|哈喽|哈啰|在吗|在不在|有人吗|"
    r"早上好|上午好|中午好|下午好|晚上好|晚安|谢谢|多谢|好的|ok|"
    r"嗯+|哦+|哈+)[呀啊呢吧吗！!。.,，~～\s]*$",
    re.IGNORECASE,
)


# ---------- 小工具 ----------

def _cn_int(text: str) -> int | None:
    text = str(text or "").strip()
    if not text:
        return None
    if text.isdigit():
        return int(text)
    if text == "十":
        return 10
    if "十" in text:
        left, _, right = text.partition("十")
        tens = CN_DIGITS.get(left, 1) if left else 1
        ones = CN_DIGITS.get(right, 0) if right else 0
        return tens * 10 + ones
    if len(text) == 1 and text in CN_DIGITS:
        return CN_DIGITS[text]
    return None


def _year(raw: str) -> int | None:
    year = int(raw)
    if len(raw) <= 2:
        year = 2000 + year if year <= 30 else 1900 + year
    return year if 1900 <= year <= 2100 else None


def _date_candidates(text: str) -> list[dict[str, int | None]]:
    found: list[dict[str, int | None]] = []
    spans: list[tuple[int, int]] = []
    for match in FULL_DATE_RE.finditer(text):
        year = _year(match.group("y"))
        found.append({
            "year": year,
            "month": int(match.group("m")),
            "day": int(match.group("d")),
        })
        spans.append(match.span())
    for match in MONTH_DAY_RE.finditer(text):
        if any(start <= match.start() < end for start, end in spans):
            continue
        found.append({
            "year": None,
            "month": int(match.group("m")),
            "day": int(match.group("d")),
        })
    return found


def _time_candidates(text: str) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for match in TIME_RE.finditer(text):
        hour = _cn_int(match.group("h"))
        minute = int(match.group("mi") or (30 if match.group("half") else 0))
        if hour is None:
            continue
        period = match.group("period") or ""
        if period in ("下午", "傍晚", "晚上") and hour < 12:
            hour += 12
        elif period == "中午" and hour < 11:
            hour += 12
        elif period == "凌晨" and hour == 12:
            hour = 0
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            out.append((hour, minute))
    for match in re.finditer(r"([子丑寅卯辰巳午未申酉戌亥])时", text):
        out.append((SHICHEN[match.group(1)], 0))
    return out


def _time_candidate(text: str) -> tuple[int, int] | None:
    values = _time_candidates(text)
    return values[0] if values else None


def _gender(text: str) -> str | None:
    stripped = text.strip()
    if stripped in ("男", "男生", "男孩", "男性", "男的", "我是男的"):
        return "male"
    if stripped in ("女", "女生", "女孩", "女性", "女的", "我是女的"):
        return "female"
    match = re.search(r"(?:我是|本人|性别[:：]?\s*)(男|女)", text)
    if match:
        return "male" if match.group(1) == "男" else "female"
    # 「1998年… 男，北京」这类混在句子里的写法：要求前后是分隔符，避免误吃「子女」。
    match = re.search(r"(?:^|[，,。；;、\s])(男|女)(?:生|孩|性|的)?(?:$|[，,。；;、\s])", text)
    if match:
        return "male" if match.group(1) == "男" else "female"
    return None


def _genders(text: str) -> list[str]:
    """按出现顺序取出性别，用于合盘时一句话给出两个人的情况。"""
    found = re.findall(r"(?:^|[，,。；;、\s])(男|女)(?:生|孩|性|的)?(?=$|[，,。；;、\s])", text)
    return ["male" if item == "男" else "female" for item in found]


def _city(text: str) -> str | None:
    if UNKNOWN_RE.search(text):
        return None
    for name in sorted(CITIES, key=len, reverse=True):
        if name in text:
            return name
    stripped = text.strip()
    if stripped.endswith("市") and stripped[:-1] in CITIES:
        return stripped[:-1]
    # 「洛阳市」「我出生在洛阳市」：不在内置表里的城市也先收下，坐标交给
    # `_place()` 去查（先查表，查不到再让模型给经纬度）。
    match = CITY_SUFFIX_RE.search(text)
    if match:
        return match.group(1)
    return None


def _city_answer(text: str) -> str | None:
    """用户在回答「出生在哪个城市」时的自由文本。

    只把整句像一个地名的话收下；带问号、带数字、太长的一律不当城市，
    免得把「大概8点」「为什么会这样」吃成地名。
    """
    if UNKNOWN_RE.search(text) or re.search(r"[0-9０-９?？]", text):
        return None
    cleaned = re.sub(r"[\s，,。.；;、！!]", "", text)
    cleaned = CITY_PREFIX_RE.sub("", cleaned)
    cleaned = CITY_SUFFIX_WORD_RE.sub("", cleaned)
    if cleaned.endswith("市"):
        cleaned = cleaned[:-1]
    if CITY_WORD_RE.match(cleaned) and 2 <= len(cleaned) <= 12:
        return cleaned
    return None


def _name_candidate(text: str) -> str | None:
    match = re.search(
        r"(?:我叫|名字(?:叫|是)|姓名(?:是|[:：])?|叫)\s*([一-龥]{2,4})",
        text,
    )
    if match:
        return match.group(1)
    compact = re.sub(r"[\s，。,.、！？!?：:；;]", "", text)
    if 2 <= len(compact) <= 4 and all("一" <= ch <= "龥" for ch in compact):
        return compact
    return None


def _split_name(full: str) -> tuple[str, str] | None:
    if len(full) == 2:
        return full[0], full[1]
    if len(full) == 3:
        if full[:2] in COMPOUND_SURNAMES:
            return full[:2], full[2]
        return full[0], full[1:]
    if len(full) == 4 and full[:2] in COMPOUND_SURNAMES:
        return full[:2], full[2:]
    return None


def _question_in(text: str) -> str | None:
    match = QUESTION_RE.search(text)
    if not match:
        return None
    question = match.group(1).strip(" ，。,.!?！？")
    return question[:200] or None


def _infer_intent(text: str) -> str | None:
    """从一句话猜意图；猜不到就返回 None，由调用方决定下一步。"""
    if not text:
        return None
    if re.search(r"面相|看脸|脸型|五官|看相", text):
        return "face"
    if re.search(r"手相|掌纹|看手", text):
        return "palm"
    if re.search(r"姻缘|合盘|合不合|匹配|恋爱|情侣|对象|男朋友|女朋友|结婚", text):
        return "relation"
    if re.search(r"朋友|友谊|闺蜜|兄弟|搭子", text):
        return "relation"
    if DAILY_HINT_RE.search(text):
        return "daily"
    if re.search(r"财运|赚钱|收入|破财|理财|钱", text):
        return "wealth"
    if re.search(r"八字|星盘|姓名|排盘|命盘|测算|算算", text):
        return "chart"
    return None


def _complete_chart(system: str | None, slots: dict) -> bool:
    """这个体系下用户的槽位是不是已经齐了。"""
    if system not in SYSTEMS:
        return False
    return _next_field(system, _person_slot(slots, "a")) is None


def _relative_now(question: str):
    """「明天呢 / 昨天呢」要算那一天的历法，而不是又答一遍今天。"""
    question = str(question or "")
    if "明天" in question:
        offset = 1
    elif "后天" in question:
        offset = 2
    elif "昨天" in question:
        offset = -1
    else:
        return None
    return daily._now() + timedelta(days=offset)


def _recall_fallback(memories, chart_records) -> str:
    """没有模型 key 时的记忆直答：把档案里的原文摆出来，不编。"""
    blocks = []
    try:
        import chart_memory

        profile = chart_memory.profile_block(chart_records)
        if profile:
            # 去掉给模型看的表头，只留条目。
            body = profile.split("\n", 1)[-1].strip()
            if body:
                blocks.append(body)
    except Exception:  # noqa: BLE001 - 档案拼不出来就退到长期记忆
        pass
    try:
        from conversation import memory_block

        note = memory_block(memories)
        if note:
            blocks.append(note.split("\n", 1)[-1].strip())
    except Exception:  # noqa: BLE001
        pass
    if not blocks:
        return (
            "这个浏览器里还没有存到你的出生信息。之前那次可能是在别的浏览器说的，"
            "也可能没走到会记档案的那条链路。你把生日、出生时间、出生城市再说一次，"
            "这次我会记下来，后面就不用重复了。"
        )
    return "记得。你之前在本站留下的资料是：\n" + "\n".join(blocks)


def _memory_answer(text: str, *, intent, system, relation, slots, memories,
                   history, chart_records, api_key) -> dict[str, Any]:
    """「你忘了我吗」这类记忆问题：走日常对话，让模型按档案直答。

    以前这里被 choose_system 拦住，用户问什么都会再问一次「用哪种方式」。
    没有 key 或模型失败时，退回把档案原文摆出来，也绝不再重复同一个问题。
    """
    answer = ""
    key = api_key or os.environ.get("DEEPSEEK_API_KEY")
    if key:
        try:
            import chat_reply

            out = chat_reply.answer(
                text, history=history, memories=memories,
                chart_records=chart_records, api_key=key,
            )
            answer = str(out.get("answer") or "").strip()
        except Exception:  # noqa: BLE001 - 记忆问题不能变成错误页
            logger.warning("记忆问题调用模型失败，退回档案直答", exc_info=True)
    if len(answer) < 10:
        answer = _recall_fallback(memories, chart_records)
    return {
        "status": "chat",
        "intent": intent,
        "system": system,
        "relation": relation,
        "slots": slots,
        "message": answer,
        "followups": ["用八字看看整体", "看看今天的运势"],
    }


def _chat_answer(text: str, *, intent, system, slots, memories,
                 history, chart_records, api_key) -> dict[str, Any]:
    """运势答完后用户换了个日常问题：接日常对话，别再拿今天的黄历顶上。

    以前前端会把上一轮的 intent=daily 一直带回来，服务端就每轮都答今日运势，
    用户问什么都是同一段通书——这正是「对牛弹琴」的来历。
    """
    answer = ""
    key = api_key or os.environ.get("DEEPSEEK_API_KEY")
    if key:
        try:
            import chat_reply

            out = chat_reply.answer(
                text, history=history, memories=memories,
                chart_records=chart_records, api_key=key,
            )
            answer = str(out.get("answer") or "").strip()
        except Exception:  # noqa: BLE001 - 日常问题失败也别变成错误页
            logger.warning("日常追问调用模型失败", exc_info=True)
    if not answer:
        answer = "这句我没接上模型，暂时答不了。换个说法再问我一次，或者直接问今天的运势、你的八字。"
    return {
        "status": "chat",
        "intent": intent,
        "system": system,
        "slots": slots,
        "message": answer,
        "followups": ["看看今天的运势", "用八字看看整体"],
    }


# ---------- 槽位 ----------

def _person_slot(slots: dict, person: str) -> dict:
    value = slots.get(person)
    if not isinstance(value, dict):
        value = {}
    return value


def _next_field(system: str, slot: dict) -> str | None:
    if system == "name":
        if not slot.get("surname") or not slot.get("given"):
            return "name"
        return None
    if not (slot.get("year") and slot.get("month") and slot.get("day")):
        return "date"
    if slot.get("hour_known") is None:
        return "time"
    if system == "bazi" and not slot.get("gender"):
        return "gender"
    # 八字用真太阳时、星盘排上升和宫位，都要出生城市。只问城市名，
    # 经纬度由服务端解析，不让用户自己查坐标。
    if system in ("bazi", "astro"):
        if not slot.get("city") and slot.get("city_known") is None:
            return "city"
    return None


def _ask(field: str, person: str, system: str, slot: dict) -> tuple[str, list[str]]:
    who = PERSON_LABELS.get(person, "你")
    if field == "name":
        return (
            "先告诉我{}的名字，写全名就好，比如「李明」或「欧阳娜娜」。".format(who),
            [],
        )
    if field == "date":
        if not slot.get("year") and slot.get("month") and slot.get("day"):
            return (
                "年份再补一下，比如 1995。公历的话直接写「1995年8月20日」也行。",
                [],
            )
        return (
            "先告诉我{}的出生年月日，用公历就行，比如「1995年8月20日」。".format(who),
            [],
        )
    if field == "time":
        return (
            "大概几点出生？知道就写「下午2点」；记不清就点「不记得」，"
            "我会按中午 12 点先看，并提醒你时柱可能不准。",
            ["不记得", "上午9点", "下午3点", "晚上8点"],
        )
    if field == "gender":
        return ("{}的性别是？八字排大运要用到。".format(who), ["男", "女"])
    if field == "city":
        if system == "bazi":
            return (
                "{}出生在哪个城市？八字要按当地真太阳时校正，写城市名就好，"
                "比如「洛阳」，经纬度我来查。".format(who),
                ["不确定", "北京", "上海", "广州", "深圳"],
            )
        return (
            "{}出生在哪个城市？星盘排上升和宫位要用，写城市名就好，"
            "比如「洛阳」，经纬度我来查。".format(who),
            ["不确定", "北京", "上海", "广州", "深圳"],
        )
    return ("再补充一点信息？", [])


def _apply_message(system: str, slot: dict, text: str, field: str | None = None) -> dict:
    """从一句话里尽量多解析槽位；解析不到就原样保留。"""
    patch: dict[str, Any] = {}
    if system == "name":
        name = _name_candidate(text)
        if name:
            split = _split_name(name)
            if split:
                patch["surname"], patch["given"] = split
                patch["full"] = name
        return patch

    dates = _date_candidates(text)
    if dates:
        date = dates[0]
        for key in ("year", "month", "day"):
            if date.get(key):
                patch[key] = date[key]
    time_value = _time_candidate(text)
    if time_value:
        patch["hour"], patch["minute"] = time_value
        patch["hour_known"] = True
    elif slot.get("hour_known") is None and UNKNOWN_RE.search(text):
        # 只有时辰还没回答时才把「不确定」当成时辰；否则回答城市那句
        # 「不确定」会把已经给出的出生时间冲掉。
        patch["hour"], patch["minute"] = 12, 0
        patch["hour_known"] = False
    gender = _gender(text)
    if gender:
        patch["gender"] = gender
    city = _city(text)
    if not city and field == "city":
        city = _city_answer(text)
    if city:
        patch["city"] = city
    return patch


def _merge(slot: dict, patch: dict) -> dict:
    merged = dict(slot)
    for key, value in patch.items():
        if value is not None and value != "":
            merged[key] = value
    return merged


_PLACE_CACHE: dict[str, tuple[float, float] | None] = {}
GEOCODE_PROMPT = (
    "你是地理坐标查询工具。给出中国城市「{city}」市中心的纬度 lat 与经度 lon。"
    "只输出 JSON：{{\"lat\": 数字, \"lon\": 数字}}。无法确定就输出 "
    "{{\"lat\": null, \"lon\": null}}。"
)


def _geocode(city: str, api_key: str | None) -> tuple[float, float] | None:
    """内置表没有的小城市，让模型补经纬度。失败就返回 None，不编坐标。"""
    if city in _PLACE_CACHE:
        return _PLACE_CACHE[city]
    key = api_key or os.environ.get("DEEPSEEK_API_KEY")
    result: tuple[float, float] | None = None
    if key:
        try:
            import rag

            raw = rag._chat(
                [{"role": "user", "content": GEOCODE_PROMPT.format(city=city)}],
                temperature=0.0,
                api_key=key,
            )
            data = rag._parse_json(raw)
            lat, lon = float(data["lat"]), float(data["lon"])
            if -90 <= lat <= 90 and -180 <= lon <= 180:
                result = (round(lat, 2), round(lon, 2))
        except Exception:  # noqa: BLE001 - 查不到就按无坐标处理
            result = None
    _PLACE_CACHE[city] = result
    return result


def _place(city: str | None, api_key: str | None) -> tuple[float, float] | None:
    if not city:
        return None
    return lookup(city) or _geocode(city, api_key)


def _place_warnings(system: str, slot: dict, api_key: str | None) -> list[str]:
    if system not in ("bazi", "astro"):
        return []
    city = str(slot.get("city") or "").strip()
    if slot.get("city_known") is False:
        if system == "astro":
            return ["出生城市不确定，上升和宫位按北京计算。"]
        return ["出生城市不确定，按北京时间排盘，真太阳时没有校正。"]
    if not city:
        return []
    if _place(city, api_key) is None:
        if system == "astro":
            return ["没查到「{}」的经纬度，星盘先按北京计算，上升和宫位可能不准。".format(city)]
        return ["没查到「{}」的经纬度，八字按北京时间排盘，真太阳时没有校正。".format(city)]
    return []


def _person_warnings(system: str, slot: dict, api_key: str | None = None) -> list[str]:
    notes = []
    if slot.get("hour_known") is False:
        notes.append("时辰记不清，按中午 12 点排盘；时柱及相关部分可能不准。")
    notes.extend(_place_warnings(system, slot, api_key))
    return notes


# ---------- 排盘 ----------

def _build_chart(system: str, slot: dict, api_key: str | None = None) -> dict:
    if system == "name":
        return name_fortune.build(slot["surname"], slot["given"])
    year, month, day = int(slot["year"]), int(slot["month"]), int(slot["day"])
    hour = int(slot.get("hour", 12))
    minute = int(slot.get("minute", 0))
    city = str(slot.get("city") or "").strip() or None
    place = _place(city, api_key)
    if system == "bazi":
        # 八字只要经度校正真太阳时；查不到就按东八区钟表时间排。
        return paipan_bazi(
            year, month, day, hour, minute,
            slot.get("gender") or "male",
            lon=place[1] if place else None,
        )
    lat, lon = place if place else (39.90, 116.40)
    return natal_chart(
        year, month, day, hour, minute,
        lat=lat, lon=lon, city=city or "北京",
    )


def _digest(chart: dict) -> str:
    if chart.get("kind") == "compat":
        return "{}合盘 · {}分 · {}".format(
            SYSTEM_META.get(chart.get("system"), {}).get("label", ""),
            chart.get("score"),
            chart.get("level"),
        )
    import chart_memory

    return chart_memory.summarize(chart)


def _render(reading: dict) -> str:
    parts = []
    summary = str(reading.get("summary") or "").strip()
    if summary:
        parts.append(summary)
    for section in reading.get("sections") or []:
        if not isinstance(section, dict):
            continue
        title = str(section.get("title") or "").strip()
        body = str(section.get("content") or "").strip()
        if title:
            parts.append("## " + title)
        if body:
            parts.append(body)
    basis = str(reading.get("basis") or "").strip()
    if basis:
        parts.append("【依据】\n" + basis)
    disclaimer = str(reading.get("disclaimer") or "").strip()
    if disclaimer:
        parts.append(disclaimer)
    return "\n\n".join(parts).strip()


def _followups(intent: str, system: str, relation: str | None) -> list[str]:
    label = SYSTEM_META.get(system, {}).get("label", "")
    if intent == "daily":
        return ["明天呢？", "这周工作上要注意什么？", "换星盘再看一次今天"]
    if intent == "wealth":
        return ["我更适合靠什么赚钱？", "最近哪类支出要收着点？", "换八字再看看"]
    if intent == "relation":
        who = RELATION_LABELS.get(relation or "", "关系")
        return ["相处时最该注意什么？", "我们吵架一般因为什么？", "换成星盘再合一次"]
    if intent in ("face", "palm"):
        return ["那我适合什么风格？", "还有哪里值得注意？", "换一张清楚点的照片"]
    return ["我适合做什么方向？", "最近要注意什么？", "换{}再看看".format(label or "一种体系")]


def _vision_chart(payload: dict, subject: str) -> dict | None:
    """校验前端带回的识别结果：只接受词表内的特征，防止客户端随手编一张卡。"""
    features = payload.get("features") if isinstance(payload, dict) else None
    if not isinstance(features, dict):
        return None
    allowed = vision.FACE_OPTIONS if subject == "face" else vision.PALM_OPTIONS
    clean = {}
    for key, value in features.items():
        key, value = str(key).strip(), str(value).strip()
        if key in allowed and value in allowed[key]:
            clean[key] = value
    if not clean:
        return None
    notes = payload.get("notes") if isinstance(payload, dict) else None
    note = "；".join(str(x) for x in notes if str(x).strip()) if isinstance(notes, list) else ""
    return {
        "kind": "physiognomy",
        "subject": "面相" if subject == "face" else "手相",
        "features": clean,
        "note": note[:MAX_IMAGE_NOTE],
    }


def _chart_for_daily(system: str | None, slots: dict, chart_records,
                     api_key: str | None):
    """今日运势能拿到哪张盘：本次对话的槽位优先，其次用落库参数重算。"""
    slot = _person_slot(slots, "a")
    if system in ("bazi", "astro") and _complete_chart(system, slots):
        try:
            return _build_chart(system, slot, api_key), system
        except ValueError:
            logger.warning("今日运势排盘失败，按无盘面继续 system=%s", system)
    if chart_records:
        try:
            import chart_memory

            chart = chart_memory.rebuild_bazi(chart_records)
            if chart:
                return chart, "bazi"
        except Exception:  # noqa: BLE001 - 重算失败就当没有盘
            logger.warning("今日运势重算旧盘失败", exc_info=True)
    return None, None


def _daily_step(*, system: str | None, slots: dict, text: str, question: str | None,
                api_key: str | None, memories, history, chart_records) -> dict[str, Any]:
    """每日运势：历法事实程序算，模型只负责说成人话。"""
    chart, chart_system = _chart_for_daily(system, slots, chart_records, api_key)
    ask = (
        str(question or "").strip()
        or text
        or "今天整体状态怎么样？工作或学习上要注意什么？"
    )
    warnings: list[str] = []
    if chart is not None and chart_system and system == chart_system:
        warnings = _person_warnings(system, _person_slot(slots, "a"), api_key)
    try:
        out = daily.answer(
            ask, chart=chart, history=history, memories=memories,
            api_key=api_key, now=_relative_now(ask),
        )
    except Exception as exc:  # noqa: BLE001 - 统一转成可读错误
        return _error("daily", chart or {"kind": "daily"}, exc)
    return _ready_daily(out, ask, slots, chart_system, warnings, chart)


def _ready_daily(out: dict, question: str, slots: dict, system: str | None,
                 warnings: list[str], chart: dict | None) -> dict[str, Any]:
    facts = out.get("daily") if isinstance(out.get("daily"), dict) else {}
    answer = str(out.get("answer") or "").strip()
    digest = "今日运势"
    if facts.get("date"):
        digest += " · " + str(facts["date"])
    if facts.get("ganzhi"):
        digest += " · " + str(facts["ganzhi"])
    return {
        "status": "ready",
        "intent": "daily",
        "system": system,
        "relation": None,
        "slots": slots,
        "message": "今天的历法事实已经算好，下面是给你的提示。",
        "question": question,
        "answer": answer,
        "reading": {
            "summary": answer,
            "sections": [],
            "basis": "",
            "disclaimer": out.get("disclaimer") or DISCLAIMER,
        },
        "citations_chunk_ids": [],
        "citation_map": [],
        "invalid_citations": [],
        "retrieved_chunk_ids": [],
        "chart_digest": digest,
        "warnings": warnings,
        "followups": _followups("daily", system or "", None),
        "chart_kind": (chart or {}).get("kind"),
        "chart_params": _chart_params(chart),
    }


def _chart_params(chart: dict | None) -> dict:
    if not chart:
        return {}
    try:
        import chart_memory

        return chart_memory.params(chart) or {}
    except Exception:  # noqa: BLE001
        return {}


# ---------- 主流程 ----------

def step(message: str = "", intent: str | None = None, system: str | None = None,
         relation: str | None = None, slots: dict | None = None,
         person: str | None = None, vision_payload: dict | None = None,
         question: str | None = None, api_key: str | None = None,
         memories=None, history=None, chart_records=None) -> dict[str, Any]:
    text = str(message or "").strip()
    slots = dict(slots or {})
    person = person if person in ("a", "b") else "a"
    system = system if system in SYSTEMS else None
    relation = relation if relation in RELATIONS else None

    inferred_intent = _infer_intent(text)
    if intent == "chat":
        # 上一轮是日常对话时前端会把 intent="chat" 带回来：新句子命中
        # 明确意图就切过去，否则继续聊，别再退回 need_intent。
        intent = inferred_intent or ("chat" if text else None)
    elif intent in INTENTS:
        pass
    else:
        intent = inferred_intent
    # 前端会把上一轮的 intent 一起带回来。daily 答完之后用户问「我最近工作
    # 怎么样」，不能再拿今天的运势顶上；只有这句话还在问日期/运势时才留在
    # daily，否则按新句子重新识别：
    # - 命中别的意图（财运/关系/面相…）就换过去；
    # - 槽位已齐的盘面追问，继续用这张盘解读；
    # - 其余一律走日常对话，别再让黄历回答「你是谁」。
    if intent == "daily" and text and not DAILY_HINT_RE.search(text):
        intent = inferred_intent or (
            "chart" if _complete_chart(system, slots)
            else "daily" if (slots or system)
            else "chat"
        )

    # 记忆问题优先：「你忘了我吗」不是要再选一次口径。
    if text and MEMORY_RE.search(text):
        return _memory_answer(
            text, intent=intent, system=system, relation=relation, slots=slots,
            memories=memories, history=history, chart_records=chart_records,
            api_key=api_key,
        )

    if not intent:
        # 空消息或纯寒暄才给入口按钮；用户认真打了一句没命中测算关键词的话
        # （比如「伤官见官是什么意思」「我是程序员想换工作」），直接进日常
        # 对话作答，别用同一句「想先问哪一类？」把人挡回来。
        has_content = bool(re.search(r"[A-Za-z0-9一-龥]", text))
        if not text or not has_content or GREETING_RE.match(text):
            return {
                "status": "need_intent",
                "message": "想先看哪一类？点一个开始就行，之后我会一句一句问，不用填表。",
                "options": [
                    {"value": key, "label": meta["label"], "desc": meta["desc"]}
                    for key, meta in INTENT_META.items()
                ],
            }
        intent = "chat"

    if intent == "chat":
        return _chat_answer(
            text, intent=intent, system=system, slots=slots,
            memories=memories, history=history,
            chart_records=chart_records, api_key=api_key,
        )

    if intent in ("face", "palm"):
        subject = "face" if intent == "face" else "palm"
        chart = _vision_chart(vision_payload or {}, subject)
        if chart is None:
            return {
                "status": "need_image",
                "intent": intent,
                "message": (
                    "点下面的相机按钮，传一张清楚的正脸照；我会在本机识别脸型、眉形这些特征，"
                    "再结合古籍讲。照片不保存。"
                    if subject == "face" else
                    "点下面的相机按钮，传一张摊平的手掌照；我会识别掌形和掌纹深浅，"
                    "再结合古籍讲。照片不保存。"
                ),
                "upload": subject,
                "quick_replies": ["怎么拍更准？"],
            }
        question_text = question or (
            "看看我的面相，说说五官给人的感觉、性格倾向和要注意的地方。"
            if subject == "face" else
            "看看我的手相，说说掌形给人的感觉、做事方式和要注意的地方。"
        )
        try:
            reading = interpret.read(
                chart, question=question_text, api_key=api_key,
                memories=memories, history=history, chart_records=chart_records,
            )
        except Exception as exc:  # noqa: BLE001 - 统一转成可读错误
            return _error(intent, chart, exc)
        return _ready(intent, chart, reading, None, question_text, [], slots=slots)

    # 今日运势不需要先选八字/星盘/姓名：历法事实谁都能算，有盘面就顺带接上
    # 用户日主。这一步必须在 choose_system 之前，否则点「每日运势」会先被问
    # 口径——用户要的是今天的提示，不是一张盘。
    if intent == "daily":
        return _daily_step(
            system=system, slots=slots, text=text, question=question,
            api_key=api_key, memories=memories, history=history,
            chart_records=chart_records,
        )

    if intent == "relation":
        if relation not in RELATIONS:
            relation = None
            if re.search(r"朋友|友谊|闺蜜|兄弟|搭子|友情", text):
                relation = "friendship"
            elif re.search(r"姻缘|恋爱|情侣|夫妻|对象|男朋友|女朋友|结婚", text):
                relation = "love"
        if relation is None:
            return {
                "status": "choose_relation",
                "intent": intent,
                "message": "想看哪种关系？两种的侧重点不太一样。",
                "options": [
                    {"value": "love", "label": "姻缘 / 恋爱", "desc": "吸引力、沟通与长期节奏"},
                    {"value": "friendship", "label": "友谊 / 朋友", "desc": "相处舒服度、互补与边界"},
                ],
            }

    if not system:
        detected = None
        if re.search(r"八字|四柱|命盘", text):
            detected = "bazi"
        elif re.search(r"星盘|星座|上升|太阳|月亮", text):
            detected = "astro"
        elif re.search(r"姓名|名字|五格", text):
            detected = "name"
        system = detected
    if not system:
        action = {
            "daily": "看今天的运势",
            "relation": "做关系分析",
            "wealth": "看财运",
            "chart": "起一个盘",
        }.get(intent, "测算")
        return {
            "status": "choose_system",
            "intent": intent,
            "relation": relation,
            "message": "{}想用哪种方式？选你熟悉或愿意相信的那种就好，三种都可以。".format(action),
            "options": [
                {"value": key, "label": meta["label"], "desc": meta["desc"]}
                for key, meta in SYSTEM_META.items()
            ],
        }

    # 关系合盘要两个人的槽位；单人测算只用 a。
    people = ("a", "b") if intent == "relation" else ("a",)
    if person not in people:
        person = "a"

    # 一句话里带了两个人的生日时，先一次性分配，避免用户再重复一遍。
    dates = _date_candidates(text)
    both_ready = (
        _complete_chart(system, slots)
        and _next_field(system, _person_slot(slots, "b")) is None
    )
    if (
        intent == "relation"
        and system != "name"
        and len(dates) >= 2
        and not both_ready
    ):
        genders = _genders(text)
        times = _time_candidates(text)
        for index, (side, date) in enumerate(zip(("a", "b"), dates)):
            slot = _person_slot(slots, side)
            patch = {
                key: date.get(key) for key in ("year", "month", "day") if date.get(key)
            }
            if len(genders) >= 2:
                patch["gender"] = genders[index]
            if len(times) >= 2:
                patch["hour"], patch["minute"] = times[index]
                patch["hour_known"] = True
            slots[side] = _merge(slot, patch)

    slot = _person_slot(slots, person)
    asked = _next_field(system, slot)
    # 槽位已经齐了以后，这段话是「追问」，不是补充资料。再跑一遍解析会把
    # 问题里的日期当成新的生日（「2027年3月1日会怎样」），所以不再动槽位。
    slots_complete_before = asked is None
    patch = {} if slots_complete_before else _apply_message(
        system, slot, text, field=asked,
    )
    slots[person] = _merge(slot, patch)

    # 处理「不确定出生城市」：只有当前正问城市时才算回答。八字不编坐标，
    # 按北京时间排并说明；星盘没有坐标排不了宫位，按北京兜底并说明。
    current = slots[person]
    if (
        system in ("bazi", "astro")
        and asked == "city"
        and not current.get("city")
        and UNKNOWN_RE.search(text)
    ):
        current["city_known"] = False
        if system == "astro":
            current["city"] = "北京"
        slots[person] = current

    warnings = _person_warnings(system, slots[person], api_key)
    field = _next_field(system, slots[person])
    if field:
        ask, quick = _ask(field, person, system, slots[person])
        return {
            "status": "need_input",
            "intent": intent,
            "system": system,
            "relation": relation,
            "person": person,
            "slots": slots,
            "field": field,
            "message": ask,
            "quick_replies": quick,
            "warnings": warnings,
        }

    # 关系合盘：a 齐了接着问 b。
    if intent == "relation" and person == "a":
        b_slot = _person_slot(slots, "b")
        b_field = _next_field(system, b_slot)
        if b_field:
            ask, quick = _ask(b_field, "b", system, b_slot)
            return {
                "status": "need_input",
                "intent": intent,
                "system": system,
                "relation": relation,
                "person": "b",
                "slots": slots,
                "field": b_field,
                "message": ask,
                "quick_replies": quick,
                "warnings": warnings,
            }

    # 槽位齐了。槽位本来就齐、这句话又不是补充资料时，整句就是用户的问题；
    # 以前这里只认「帮我看看…」这类固定句式，其他追问全被丢掉，模型于是
    # 每轮都答同一个默认问题。
    if text and slots_complete_before:
        question_text = str(question or "").strip() or text
    else:
        question_text = str(question or "").strip() or (_question_in(text) or "")
    try:
        if intent == "relation":
            chart_a = _build_chart(system, slots["a"], api_key)
            chart_b = _build_chart(system, slots["b"], api_key)
            subject = "姻缘" if relation == "love" else "友谊"
            chart = compatibility(system, chart_a, chart_b, subject)
            chart["people"] = {
                "a": {"name": PERSON_LABELS["a"], "chart": chart_a},
                "b": {"name": PERSON_LABELS["b"], "chart": chart_b},
            }
            chart["query"] = question_text
        else:
            chart = _build_chart(system, slots["a"], api_key)
    except ValueError as exc:
        return {
            "status": "need_input",
            "intent": intent,
            "system": system,
            "relation": relation,
            "person": person,
            "slots": slots,
            "field": "date" if system != "name" else "name",
            "message": "这组信息算不出来：{}。再确认一下？".format(exc),
            "quick_replies": [],
            "warnings": warnings,
        }

    warnings = []
    for side in people:
        warnings.extend(
            "{}：{}".format(PERSON_LABELS[side], note)
            for note in _person_warnings(system, slots[side], api_key)
        )

    if intent == "daily":
        facts = daily.build(chart=chart)
        user_note = facts.get("text") or ""
        ask = question_text or "结合今天的干支，说说我今天整体状态怎么样，工作或学习上要注意什么。"
    elif intent == "wealth":
        user_note = ""
        ask = question_text or "我的财运怎么样？钱容易从哪来、又容易从哪漏？我适合靠什么方式增加收入？"
    elif intent == "relation":
        user_note = ""
        who = RELATION_LABELS.get(relation or "", "关系")
        ask = question_text or (
            "我们作为{}合不合？最有默契的地方是什么，最容易卡住的地方又是什么？".format(who)
        )
    else:
        user_note = ""
        ask = question_text

    try:
        reading = interpret.read(
            chart, question=ask or None, user_note=user_note or None,
            api_key=api_key, memories=memories, history=history,
            chart_records=chart_records,
        )
    except Exception as exc:  # noqa: BLE001 - 统一转成可读错误
        return _error(intent, chart, exc)

    return _ready(intent, chart, reading, relation, ask, warnings, slots=slots)


def _error(intent: str, chart: dict, exc: Exception) -> dict[str, Any]:
    import requests

    # 只记异常类型，不记异常文本：模型调用失败时文本里可能带 prompt 片段。
    # 没有这行，相术解读曾经因为盘类型没注册而只回一句「解读生成失败」，
    # 日志里什么都查不到。
    logger.warning(
        "解读生成失败 intent=%s kind=%s exc=%s",
        intent, chart.get("kind"), exc.__class__.__name__,
    )
    if isinstance(exc, requests.HTTPError):
        status = exc.response.status_code if exc.response is not None else 502
        message = "上游模型调用失败（%s），稍后再试一次。" % status
    elif isinstance(exc, RuntimeError):
        message = str(exc)
    else:
        message = "解读生成失败了，盘已经算好，可以稍后重试。"
    return {
        "status": "error",
        "intent": intent,
        "message": message,
        "chart_digest": _digest(chart),
    }


def _ready(intent: str, chart: dict, reading: dict, relation: str | None,
           question: str, warnings: list[str],
           slots: dict | None = None) -> dict[str, Any]:
    return {
        "status": "ready",
        "intent": intent,
        "system": chart.get("system") if chart.get("kind") == "compat" else chart.get("kind"),
        "relation": relation,
        # 必须把槽位回给前端：以前 ready 不带 slots，前端继续用旧值，
        # 下一轮怎么看都像「记得」，其实服务端每次都在读同一份旧槽位。
        "slots": slots or {},
        "message": "算好了。先用大白话说结论，原文出处放在回答后面，可以点开核对。",
        "question": question,
        "answer": _render(reading),
        "reading": {
            "summary": reading.get("summary") or "",
            "sections": reading.get("sections") or [],
            "basis": reading.get("basis") or "",
            "disclaimer": reading.get("disclaimer") or DISCLAIMER,
        },
        "citations_chunk_ids": list(reading.get("citations_chunk_ids") or []),
        "citation_map": list(reading.get("citation_map") or []),
        "invalid_citations": list(reading.get("invalid_citations") or []),
        "retrieved_chunk_ids": list(reading.get("retrieved_chunk_ids") or []),
        "chart_digest": _digest(chart),
        "warnings": warnings,
        "followups": _followups(intent, chart.get("system") or chart.get("kind"), relation),
        # 接口层用这两项把「这次看过的盘」落库，供下一次「你忘了我吗」和
        # 「上次那张盘」使用；前端不展示。
        "chart_kind": chart.get("kind"),
        "chart_params": _chart_params(chart),
    }
