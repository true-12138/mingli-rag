# -*- coding: utf-8 -*-
"""9 个工具的 OpenAI function calling 声明。

写成显式 schema 而不是从函数签名反射生成，是为了控制 description——
模型靠它决定「什么时候该调这个工具、query 写什么」，这层信息签名里没有。
`tests/test_tool_schema.py` 会检查 schema 与 tools.TOOLS 一一对应，
避免改了函数忘了改 schema。
"""
from __future__ import annotations

SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "search_classics",
            "description": (
                "在古籍语料里检索原文片段。返回 chunk_id、书名、篇名和正文。"
                "query 用 2–8 字的术语本身，不要塞整句问题；"
                "查特定书时传 book（书名片段即可，如「子平真诠」指《子平真诠评注》）。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "检索词，2–8 字的术语或别名"},
                    "k": {"type": "integer", "description": "返回条数，默认 5", "default": 5},
                    "book": {"type": "string", "description": "限定书名片段，不传则全库检索"},
                    "mode": {
                        "type": "string",
                        "enum": ["rrf", "dense", "bm25"],
                        "description": "dense=语义；bm25=字面精确术语；rrf=融合（默认）",
                        "default": "rrf",
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fetch_chunk",
            "description": (
                "按 chunk_id 取完整原文。命中的是目录/篇名（如「三十一．论正官」）却没有正文时，"
                "用 with_neighbors=true 取相邻段落。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "chunk_id": {"type": "integer", "description": "检索结果里的 chunk_id"},
                    "with_neighbors": {
                        "type": "boolean",
                        "description": "是否同时返回前后各一条", "default": False,
                    },
                },
                "required": ["chunk_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_books",
            "description": "列出语料库里所有书及其 chunk 数。不确定某本书在不在库里时用。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_terms",
            "description": "查术语表，返回该术语的释义。术语表是词典不是原文，不能作为引用出处。",
            "parameters": {
                "type": "object",
                "properties": {
                    "term": {"type": "string", "description": "术语，如「空亡」「天乙贵人」"},
                    "limit": {"type": "integer", "description": "返回条数，默认 5", "default": 5},
                },
                "required": ["term"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "draw_bazi",
            "description": (
                "排八字盘：返回四柱、藏干、十神、五行和大运。纯历法计算，"
                "同样的输入永远同一个盘；返回值是既成事实，不要重算或补充盘里没有的神煞。"
                "知道出生地就传 city 或 lon，排盘会先做真太阳时校正（时辰可能因此改变）。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "year": {"type": "integer", "description": "公历年"},
                    "month": {"type": "integer", "description": "公历月 1–12"},
                    "day": {"type": "integer", "description": "公历日"},
                    "hour": {"type": "integer", "description": "小时 0–23，不知道就传 0", "default": 0},
                    "minute": {"type": "integer", "description": "分钟 0–59", "default": 0},
                    "gender": {"type": "string", "enum": ["male", "female"], "default": "male"},
                    "city": {"type": "string", "description": "出生城市名，如「杭州」；用于真太阳时校正"},
                    "lon": {"type": "number", "description": "出生地经度（东经为正），比城市更准"},
                    "tz": {"type": "number", "description": "出生地时区，默认 8.0（东八区）", "default": 8.0},
                },
                "required": ["year", "month", "day"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "draw_astro",
            "description": (
                "排西方本命星盘（整宫制）：太阳、月亮等行星的星座与宫位、相位。"
                "问星座、月亮落在哪、星盘时用它；它排的不是紫微斗数。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "year": {"type": "integer"},
                    "month": {"type": "integer"},
                    "day": {"type": "integer"},
                    "hour": {"type": "integer", "default": 0},
                    "minute": {"type": "integer", "default": 0},
                    "tz": {"type": "number", "description": "时区，默认 8.0（东八区）", "default": 8.0},
                    "lat": {"type": "number", "description": "纬度，默认北京", "default": 39.90},
                    "lon": {"type": "number", "description": "经度，默认北京", "default": 116.40},
                    "city": {"type": "string", "description": "出生地城市名", "default": "北京"},
                },
                "required": ["year", "month", "day"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "draw_name",
            "description": (
                "算姓名五格盘：康熙笔画、五格三才、81 数理与三大运势。纯查表，"
                "不是古籍；回答时要说「这套体系」（1928 年熊崎健翁整理），"
                "不得冒充「古书云」，也不据此下改名或命运断言。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "surname": {"type": "string", "description": "姓，1–2 字"},
                    "given": {"type": "string", "description": "名，1–2 字"},
                },
                "required": ["surname", "given"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "weather",
            "description": (
                "查实时天气和未来几天预报（open-meteo，无需 key）。"
                "用户问天气、气温、下不下雨、要不要带伞时调用；"
                "location 传城市名（如「深圳」「杭州」），不知道城市就先问用户。"
                "返回的是实时数据，回答时以它为准，不要凭记忆编温度。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "location": {"type": "string", "description": "城市名，如「深圳」"},
                    "days": {
                        "type": "integer",
                        "description": "预报天数 1–7，默认 3",
                        "default": 3,
                    },
                },
                "required": ["location"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "draw_tarot",
            "description": "抽塔罗牌。seed 固定时结果可复现。",
            "parameters": {
                "type": "object",
                "properties": {
                    "n": {"type": "integer", "description": "张数，默认 3", "default": 3},
                    "seed": {"type": "integer", "description": "随机种子，不传则随机"},
                    "spread": {
                        "type": "string",
                        "enum": ["single", "three", "cross"],
                        "description": "牌阵，默认 single",
                    },
                },
            },
        },
    },
]

NAME2SCHEMA = {s["function"]["name"]: s for s in SCHEMAS}


def all_schemas():
    """内置 9 个 + 已挂载的外部 MCP 工具。

    `SCHEMAS` 保持静态，单测和文档都以它为准；外部工具只有在
    `mcp_servers.json` 存在时才会出现，没配置就原样返回。
    延迟 import tools 是为了避免 tools ↔ tool_schema 的循环导入。
    """
    base = list(SCHEMAS)
    try:
        from tools import external_registry
        reg = external_registry()
    except Exception:  # noqa: BLE001 - 挂载失败不能拖垮内置工具
        return base
    if reg is not None:
        base.extend(reg.schemas())
    return base
