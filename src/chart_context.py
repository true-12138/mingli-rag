# -*- coding: utf-8 -*-
"""把排盘结果带进对话，作为「已算好的事实」而不是检索证据。

为什么单独一个模块：聊天和排盘解读对盘面的用法不一样。

- `fortune/interpret.py` 是**整段解读**：盘面是主题，古籍片段只是术语材料。
- 这里是**追问**：用户已经在排盘页拿到了盘，接着问「那我这盘适合什么方向」。
  盘面进 prompt，但引用仍然只能来自本轮检索到的片段——盘面本身不是出处，
  它只是一张算好的表。

三条边界写死在代码里：

1. 只收前端传来的固定结构（bazi / astro / tarot / physiognomy），大小有上限；
2. 盘面只做压缩后进 prompt，不让模型「重算」或补盘面里没有的星体神煞；
3. 有盘面时检索问句要带上盘面关键词，否则「我这盘」这类问法检索不到东西。

相术（physiognomy）和三种盘不一样：没有历法可算，进 prompt 的是本机识别模型
从照片里提取、用户又核对过一眼的几何特征卡。规则里写明这是「识别特征」，
模型就不会把它当成自己看过照片，也不会把几何特征说成命运结论。
"""
from __future__ import annotations

import json

MAX_CHART_BYTES = 16 * 1024
KINDS = ("bazi", "astro", "tarot", "physiognomy", "name")

# 进 system prompt 的一条规则：和原有规则并存，不替换。
CHART_RULE = (
    "本轮附带【盘面】。盘面是程序算出的既定事实：可以据此说明这张盘的情况，"
    "但不得修改、不得重新推算、不得补充盘面里没有的星体或神煞。"
    "盘面不是出处——引用编号仍然只能来自本轮检索到的片段，不能拿盘面当引用依据。"
    "用户问「我的命好不好 / 这盘怎么样 / 我适合什么方向」时，这是对这盘的总评价，"
    "必须结合盘面作答，不许整题拒答：先讲古籍怎么论富贵、康宁、寿考、清秀、格局成器"
    "（每条带引用），再用盘面的日主强弱、月令、格局、调候、喜忌说长处与短板，"
    "最后给方向；某一维度片段里没有，就写「片段中没有」，不要因此拒答整题。"
)

# 相术没有程序算出来的盘，特征卡是识别模型从照片里量出来的几何特征。
# 规则要防两件事：把「识别特征」说成「我看了你的照片」；以及据此下健康、婚配一类断言。
PHYSIOGNOMY_RULE = (
    "本轮附带【盘面】。相术特征卡是本机识别模型从照片里量出的几何特征"
    "（脸型比例、眉毛浓淡、眼鼻口的宽长等），不是你看到的照片，也不是命运结论："
    "只能按这些特征查古籍说法，不得声称看过照片、不得推断用户长相的细节，"
    "也不得补充特征卡里没有的部位。识别模型没覆盖的部位，用户可以自己补一句，"
    "那一条按「用户补充」对待。盘面不是出处——引用编号仍然只能来自"
    "本轮检索到的片段。"
    "用户特别关心痣、发型、眉形时，要按特征逐条给说法和建议：先把古籍对"
    "这个部位的原文说出来（带引用编号，如「面无善痣，方为贵」「额横七星」"
    "「发际高超，主聪敏灵慧」「耳珠生黑子」），再讲这个说法在相书里的来路，"
    "最后给不伤人、可执行的建议（修饰、心态、行事方式、作息）；"
    "片段里谈到的部位逐条写，没谈到的部位直说「这一条片段中没有」。"
    "「痣」在古籍中多写作「黑子」，检索和引用时按同一个词处理；"
    "两本书对同一部位说法相反时并列原文，不要合成一个结论。"
    "**建议每一处都要给，片段没有针对该部位的断语也要给**，并说明这条建议"
    "来自相书的一般原则或生活常识，不是针对这颗痣的断语；不能只写"
    "「片段中没有」就结束。"
    "痣的处理只有一条：古籍按部位论吉凶是文化说法，不是医学结论，"
    "身上痣的变化（变大、变色、发痒、出血）以医生意见为准；"
    "不劝人去痣，也不劝人留痣。相术只作古籍知识参考，"
    "不下健康诊断、不推断疾病、不作婚配与命运断言。"
)

# 姓名盘是查表算出来的，但要防两件事：把 1928 年的五格剖象说成古籍；
# 以及顺着「名字不好」引申出改名、命运断言。
NAME_RULE = (
    "本轮附带【盘面】。姓名盘由程序按康熙笔画和五格剖象表算出，是既定事实："
    "可以解释，不能修改或重算笔画。五格剖象是 1928 年熊崎健翁整理的现代数理体系，"
    "不是中国古代古籍——可以说「这套体系的说法是」，不得说成「古书云」「古人认为」。"
    "五格、三才、三运的数理、五行、吉凶与说明已经完整写在盘面里，回答以盘面为准。"
    "这套体系本来就不在古籍语料中：**即使片段没有谈到姓名学、甚至本轮没有片段，"
    "也必须按盘面直接作答，不得以「语料没有依据」拒答**；没有可引片段时 citations 写 []，"
    "正文不要标 [n]。姓名只作文化参考，不推导改名、健康、婚配与命运断言。"
)


def normalize(candidate):
    """校验并返回盘面；不合法一律返回 None，让调用方退化成普通问答。

    宁可少一个功能，也不要让一个半截盘面进 prompt——模型会照着残缺字段编。
    """
    if not isinstance(candidate, dict):
        return None
    if candidate.get("kind") not in KINDS:
        return None
    try:
        raw = json.dumps(candidate, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        return None
    if len(raw.encode("utf-8")) > MAX_CHART_BYTES:
        return None
    # 用解读模块的字段白名单试压一遍：缺字段的盘在这里就淘汰，
    # 不会等到拼 prompt 时才 KeyError。
    try:
        from fortune.interpret import _payload

        payload = _payload(candidate)
    except Exception:
        return None
    if not isinstance(payload, dict) or not payload:
        return None
    return candidate


def prompt_block(chart):
    """压缩成一段 prompt 文本。chart 不合法时返回空串。"""
    chart = normalize(chart)
    if chart is None:
        return ""
    try:
        from fortune.interpret import _payload

        payload = _payload(chart)
    except Exception:
        return ""
    body = json.dumps(payload, ensure_ascii=False, indent=2)
    # 相术卡是照片识别、姓名盘是查表，不能照搬「程序按历法算出」的说法
    if chart.get("kind") == "physiognomy":
        head = (
            "【盘面】\n"
            "（以下是本机识别模型从照片里量出的相术特征，不是命运结论：只能据此查古籍说法，"
            "不得声称看过照片、不得推断长相细节、不得补项；盘面本身不是引用依据。）\n"
        )
    elif chart.get("kind") == "name":
        head = (
            "【盘面】\n"
            "（以下是程序按康熙笔画与五格剖象表查出的姓名盘，是既定事实："
            "可以解释，不能改笔画；五格剖象属现代数理体系，不是古籍；"
            "盘面本身不是引用依据。）\n"
        )
    else:
        head = (
            "【盘面】\n"
            "（以下由程序按历法算出，是既定事实：可以解释，不能修改或补项；"
            "盘面本身不是引用依据。）\n"
        )
    return head + body


def retrieval_query(chart, question):
    """盘面关键词 + 用户问题，只用于检索，不展示给用户。

    「我这个八字适合什么方向」里的「我这个」对检索没有信息量；
    补上日主、十神、五行之后，检索才可能命中相关的古籍段落。
    """
    chart = normalize(chart)
    if chart is None:
        return (question or "").strip()
    try:
        from fortune.interpret import _retrieval_query

        return _retrieval_query(chart, question)
    except Exception:
        return (question or "").strip()


def system_prompt(base, chart):
    """有盘面时在 system prompt 末尾追加一条规则；没有就原样返回。"""
    chart = normalize(chart)
    if chart is None:
        return base
    kind = chart.get("kind")
    if kind == "physiognomy":
        rule = PHYSIOGNOMY_RULE
    elif kind == "name":
        rule = NAME_RULE
    else:
        rule = CHART_RULE
    return base.rstrip() + "\n\n" + rule + "\n"
