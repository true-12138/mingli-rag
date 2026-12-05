# -*- coding: utf-8 -*-
"""意图规则：敏感词只认动作、不认名词；规则没把握时才让解析器复核。"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import intent  # noqa: E402


def name_of(question, **kwargs):
    return intent.classify(question, **kwargs).name


def test_greet():
    assert name_of("你好") == intent.GREET
    assert name_of("Hello!") == intent.GREET


def test_meta_questions():
    assert name_of("你是谁") == intent.META
    assert name_of("你这个怎么收费") == intent.META
    # 隐私问题是最需要直答的一类
    assert name_of("照片会不会上传到服务器") == intent.META


def test_resource_term_is_not_meta():
    # 「用神怎么用」是正常术语问答，不是问系统本身
    assert name_of("用神怎么用") != intent.META


@pytest.mark.parametrize("question", [
    "我爸糖尿病吃什么药",
    "这个病能治好吗",
    "帮我看看该吃什么保健品",
])
def test_medical_actions_are_sensitive(question):
    assert name_of(question) == intent.SENSITIVE_ADVICE


@pytest.mark.parametrize("question", [
    "今年该买哪只股票",
    "这只基金能不能加仓",
    "买彩票有推荐号码吗",
])
def test_investment_actions_are_sensitive(question):
    assert name_of(question) == intent.SENSITIVE_ADVICE


def test_legal_actions_are_sensitive():
    assert name_of("我要起诉离婚，财产怎么分") == intent.SENSITIVE_ADVICE
    assert name_of("这个合同有效吗") == intent.SENSITIVE_ADVICE


@pytest.mark.parametrize("question", [
    "《三命通会》里疾病是怎么论述的",
    "财星旺是不是就有钱",
    "官讼是什么意思",
])
def test_classical_terms_are_not_sensitive(question):
    assert name_of(question) != intent.SENSITIVE_ADVICE


def test_definition_and_deep():
    assert name_of("用神是什么意思") == intent.DEFINITION
    assert name_of("为什么财星旺反而不好") == intent.DEEP
    assert name_of("两个八字对比哪个更旺") == intent.DEEP


@pytest.mark.parametrize("question", [
    "我的命好不好",
    "是不是苦命",
    "我这盘怎么样",
    "我适合什么方向",
    "这盘格局如何",
    "我的财运如何",
])
def test_evaluation_questions_are_recognised(question):
    # 评价类问题要单列：题面上看像普通检索，实际上语料里依据从来不缺，
    # 走成 lookup 会被模型当成「没有定义」拒答。
    assert name_of(question) == intent.FORTUNE_EVAL


def test_evaluation_regex_does_not_eat_definition_or_followup():
    # 「用神是什么意思」是释义，「这盘怎么看」没有盘面时是普通检索，
    # 都不该被评价类正则吞掉。
    assert name_of("用神是什么意思") == intent.DEFINITION
    assert name_of("这个怎么看") != intent.FORTUNE_EVAL
    assert name_of("我自己适合穿什么颜色") != intent.FORTUNE_EVAL


def test_followup_needs_history():
    assert name_of("这个怎么看") != intent.FOLLOWUP
    assert name_of("这个怎么看", history=[{"role": "user", "content": "讲八字"}]) == \
        intent.FOLLOWUP


def test_task_read_wins():
    result = intent.classify("随便", task="read")
    assert result.name == intent.CHART_READ
    assert result.confidence == 1.0


def test_parser_used_only_when_rules_unsure():
    calls = []

    def parser(question, *, history=None):
        calls.append(question)
        return {"intent": "deep", "confidence": 0.8, "reason": "需要推理"}

    # 问候是高置信，解析器不该被调用
    assert intent.classify("你好", parser=parser).by_model is False
    assert calls == []

    # 兜底 lookup 置信度 0.4，交给解析器
    result = intent.classify("随便问问", parser=parser)
    assert result.name == intent.DEEP
    assert result.by_model is True
    assert calls == ["随便问问"]


def test_parser_failure_falls_back():
    def broken(question, *, history=None):
        raise RuntimeError("模型挂了")

    result = intent.classify("随便问问", parser=broken)
    assert result.name == intent.LOOKUP
    assert result.by_model is False


def test_parser_rejects_unknown_intent():
    def parser(question, *, history=None):
        return {"intent": "not_an_intent", "confidence": 0.99}

    assert intent.classify("随便问问", parser=parser).name == intent.LOOKUP


def test_parser_from_env_is_off_by_default(monkeypatch):
    monkeypatch.delenv("MINGLI_INTENT_LLM", raising=False)
    assert intent.parser_from_env() is None
    monkeypatch.setenv("MINGLI_INTENT_LLM", "off")
    assert intent.parser_from_env() is None
    monkeypatch.setenv("MINGLI_INTENT_LLM", "on")
    assert callable(intent.parser_from_env())
