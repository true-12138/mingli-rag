# -*- coding: utf-8 -*-
"""回答之后的追问建议：模板生成，零模型调用。

为什么不用模型现写：线上实测 Agent 链路一问约 196.8 秒。追问要的是「结果
一出来就能点」的流畅感，再加一次模型调用，用户等到的是下一个卸载理由。
模板的代价是措辞固定，但每一条都是从**这张盘里真实存在的字段**读出来的，
不会凭空造一个盘面里没有的神煞或星体。

两条纪律：

1. 只用已确认的长期记忆（`kind=fact` 且值长度合适）。pending 值用户还没确认，
   拿它做追问等于替用户承认了一件他没说过的事。
2. 追问是一句**问句**，不是结论。「你提过 X，要不要结合这张盘说说」可以；
   「因为 X，所以你最近会 Y」是断言，模板不生成因果预测。
"""
from __future__ import annotations

MAX_ITEMS = 3
MEMORY_MIN_CHARS = 6
MEMORY_MAX_CHARS = 40
MEMORY_PREFIX = "你提过「{}」，要不要结合这张盘具体说说？"


def _s(value):
    return str(value or "").strip()


def _chart_items(chart):
    """按盘种出候选模板；每条是 (追问, 依据标签)。"""
    kind = chart.get("kind")
    items = []

    if kind == "bazi":
        current = chart.get("current_dayun") or {}
        ganzhi = _s(current.get("ganzhi"))
        if ganzhi:
            items.append(("当前这步%s大运，主要看什么？" % ganzhi, "chart:dayun"))
        day_master = _s(chart.get("day_master"))
        if day_master:
            items.append(("日主%s的性格底色怎么理解？" % day_master, "chart:day_master"))
        missing = [_s(x) for x in (chart.get("wuxing_missing") or []) if _s(x)]
        if missing:
            items.append(("盘里缺%s，对性格有什么影响？" % "".join(missing),
                          "chart:wuxing_missing"))
        else:
            items.append(("这张盘里哪个十神最值得注意？", "chart:shishen"))
    elif kind == "astro":
        asc = _s((chart.get("asc") or {}).get("sign"))
        if asc:
            items.append(("上升%s在人际相处上意味着什么？" % asc, "chart:asc"))
        for planet in chart.get("planets") or []:
            name, sign = _s(planet.get("name")), _s(planet.get("sign"))
            if name in ("太阳", "月亮") and sign:
                items.append(("%s%s在这张盘里怎么体现？" % (name, sign),
                              "chart:" + name))
        items.append(("这张盘里最明显的相位是哪一组？", "chart:aspects"))
    elif kind == "tarot":
        cards = chart.get("cards") or []
        if cards:
            first = cards[0]
            name, position = _s(first.get("name")), _s(first.get("position"))
            if name:
                text = (
                    "「%s」在「%s」位置怎么解读？" % (name, position)
                    if position else "「%s」这张牌怎么解读？" % name
                )
                items.append((text, "chart:card"))
        if len(cards) > 1:
            items.append(("这几张牌之间有什么呼应？", "chart:spread"))
        items.append(("抽到的牌可以怎么用来自我反思？", "chart:reflection"))
    elif kind == "name":
        ren = (chart.get("wuge") or {}).get("ren") or {}
        if ren.get("num"):
            items.append(("人格数%d在这套体系里主管什么？" % int(ren["num"]),
                          "chart:ren"))
        combo = _s((chart.get("sancai") or {}).get("combo"))
        if combo:
            items.append(("三才%s的配置怎么解释？" % combo, "chart:sancai"))
        items.append(("这套五格体系能说明什么、不能说明什么？", "chart:limits"))
    elif kind == "physiognomy":
        subject = _s(chart.get("subject"))
        features = chart.get("features")
        if isinstance(features, dict):
            for key, value in list(features.items())[:2]:
                key, value = _s(key), _s(value)
                if key and value:
                    items.append(("「%s%s」，古籍怎么论？" % (key, value),
                                  "chart:feature"))
        if subject:
            items.append(("%s在古籍里最常讨论的是哪些部位？" % subject,
                          "chart:%s" % subject))

    return items


def _memory_item(memories, question):
    """最多一条记忆追问；没有合适的已确认事实就返回 None。"""
    for memory in memories or []:
        if isinstance(memory, dict):
            kind = memory.get("kind")
            key = memory.get("key")
            value = memory.get("value")
        else:
            kind = getattr(memory, "kind", "")
            key = getattr(memory, "key", "")
            value = getattr(memory, "value", "")
        if kind != "fact":
            continue
        value = _s(value)
        if not (MEMORY_MIN_CHARS <= len(value) <= MEMORY_MAX_CHARS):
            continue
        if "\n" in value:
            continue
        text = MEMORY_PREFIX.format(value)
        if question and _s(question) in text:
            continue
        return {"text": text, "why": "memory:%s" % _s(key)}
    return None


def suggest(chart, memories=None, question=None, limit=MAX_ITEMS):
    """返回 [{"text": 问句, "why": 依据}]，最多 limit 条。

    没有合法盘面时返回空列表：没有盘就没有「结合这张盘」可问，
    退回普通的「还有别的说法吗」由前端按引用书目另出。
    """
    if not isinstance(chart, dict) or not chart.get("kind"):
        return []
    question = _s(question)

    out = []
    memory_item = _memory_item(memories, question)
    if memory_item is not None:
        out.append(memory_item)

    for text, why in _chart_items(chart):
        if len(out) >= max(1, int(limit or MAX_ITEMS)):
            break
        # 和用户刚问过的话重合就不再提，免得出现「你刚问过的那个问题」。
        if question and (text in question or question in text):
            continue
        if any(item["text"] == text for item in out):
            continue
        out.append({"text": text, "why": why})

    return out[: max(1, int(limit or MAX_ITEMS))]
