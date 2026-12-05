# -*- coding: utf-8 -*-
"""全局合规：五处最终作答 prompt 都挂同一条红线，前端挂同一句免责声明。

为什么是 prompt 层而不是输入层：疾病、财、官讼都是古籍里的正常词，
按词频拦输入会把《三命通会》的正常问答一起拦掉。可执行的拦截放在出口
（模型必须拒敏感结论），输入侧的意图分流以后归 Router 层管。

用源码正则而不是 import，避免加载语料和模型；只有 compliance 本体是轻量模块。
"""
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
sys.path.insert(0, str(SRC))

import compliance  # noqa: E402

REQUIRED = "本测算结果基于古籍文化研究，仅供娱乐参考，请勿作为医疗、投资等专业决策依据。"


def _src(source: str) -> str:
    return (SRC / source).read_text(encoding="utf-8")


def test_disclaimer_is_exact():
    assert compliance.DISCLAIMER == REQUIRED


def test_rules_cover_medical_investment_legal():
    for word in ("医疗", "投资", "法律"):
        assert word in compliance.SYSTEM_RULES, word
    # 拒答时必须指向专业人士，而不是给一份「可执行步骤」
    assert "律师" in compliance.SYSTEM_RULES
    assert "医生" in compliance.SYSTEM_RULES


# 每个最终作答的 system prompt 都必须追加 SYSTEM_RULES。
# 少挂一处，那条链路的回答就没有合规红线。
PROMPTS = [
    ("rag.py", "SYSTEM_PROMPT"),
    ("agent.py", "SYSTEM_PROMPT"),
    ("agent.py", "FUNCTION_SYSTEM_PROMPT"),
    ("agent_multi.py", "SYNTHESIZER_PROMPT"),
    ("fortune/interpret.py", "SYSTEM_PROMPT"),
]


@pytest.mark.parametrize("source,name", PROMPTS)
def test_prompt_appends_global_rules(source, name):
    src = _src(source)
    # prompt 后面可以再拼别的口径（如 answer_policy.EVALUATION_RULE），
    # 但最后一项必须是 compliance.SYSTEM_RULES：红线放在最末尾才压得住
    # 前面「评价类问题必须答」这类放宽条目。
    m = re.search(name + r'\s*=\s*"""(.*?)"""', src, re.S)
    assert m, "{} 的 {} 不是三引号 prompt".format(source, name)
    tail = src[m.end():]
    assert re.match(
        r'\s*(?:\+\s*[A-Za-z_][\w.]*\s*)*\+\s*compliance\.SYSTEM_RULES', tail
    ), "{} 的 {} 没有在末尾追加 compliance.SYSTEM_RULES".format(source, name)
    assert re.search(r"^import compliance", src, re.M), \
        "{} 缺 import compliance".format(source)


# mock 掉的 prompt 也要能拼出完整红线：模块本身可直接加载。
def test_rules_text_is_self_contained():
    assert compliance.SYSTEM_RULES.startswith("\n")
    assert "【全局合规红线" in compliance.SYSTEM_RULES
    # 红线要压过前面所有规则，否则会被「放宽拒答」的条目读回来
    assert "优先于以上所有规则" in compliance.SYSTEM_RULES


# 前端那句必须一字不差：前后端文案漂移时，用户看到的是两套口径。
def test_frontend_renders_same_text():
    tsx = (ROOT / "frontend" / "src" / "components" / "ComplianceNote.tsx").read_text(
        encoding="utf-8"
    )
    assert REQUIRED in tsx
