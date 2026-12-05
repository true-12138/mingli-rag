# -*- coding: utf-8 -*-
"""`/v1/conversations` 接口测试：不调模型、不联网，用内存 SQLite。"""
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import api
import api_conversations
from db import repo
from db.base import Base, get_session, make_engine


def _rag_result():
    return {
        "can_answer": True,
        "answer": "测试回答 [1]",
        "citations": [1],
        "citations_chunk_ids": [1],
        "invalid_citations": [],
        "invalid_output": False,
        "refusal_reason": None,
        "retrieved_chunk_ids": [1],
        "rewritten_question": "独立问题",
        "history_turns": 1,
        "llm_calls": 2,
    }


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.delenv("MINGLI_API_TOKEN", raising=False)
    # 这组用例都桩在 rag.answer 上：关掉「命理题自动进工具 Agent」，让默认
    # 命理题仍落单轮通道。自动选通道本身由 test_auto_mode.py 覆盖。
    monkeypatch.setenv("MINGLI_LANE_AGENT", "off")

    # 每个测试一个独立的内存库；覆盖 get_session，接口不会碰 data/app.sqlite3。
    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)
    TestingSession = sessionmaker(bind=engine, expire_on_commit=False)

    def override_session():
        session = TestingSession()
        try:
            yield session
        finally:
            session.close()

    api.app.dependency_overrides[get_session] = override_session
    with TestClient(api.app) as test_client:
        yield test_client
    api.app.dependency_overrides.clear()
    Base.metadata.drop_all(engine)


def _create(client, anon="anon-1", title=None):
    r = client.post(
        "/v1/conversations",
        json={"title": title} if title else {},
        headers={"X-Anonymous-Id": anon},
    )
    assert r.status_code == 201, r.text
    return r.json()


def test_create_list_get_delete(client):
    conv = _create(client, title="第一个会话")
    assert conv["title"] == "第一个会话"
    assert conv["message_count"] == 0

    listed = client.get(
        "/v1/conversations", headers={"X-Anonymous-Id": "anon-1"}
    ).json()
    assert [c["id"] for c in listed] == [conv["id"]]

    detail = client.get(
        f"/v1/conversations/{conv['id']}", headers={"X-Anonymous-Id": "anon-1"}
    )
    assert detail.status_code == 200
    assert detail.json()["messages"] == []

    deleted = client.delete(
        f"/v1/conversations/{conv['id']}", headers={"X-Anonymous-Id": "anon-1"}
    )
    assert deleted.status_code == 204
    assert client.get(
        f"/v1/conversations/{conv['id']}", headers={"X-Anonymous-Id": "anon-1"}
    ).status_code == 404


def test_chat_stores_messages_and_reuses_history(client, monkeypatch):
    seen_history = []

    def fake_answer(question, top_k=5, mode="rrf", api_key=None, history=None,
                    memories=None, chart=None, tier="auto", chart_records=None):
        seen_history.append(history)
        return _rag_result()

    monkeypatch.setattr(api_conversations.rag, "answer", fake_answer)
    conv = _create(client)
    headers = {"X-Anonymous-Id": "anon-1"}

    first = client.post(
        f"/v1/conversations/{conv['id']}/chat",
        json={"question": "什么是羊刃？"},
        headers=headers,
    )
    assert first.status_code == 200, first.text
    assert first.json()["conversation_id"] == conv["id"]
    assert first.json()["user_message_id"] > 0
    assert seen_history[0] == []

    second = client.post(
        f"/v1/conversations/{conv['id']}/chat",
        json={"question": "那它分几种？"},
        headers=headers,
    )
    assert second.status_code == 200, second.text
    # 第二次请求时，服务端应该已经读到了第一轮的问答
    assert [m["role"] for m in seen_history[1]] == ["user", "assistant"]
    assert seen_history[1][0]["content"] == "什么是羊刃？"
    assert seen_history[1][1]["content"] == "测试回答 [1]"

    detail = client.get(
        f"/v1/conversations/{conv['id']}", headers=headers
    ).json()
    assert detail["message_count"] == 4
    assert [m["role"] for m in detail["messages"]] == [
        "user", "assistant", "user", "assistant",
    ]
    # 第一次提问后，默认标题改成问题前 30 个字
    assert detail["title"] == "什么是羊刃？"


def test_conversation_is_isolated_by_anonymous_id(client):
    conv = _create(client, anon="alice")
    assert client.get(
        f"/v1/conversations/{conv['id']}", headers={"X-Anonymous-Id": "bob"}
    ).status_code == 404
    assert client.get(
        "/v1/conversations", headers={"X-Anonymous-Id": "bob"}
    ).json() == []


def test_blank_question_and_unknown_conversation(client):
    conv = _create(client)
    headers = {"X-Anonymous-Id": "anon-1"}
    assert client.post(
        f"/v1/conversations/{conv['id']}/chat",
        json={"question": "   "},
        headers=headers,
    ).status_code == 422
    assert client.post(
        "/v1/conversations/not-exist/chat",
        json={"question": "q"},
        headers=headers,
    ).status_code == 404


def test_v1_requires_token_when_configured(client, monkeypatch):
    monkeypatch.setenv("MINGLI_API_TOKEN", "secret")
    assert client.get("/v1/conversations").status_code == 401
    assert client.get(
        "/v1/conversations", headers={"Authorization": "Bearer secret"}
    ).status_code == 200


def test_chat_persists_run_and_tool_calls(client, monkeypatch):
    def fake_agent(question, max_steps=6, api_key=None, history=None, memories=None,
                   chart=None, tier="auto", chart_records=None, approvals=None):
        out = _rag_result()
        out["llm_calls"] = 3
        out["trace"] = [{
            "step": 1,
            "agent": "retriever",
            "thought": "先搜术语",
            "action": "search_classics",
            "args": {"query": "羊刃", "book": "三命通会"},
            "ok": True,
            "chunk_ids": ["c1", "c2"],
            "error": None,
        }]
        out["steps"] = 1
        return out

    monkeypatch.setattr(api_conversations.agent, "agent_answer", fake_agent)
    headers = {"X-Anonymous-Id": "anon-1"}
    conv = _create(client)
    body = client.post(
        f"/v1/conversations/{conv['id']}/chat",
        json={"question": "羊刃分几种？", "mode": "agent"},
        headers=headers,
    ).json()
    assert body["run_id"]

    run = client.get(f"/v1/runs/{body['run_id']}", headers=headers)
    assert run.status_code == 200, run.text
    detail = run.json()
    assert detail["status"] == "succeeded"
    assert detail["can_answer"] is True
    assert detail["llm_calls"] == 3
    assert detail["tool_calls"][0]["tool_name"] == "search_classics"
    assert detail["tool_calls"][0]["agent"] == "retriever"
    assert detail["tool_calls"][0]["args"] == {"query": "羊刃", "book": "三命通会"}
    assert detail["tool_calls"][0]["chunk_ids"] == ["c1", "c2"]

    runs = client.get(
        f"/v1/conversations/{conv['id']}/runs", headers=headers
    ).json()
    assert [r["id"] for r in runs] == [body["run_id"]]


def test_uncovered_classics_falls_back_instead_of_refusing(client, monkeypatch):
    """古籍没依据时不再整题拒答：明确告知未覆盖，并改用日常回答。"""
    import chat_reply

    def fake_answer(question, top_k=5, mode="rrf", api_key=None, history=None,
                    memories=None, chart=None, tier="auto", chart_records=None):
        out = _rag_result()
        out.update({"can_answer": False, "answer": "拒答", "citations": []})
        return out

    def fake_chat(question, **kwargs):
        return {
            "answer": "按一般常识来说，股票短期涨跌没人能稳定预测，别把决定押在这上面。",
            "can_answer": True,
            "llm_calls": 1,
            "citations": [],
        }

    monkeypatch.setattr(api_conversations.rag, "answer", fake_answer)
    monkeypatch.setattr(chat_reply, "answer", fake_chat)
    headers = {"X-Anonymous-Id": "anon-1"}
    conv = _create(client)
    body = client.post(
        f"/v1/conversations/{conv['id']}/chat",
        json={"question": "能预测股票吗？"},
        headers=headers,
    ).json()
    detail = client.get(f"/v1/runs/{body['run_id']}", headers=headers).json()
    assert detail["status"] == "succeeded"
    assert detail["can_answer"] is True
    assert detail["tool_calls"] == []
    assert "古籍里没有找到直接对应的段落" in detail["answer"]
    assert "一般常识" in detail["answer"]


def test_failed_run_is_recorded(client, monkeypatch):
    import requests

    def boom(*args, **kwargs):
        raise requests.HTTPError("upstream 500")

    monkeypatch.setattr(api_conversations.rag, "answer", boom)
    headers = {"X-Anonymous-Id": "anon-1"}
    conv = _create(client)
    r = client.post(
        f"/v1/conversations/{conv['id']}/chat",
        json={"question": "q"},
        headers=headers,
    )
    assert r.status_code == 502

    runs = client.get(
        f"/v1/conversations/{conv['id']}/runs", headers=headers
    ).json()
    assert len(runs) == 1
    assert runs[0]["status"] == "failed"
    assert "上游" in runs[0]["error"]


def test_run_is_isolated_by_anonymous_id(client, monkeypatch):
    def fake_answer(question, top_k=5, mode="rrf", api_key=None, history=None,
                    memories=None, chart=None, tier="auto", chart_records=None):
        return _rag_result()

    monkeypatch.setattr(api_conversations.rag, "answer", fake_answer)
    conv = _create(client, anon="alice")
    body = client.post(
        f"/v1/conversations/{conv['id']}/chat",
        json={"question": "q"},
        headers={"X-Anonymous-Id": "alice"},
    ).json()

    assert client.get(
        f"/v1/runs/{body['run_id']}", headers={"X-Anonymous-Id": "bob"}
    ).status_code == 404


def test_memory_endpoints_and_chat_injection(client, monkeypatch):
    seen = []

    def fake_answer(question, top_k=5, mode="rrf", api_key=None, history=None,
                    memories=None, chart=None, tier="auto", chart_records=None):
        seen.append(memories)
        return _rag_result()

    def fake_remember(session, user_id, conversation_id, question, answer,
                      api_key=None, counter=None):
        return [repo.upsert_memory(
            session, user_id, "preference", "preferred_book", "《三命通会》",
            source_conversation_id=conversation_id,
        )]

    monkeypatch.setattr(api_conversations.rag, "answer", fake_answer)
    monkeypatch.setattr(api_conversations.memory, "remember_from_turn", fake_remember)

    headers = {"X-Anonymous-Id": "anon-1"}
    conv = _create(client)
    first = client.post(
        f"/v1/conversations/{conv['id']}/chat",
        json={"question": "记住：以后优先查三命通会"},
        headers=headers,
    )
    assert first.status_code == 200, first.text
    assert first.json()["memories_written"] == 1
    assert first.json()["memories_used"] == 0
    assert seen[0] == []

    listed = client.get("/v1/memories", headers=headers).json()
    assert len(listed) == 1 and listed[0]["key"] == "preferred_book"

    second = client.post(
        f"/v1/conversations/{conv['id']}/chat",
        json={"question": "那它和阳刃一样吗？"},
        headers=headers,
    )
    assert second.status_code == 200, second.text
    assert len(seen[1]) == 1 and seen[1][0].key == "preferred_book"
    assert second.json()["memories_used"] == 1

    # 另一个匿名用户看不到、也删不掉
    assert client.get("/v1/memories", headers={"X-Anonymous-Id": "anon-2"}).json() == []
    assert client.delete(
        "/v1/memories/%d" % listed[0]["id"], headers={"X-Anonymous-Id": "anon-2"}
    ).status_code == 404

    assert client.delete(
        "/v1/memories/%d" % listed[0]["id"], headers=headers
    ).status_code == 204
    assert client.get("/v1/memories", headers=headers).json() == []


def test_memory_overwrite_requires_confirmation(client, monkeypatch):
    """覆盖已有值不会直接生效：接口返回 pending，用户确认后才变成答案依据。"""
    values = ["《三命通会》", "《穷通宝鉴》"]

    def fake_remember(session, user_id, conversation_id, question, answer,
                      api_key=None, counter=None):
        return [repo.upsert_memory(
            session, user_id, "preference", "preferred_book", values.pop(0),
            source_conversation_id=conversation_id,
        )]

    def fake_answer(question, top_k=5, mode="rrf", api_key=None, history=None,
                    memories=None, chart=None, tier="auto", chart_records=None):
        return _rag_result()

    monkeypatch.setattr(api_conversations.memory, "remember_from_turn", fake_remember)
    monkeypatch.setattr(api_conversations.rag, "answer", fake_answer)

    headers = {"X-Anonymous-Id": "anon-pending"}
    conv = _create(client, anon="anon-pending")
    for _ in range(2):
        r = client.post(
            f"/v1/conversations/{conv['id']}/chat",
            json={"question": "记住：以后优先查这本书"},
            headers=headers,
        )
        assert r.status_code == 200, r.text
    assert r.json()["memories_pending"] == 1

    listed = client.get("/v1/memories", headers=headers).json()
    assert len(listed) == 1
    memory = listed[0]
    assert memory["value"] == "《三命通会》"
    assert memory["pending_value"] == "《穷通宝鉴》"
    assert memory["status"] == "pending"

    # 页面拿的是旧版本（version=1）：确认请求必须被拒，而不是硬写
    stale = client.post(
        f"/v1/memories/{memory['id']}/confirm",
        json={"version": 1},
        headers=headers,
    )
    assert stale.status_code == 409
    assert stale.json()["detail"]["current"]["pending_value"] == "《穷通宝鉴》"

    confirmed = client.post(
        f"/v1/memories/{memory['id']}/confirm",
        json={"version": memory["version"]},
        headers=headers,
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["value"] == "《穷通宝鉴》"
    assert confirmed.json()["status"] == "active"
    assert confirmed.json()["pending_value"] is None

    # 没有待确认项时，忽略是幂等的
    rejected = client.post(
        f"/v1/memories/{memory['id']}/reject", json={}, headers=headers
    )
    assert rejected.status_code == 200
    assert rejected.json()["value"] == "《穷通宝鉴》"


def _parse_sse(text):
    """把 SSE 文本拆成 [(event, data)]，忽略心跳注释行。"""
    import json as _json

    frames = []
    for block in text.split("\n\n"):
        event, data = None, None
        for line in block.splitlines():
            if line.startswith("event: "):
                event = line[7:].strip()
            elif line.startswith("data: "):
                data = _json.loads(line[6:])
        if event:
            frames.append((event, data))
    return frames


def test_chat_stream_persists_turn_and_returns_ids(client, monkeypatch):
    async def fake_stream(question, top_k=5, api_key=None, history=None, memories=None,
                          on_delta=None, on_step=None, client=None, chart=None, tier="auto",
                          chart_records=None):
        on_delta("测试")
        on_delta("回答")
        return dict(_rag_result(), usage={"total_tokens": 7})

    monkeypatch.setattr(api_conversations.rag, "answer_stream", fake_stream)
    conv = _create(client)
    headers = {"X-Anonymous-Id": "anon-1"}

    with client.stream(
        "POST", f"/v1/conversations/{conv['id']}/chat/stream",
        json={"question": "羊刃分几种？"}, headers=headers,
    ) as r:
        assert r.status_code == 200
        frames = _parse_sse("".join(r.iter_text()))

    assert [f[0] for f in frames] == ["delta", "delta", "done"]
    done = frames[-1][1]
    assert done["conversation_id"] == conv["id"]
    assert done["answer"] == "测试回答 [1]"
    assert done["user_message_id"] > 0
    assert done["run_id"]

    detail = client.get(f"/v1/conversations/{conv['id']}", headers=headers).json()
    assert detail["message_count"] == 2
    assert detail["messages"][1]["content"] == "测试回答 [1]"


def test_chat_stream_marks_run_failed_on_error(client, monkeypatch):
    async def boom(**kwargs):
        raise RuntimeError("上游炸了")

    monkeypatch.setattr(api_conversations.rag, "answer_stream", boom)
    conv = _create(client)
    headers = {"X-Anonymous-Id": "anon-1"}

    with client.stream(
        "POST", f"/v1/conversations/{conv['id']}/chat/stream",
        json={"question": "q"}, headers=headers,
    ) as r:
        frames = _parse_sse("".join(r.iter_text()))

    assert [f[0] for f in frames] == ["error"]
    assert frames[0][1]["conversation_id"] == conv["id"]

    runs = client.get(
        f"/v1/conversations/{conv['id']}/runs", headers=headers
    ).json()
    assert runs[0]["status"] == "failed"

    detail = client.get(f"/v1/conversations/{conv['id']}", headers=headers).json()
    assert detail["messages"] == []


def test_conversation_detail_keeps_citations_after_reload(client, monkeypatch):
    def fake_answer(question, top_k=5, mode="rrf", api_key=None, history=None,
                    memories=None, chart=None, tier="auto", chart_records=None):
        return _rag_result()

    monkeypatch.setattr(api_conversations.rag, "answer", fake_answer)
    conv = _create(client)
    headers = {"X-Anonymous-Id": "anon-1"}
    client.post(f"/v1/conversations/{conv['id']}/chat",
                json={"question": "什么是羊刃？"}, headers=headers)

    detail = client.get(f"/v1/conversations/{conv['id']}", headers=headers).json()
    assert len(detail["runs"]) == 1
    run = detail["runs"][0]
    assert run["citations_chunk_ids"] == [1]
    assert run["question"] == "什么是羊刃？"
    assert run["mode"] == "rag"


# ---------- task=read：整体解读走会话，同一套渲染 / 落库 / 追问 ----------

# normalize 认识的完整八字盘（与 test_chart_context.CHART 同源）。
CHART = {
    "kind": "bazi",
    "sizhu": {"年柱": "乙亥", "月柱": "甲申", "日柱": "甲子", "时柱": "辛未"},
    "day_master": "甲木",
    "canggan": {"年柱": ["壬", "甲"], "月柱": ["庚", "壬", "戊"]},
    "shishen_gan": {"年柱": "劫财", "月柱": "比肩", "日柱": "日主", "时柱": "正官"},
    "shishen_zhi": {"年柱": ["偏印"], "月柱": ["七杀"], "日柱": ["正印"], "时柱": ["正财"]},
    "nayin": {"年柱": "山头火", "月柱": "泉中水", "日柱": "海中金", "时柱": "路旁土"},
    "wuxing": {"木": 3, "火": 0, "土": 2, "金": 2, "水": 1},
    "wuxing_missing": ["火"],
    "qiyun": {"years": 3, "months": 2, "days": 1, "forward": True},
    "dayun": [{"start_year": 1998, "start_age": 4, "ganzhi": "乙酉"}],
    "current_dayun": {"start_year": 2018, "start_age": 24, "ganzhi": "丁亥"},
}


def _read_result():
    return {
        "kind": "read",
        "task": "read",
        "mode": "rag",
        "answer": "日主甲木，盘里缺火。\n\n## 性格\n\n甲木喜疏泄 [1]。",
        "can_answer": True,
        "refusal_reason": None,
        "citations": [],
        "citations_chunk_ids": [101],
        "citation_map": [{"marker": 1, "chunk_id": 101}],
        "invalid_citations": [],
        "invalid_output": False,
        "retrieved_chunk_ids": [101],
        "llm_calls": 1,
        "chart_digest": "八字 · 四柱 乙亥 甲申 甲子 辛未 · 日主甲木 · 缺火 · 当前大运丁亥",
        "sections": [{"title": "性格", "content": "甲木喜疏泄 [1]。"}],
        "disclaimer": "仅供文化参考。",
        "parse_error": False,
        "followups": [{"text": "日主甲木的性格底色怎么理解？", "why": "chart:day_master"}],
    }


def test_chat_read_task_goes_through_orchestrator(client, monkeypatch):
    from types import SimpleNamespace

    seen = []

    def fake_read(ctx, api_key=None, top_k=5):
        seen.append(ctx)
        return _read_result()

    def boom(*args, **kwargs):
        raise AssertionError("task=read 不应走 rag.answer")

    monkeypatch.setattr(api_conversations.orchestrator, "read", fake_read)
    monkeypatch.setattr(api_conversations.rag, "answer", boom)
    # 记忆要装进上下文：解读按用户身份个性化，而不是一张裸盘。
    monkeypatch.setattr(
        api_conversations.repo, "list_memories",
        lambda session, user_id: [SimpleNamespace(
            kind="fact", key="job", value="正在准备求职面试")],
    )

    headers = {"X-Anonymous-Id": "anon-read"}
    conv = _create(client, anon="anon-read")
    r = client.post(
        f"/v1/conversations/{conv['id']}/chat",
        json={"question": "整体解读", "task": "read", "chart": CHART},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["task"] == "read"
    assert body["mode"] == "rag"      # Run.mode 仍是三种之一
    assert body["answer"].startswith("日主甲木")
    assert body["chart_digest"].startswith("八字")
    assert body["followups"][0]["why"] == "chart:day_master"

    ctx = seen[0]
    assert ctx.task == "read"
    assert ctx.chart["kind"] == "bazi"
    assert ctx.question is None       # 整体解读以盘面为主题
    assert ctx.memories[0].value == "正在准备求职面试"

    # 落库的 run 仍是 rag；消息照常成对保存
    run = client.get(f"/v1/runs/{body['run_id']}", headers=headers).json()
    assert run["mode"] == "rag"
    detail = client.get(f"/v1/conversations/{conv['id']}", headers=headers).json()
    assert detail["message_count"] == 2
    assert detail["messages"][1]["content"].startswith("日主甲木")


def test_chat_read_without_chart_is_rejected_before_run(client):
    headers = {"X-Anonymous-Id": "anon-read"}
    conv = _create(client, anon="anon-read")
    r = client.post(
        f"/v1/conversations/{conv['id']}/chat",
        json={"question": "整体解读", "task": "read"},
        headers=headers,
    )
    assert r.status_code == 400
    # 缺盘在开跑前就拒：不落一条注定失败的 run
    assert client.get(
        f"/v1/conversations/{conv['id']}/runs", headers=headers
    ).json() == []
    # 也不产生空回答消息
    assert client.get(
        f"/v1/conversations/{conv['id']}", headers=headers
    ).json()["messages"] == []


def test_chat_read_stream_returns_single_delta_and_read_turn(client, monkeypatch):
    def fake_read(ctx, api_key=None, top_k=5):
        return _read_result()

    monkeypatch.setattr(api_conversations.orchestrator, "read", fake_read)
    headers = {"X-Anonymous-Id": "anon-read"}
    conv = _create(client, anon="anon-read")

    with client.stream(
        "POST", f"/v1/conversations/{conv['id']}/chat/stream",
        json={"question": "整体解读", "task": "read", "chart": CHART},
        headers=headers,
    ) as r:
        assert r.status_code == 200
        frames = _parse_sse("".join(r.iter_text()))

    assert [f[0] for f in frames] == ["delta", "done"]
    assert frames[0][1]["text"].startswith("日主甲木")
    done = frames[-1][1]
    assert done["task"] == "read"
    assert done["mode"] == "rag"
    assert done["followups"][0]["why"] == "chart:day_master"

    detail = client.get(f"/v1/conversations/{conv['id']}", headers=headers).json()
    assert detail["message_count"] == 2


# ---------- 看盘记录喂回上下文：第二次解读认得「上次那张盘」 ----------

def test_read_reuses_previously_saved_chart_records(client, monkeypatch):
    seen = []

    def fake_read(ctx, api_key=None, top_k=5):
        seen.append(ctx)
        return _read_result()

    monkeypatch.setattr(api_conversations.orchestrator, "read", fake_read)
    headers = {"X-Anonymous-Id": "anon-rec"}
    conv = _create(client, anon="anon-rec")
    payload = {"question": "整体解读", "task": "read", "chart": CHART}

    first = client.post(
        f"/v1/conversations/{conv['id']}/chat", json=payload, headers=headers,
    )
    assert first.status_code == 200, first.text
    assert seen[0].chart_records == []          # 第一轮之前什么都没看过

    second = client.post(
        f"/v1/conversations/{conv['id']}/chat", json=payload, headers=headers,
    )
    assert second.status_code == 200, second.text
    assert [r.chart_digest for r in seen[1].chart_records] == [
        _read_result()["chart_digest"]
    ]

    # 同一会话同一张盘只落一条
    records = client.get("/v1/chart-records", headers=headers).json()
    assert len(records) == 1
    assert records[0]["conversation_id"] == conv["id"]


def test_ask_with_chart_also_remembers_the_chart(client, monkeypatch):
    """追问带着盘（task=ask）也要认这张盘：记忆是全局的，不只解读时生效。"""
    monkeypatch.setattr(api_conversations.rag, "answer",
                        lambda *a, **kw: _rag_result())
    headers = {"X-Anonymous-Id": "anon-ask"}
    conv = _create(client, anon="anon-ask")

    r = client.post(
        f"/v1/conversations/{conv['id']}/chat",
        json={"question": "日主甲木适合什么方向？", "chart": CHART},
        headers=headers,
    )
    assert r.status_code == 200, r.text

    records = client.get("/v1/chart-records", headers=headers).json()
    assert len(records) == 1
    assert records[0]["chart_digest"].startswith("八字")
