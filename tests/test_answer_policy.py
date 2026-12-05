# -*- coding: utf-8 -*-
"""回答口径：评价类问题与相术追问必须答，且四条回答路径挂的是同一份口径。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import answer_policy  # noqa: E402
import chart_context  # noqa: E402


def test_evaluation_rule_forbids_refusal_and_keeps_citations():
    rule = answer_policy.EVALUATION_RULE
    # 关键一句：不许拿「语料中没有足够的依据」挡评价类问题
    assert "不许用「语料中没有足够的依据回答这个问题」" in rule
    # 四层结构里的依据面：富贵、寿考、清秀、日主强弱
    for word in ("富贵", "寿考", "清秀", "日主强弱", "喜忌"):
        assert word in rule, word
    # 引用不能丢：每一路说法都要带编号
    assert "引用编号" in rule
    # 放宽只针对评价：拿结论做现实决定仍然整题拒答
    assert "整题拒答" in rule
    assert "本条不改变它" in rule


def test_physiognomy_ask_rule_covers_mole_hair_brow():
    rule = answer_policy.PHYSIOGNOMY_ASK_RULE
    for word in ("痣", "发型", "眉形", "黑子", "发际"):
        assert word in rule, word
    # 没有断语的部位也要给建议，不能只写「片段中没有」
    assert "每一样都要给建议" in rule
    # 不替用户做医疗决定，也不替人去留痣
    assert "医生意见为准" in rule
    assert "不劝人点痣" in rule


def test_all_answer_paths_share_the_policy():
    import agent
    import agent_multi
    import compliance
    import rag

    prompts = [
        rag.SYSTEM_PROMPT,
        agent.SYSTEM_PROMPT,
        agent.FUNCTION_SYSTEM_PROMPT,
        agent_multi.SYNTHESIZER_PROMPT,
    ]
    for prompt in prompts:
        assert answer_policy.EVALUATION_RULE.strip() in prompt
        assert answer_policy.PHYSIOGNOMY_ASK_RULE.strip() in prompt
        # 合规红线压在最后：放宽拒答的条目不能把它读回来
        assert prompt.rstrip().endswith(compliance.SYSTEM_RULES.strip())


def test_chart_rule_requires_evaluation_answer_when_chart_present():
    assert "不许整题拒答" in chart_context.CHART_RULE
    assert "片段中没有" in chart_context.CHART_RULE
    # 相术规则要能回答痣、发型，同时守住「没看过照片」「不诊断」两条
    for word in ("痣", "发型", "眉形", "医生意见为准"):
        assert word in chart_context.PHYSIOGNOMY_RULE, word
    assert "不得声称看过照片" in chart_context.PHYSIOGNOMY_RULE
    assert "健康诊断" in chart_context.PHYSIOGNOMY_RULE
    # 痣与黑子按同一个词检索；没有断语也要给建议
    assert "黑子" in chart_context.PHYSIOGNOMY_RULE
    assert "也要给" in chart_context.PHYSIOGNOMY_RULE
