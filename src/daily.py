# -*- coding: utf-8 -*-
"""今日运势：历法事实由程序算，模型只负责把事实说成人话。

为什么不让 RAG 答「今天运势如何」
--------------------------------
古籍里没有「2026 年 11 月 23 日」这一条。把当日问题丢进检索，模型只能
回「语料中没有足够的依据」——这正是长期用户最容易被劝退的一句。

这一层把能确定的事实先算出来：

- 今日公历 / 农历 / 四柱干支（``lunar_python``，和排盘同一套历法）；
- 今日天干对用户日主的十神关系；
- 今日地支与用户四柱的冲、合、害、刑；
- 通书（黄历）的宜、忌、冲煞。

然后只做一次小模型润色。没有 key 或模型失败时，模板直接可读地答完，
``can_answer`` 仍为 True。所有内容不预测具体事件、不打分、不替用户
做决定；黄历明确标成「通书」，不冒充古籍引用。
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone

import compliance
import router

# ---------- 干支与五行 ----------

GAN_WUXING = {
    "甲": "木", "乙": "木", "丙": "火", "丁": "火", "戊": "土",
    "己": "土", "庚": "金", "辛": "金", "壬": "水", "癸": "水",
}
GAN_YANG = set("甲丙戊庚壬")
SHENG = {"木": "火", "火": "土", "土": "金", "金": "水", "水": "木"}
KE = {"木": "土", "土": "水", "水": "火", "火": "金", "金": "木"}

ZHI_CHONG = {
    "子": "午", "午": "子", "丑": "未", "未": "丑", "寅": "申", "申": "寅",
    "卯": "酉", "酉": "卯", "辰": "戌", "戌": "辰", "巳": "亥", "亥": "巳",
}
ZHI_HE = {
    "子": "丑", "丑": "子", "寅": "亥", "亥": "寅", "卯": "戌", "戌": "卯",
    "辰": "酉", "酉": "辰", "巳": "申", "申": "巳", "午": "未", "未": "午",
}
ZHI_HAI = {
    "子": "未", "未": "子", "丑": "午", "午": "丑", "寅": "巳", "巳": "寅",
    "卯": "辰", "辰": "卯", "申": "亥", "亥": "申", "酉": "戌", "戌": "酉",
}
ZHI_XING = {
    "子": "卯", "卯": "子", "寅": "巳", "巳": "申", "申": "寅",
    "丑": "戌", "戌": "未", "未": "丑",
}
SELF_XING = set("辰午酉亥")

PILLARS = ("年柱", "月柱", "日柱", "时柱")

WEEKDAYS = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")

DAILY_PROMPT = """你是一个日常陪伴型命理助手。下面这些事实已经由程序算好，
你只负责把它们说成一段自然、具体、克制的今日提示。

事实：
{facts}

用户上下文（只用于理解追问、称呼和偏好，不是命理依据）：
{context}

要求：
1. 命理判断只能使用「事实」里出现的信息；【用户上下文】只用来理解他在问
   什么、怎么称呼他，不能拿来当八字依据。不要新增神煞、吉凶评分，不预测
   具体事件（升职、中奖、分手、生病等），不替用户做决定。
2. 命理术语第一次出现时，用半句白话解释它在这个语境里大概指什么。
3. 语气像一个熟悉用户的老朋友：具体、平和、不说教、不灌鸡汤。
4. 黄历内容只称「通书」，不要说「古籍」「原文」「引用」。
5. 篇幅 120–180 字；结尾给一条今天就能做的小建议。
6. 只输出 JSON：{{"text": "正文"}}，不要其它字段。
7. 如果用户问的是「明天 / 后天 / 昨天」，就以「事实」里的那一天为准，
   不要又答成今天。
8. 如果用户的问题不是「今天整体怎么样」，先正面回答那个问题，再用一两句
   结合当天事实补充；不要答非所问。

用户的问题：{question}
"""


def _now(now=None):
    if now is not None:
        return now
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("Asia/Shanghai"))
    except Exception:  # noqa: BLE001 - 老环境没有 tzdata 时退回固定东八区
        return datetime.now(timezone(timedelta(hours=8)))


def ten_god(day_gan: str, target_gan: str) -> str:
    """日主天干对目标天干的十神关系。输入不是天干时返回空串。"""
    if day_gan not in GAN_WUXING or target_gan not in GAN_WUXING:
        return ""
    same_polarity = (day_gan in GAN_YANG) == (target_gan in GAN_YANG)
    dw, tw = GAN_WUXING[day_gan], GAN_WUXING[target_gan]
    if dw == tw:
        return "比肩" if same_polarity else "劫财"
    if SHENG[dw] == tw:
        return "食神" if same_polarity else "伤官"
    if SHENG[tw] == dw:
        return "偏印" if same_polarity else "正印"
    if KE[dw] == tw:
        return "偏财" if same_polarity else "正财"
    if KE[tw] == dw:
        return "七杀" if same_polarity else "正官"
    return ""


def _day_master(chart):
    if not isinstance(chart, dict) or chart.get("kind") != "bazi":
        return ""
    raw = str(chart.get("day_master") or "").strip()
    if raw and raw[0] in GAN_WUXING:
        return raw[0]
    rizhu = str(chart.get("rizhu") or "").strip()
    if rizhu and rizhu[0] in GAN_WUXING:
        return rizhu[0]
    sizhu = chart.get("sizhu") or {}
    day = str(sizhu.get("日柱") or "").strip()
    if day and day[0] in GAN_WUXING:
        return day[0]
    return ""


def _relations(today_zhi, chart):
    """今日地支与用户四柱的关系。返回 (文字列表, 结构化列表)。"""
    sizhu = (chart or {}).get("sizhu") or {}
    if not isinstance(sizhu, dict):
        return [], []
    lines, rows = [], []
    for pillar in PILLARS:
        value = str(sizhu.get(pillar) or "").strip()
        if len(value) < 2:
            continue
        zhi = value[-1]
        if zhi not in ZHI_CHONG:
            continue
        if ZHI_CHONG[zhi] == today_zhi:
            kind, label = "冲", "相冲"
        elif ZHI_HE[zhi] == today_zhi:
            kind, label = "合", "六合"
        elif ZHI_HAI[zhi] == today_zhi:
            kind, label = "害", "相害"
        elif ZHI_XING.get(zhi) == today_zhi:
            kind, label = "刑", "相刑"
        elif zhi == today_zhi and zhi in SELF_XING:
            kind, label = "刑", "自刑"
        else:
            continue
        rows.append({"pillar": pillar, "zhi": zhi, "kind": kind})
        lines.append("今日地支{}与你的{}{}（{}{}{}）".format(
            today_zhi, pillar, label, zhi, today_zhi, kind
        ))
    return lines, rows


def build(now=None, chart=None) -> dict:
    """算出今日的历法事实。纯函数（now 可注入），单测据此固定日期。"""
    from lunar_python import Solar

    moment = _now(now)
    solar = Solar.fromDate(moment)
    lunar = solar.getLunar()
    year_gz = lunar.getYearInGanZhi()
    month_gz = lunar.getMonthInGanZhi()
    day_gz = lunar.getDayInGanZhi()
    today_gan, today_zhi = day_gz[0], day_gz[1]

    date_text = "{}年{}月{}日 {}".format(
        moment.year, moment.month, moment.day, WEEKDAYS[moment.weekday()]
    )
    lunar_text = "{}年{}月{}".format(
        lunar.getYearInGanZhi(), lunar.getMonthInChinese(), lunar.getDayInChinese()
    )
    yiji = {
        "宜": list(lunar.getDayYi() or [])[:8],
        "忌": list(lunar.getDayJi() or [])[:8],
    }
    chong = lunar.getDayChongDesc()
    sha = lunar.getDaySha()

    dm = _day_master(chart)
    god = ten_god(dm, today_gan) if dm else ""
    rel_lines, rel_rows = _relations(today_zhi, chart) if dm else ([], [])

    facts = {
        "date": date_text,
        "lunar": lunar_text,
        "ganzhi": "{}年 {}月 {}日".format(year_gz, month_gz, day_gz),
        "today_gan": today_gan,
        "today_zhi": today_zhi,
        "day_master": dm,
        "ten_god": god,
        "relations": rel_lines,
        "relation_rows": rel_rows,
        "yi": yiji["宜"],
        "ji": yiji["忌"],
        "chong": chong,
        "sha": sha,
        "jieqi": lunar.getJieQi() or "",
        "has_chart": bool(dm),
    }
    facts["text"] = _facts_text(facts)
    return facts


def _facts_text(facts) -> str:
    lines = [
        "公历：{}".format(facts["date"]),
        "农历：{}".format(facts["lunar"]),
        "四柱：{}".format(facts["ganzhi"]),
    ]
    if facts["has_chart"]:
        lines.append("用户日主：{}；今日天干 {} 对日主为「{}」".format(
            facts["day_master"], facts["today_gan"], facts["ten_god"]
        ))
        if facts["relations"]:
            lines.extend(facts["relations"])
        else:
            lines.append("今日地支与用户四柱没有冲、合、害、刑")
    lines.append("通书宜：{}".format("、".join(facts["yi"]) or "未列"))
    lines.append("通书忌：{}".format("、".join(facts["ji"]) or "未列"))
    lines.append("冲煞：冲{}，煞{}".format(facts["chong"], facts["sha"]))
    if facts["jieqi"]:
        lines.append("节气：{}".format(facts["jieqi"]))
    return "\n".join(lines)


def _template(facts) -> str:
    parts = ["今天是{}，农历{}，{}。".format(
        facts["date"], facts["lunar"], facts["ganzhi"]
    )]
    if facts["has_chart"]:
        parts.append(
            "你的日主是{}，今日天干{}对你而言是「{}」。".format(
                facts["day_master"], facts["today_gan"], facts["ten_god"]
            )
        )
        if facts["relations"]:
            parts.append("；".join(facts["relations"]) + "。")
        else:
            parts.append("今日地支与你的四柱没有明显的冲合，按平常节奏安排就好。")
    parts.append("通书宜：{}；忌：{}。".format(
        "、".join(facts["yi"]) or "未列", "、".join(facts["ji"]) or "未列"
    ))
    parts.append("今日冲{}，煞{}。".format(facts["chong"], facts["sha"]))
    parts.append("宜忌来自通书，只作日程参考，不预示吉凶。今天把重要的事排在精力好的时段，留一点机动时间。")
    return "".join(parts)


def _answer_base(answer, facts, model, reason, llm_calls) -> dict:
    return {
        "answer": answer,
        "can_answer": True,
        "refusal_reason": None,
        "citations": [],
        "citations_chunk_ids": [],
        "citation_map": [],
        "invalid_citations": [],
        "retrieved_chunk_ids": [],
        "invalid_output": False,
        "llm_calls": llm_calls,
        "disclaimer": compliance.DISCLAIMER,
        "lane": "daily",
        "daily": facts,
        "route": {
            "tier": "small",
            "model": model,
            "reason": reason,
            "signals": [],
            "forced": False,
            "enabled": True,
            "escalated": False,
        },
    }


def _parse_text(raw) -> str:
    text = str(raw or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text.split("\n", 1)[-1] if "\n" in text else text
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            return str(data.get("text") or data.get("answer") or "").strip()
    except (TypeError, json.JSONDecodeError):
        pass
    return text


def answer(question, *, chart=None, history=None, memories=None, api_key=None,
           now=None) -> dict:
    """今日运势的完整回答。模型只润色，失败就回退模板。"""
    facts = build(now=now, chart=chart)
    template = _template(facts)
    api_key = api_key or os.environ.get("DEEPSEEK_API_KEY")
    if not api_key:
        return _answer_base(template, facts, "template", "今日运势：历法模板（无模型 key）", 0)

    import rag
    from conversation import history_block, memory_block, normalize_history

    spec = router.spec_for(router.SMALL)
    context = "\n\n".join(
        part for part in (
            history_block(normalize_history(history)),
            memory_block(memories),
        ) if part
    ) or "（无）"
    messages = [
        {"role": "system", "content": "你只输出一段给用户看的今日提示，不编造事实。"},
        {"role": "user", "content": DAILY_PROMPT.format(
            facts=facts["text"], context=context,
            question=(question or "今日运势").strip(),
        )},
    ]
    try:
        raw = rag._chat(messages, api_key=api_key, model=spec.model,
                        thinking=spec.thinking, reasoning_effort=spec.effort)
        polished = _parse_text(raw)
    except Exception:  # noqa: BLE001 - 润色失败不能用错误页代替今日运势
        polished = ""
    if len(polished) < 20:
        return _answer_base(template, facts, "template", "今日运势：历法模板（润色失败回退）", 1)
    return _answer_base(polished, facts, spec.model, "今日运势：历法+盘面，小模型润色", 1)
