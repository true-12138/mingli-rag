# -*- coding: utf-8 -*-
"""看盘记录：只存「参数 + 摘要」，只回摘要，随会话一起删。

用户 B 点拍板的合规边界，这里逐条钉死：
1. 落库的只有重算参数与一行摘要，整盘、出生时刻之外的展示字段都不进库；
2. 接口只回摘要，不回参数——页面上不需要再多一份出生信息；
3. 删会话 = 删这些记录；删除只能删自己的。
"""
import sys
from pathlib import Path

import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import api
import api_conversations
from db import repo
from db.base import Base, get_session, make_engine


# ---------- 仓储层 ----------

@pytest.fixture()
def dbsession():
    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)
    TestingSession = sessionmaker(bind=engine, expire_on_commit=False)
    with TestingSession() as session:
        yield session
    Base.metadata.drop_all(engine)


def test_save_list_delete_roundtrip(dbsession):
    user = repo.get_or_create_user(dbsession, "u1")
    conv = repo.create_conversation(dbsession, user, "会话")
    record = repo.save_chart_record(
        dbsession, user, conv, "bazi",
        {"year": 1995, "gender": "male"}, "八字 · 四柱 甲子",
    )
    assert record.id

    rows = repo.list_chart_records(dbsession, user.id)
    assert [r.chart_digest for r in rows] == ["八字 · 四柱 甲子"]
    assert repo.delete_chart_record(dbsession, user.id, record.id) is True
    assert repo.list_chart_records(dbsession, user.id) == []


def test_same_chart_is_not_saved_twice_in_one_conversation(dbsession):
    user = repo.get_or_create_user(dbsession, "u1")
    conv = repo.create_conversation(dbsession, user, "会话")
    first = repo.save_chart_record(
        dbsession, user, conv, "bazi", {"year": 1995}, "八字 · 四柱 甲子",
    )
    again = repo.save_chart_record(
        dbsession, user, conv, "bazi", {"year": 1995}, "八字 · 四柱 甲子",
    )
    assert again.id == first.id
    assert len(repo.list_chart_records(dbsession, user.id)) == 1


def test_records_are_scoped_to_owner(dbsession):
    owner = repo.get_or_create_user(dbsession, "owner")
    other = repo.get_or_create_user(dbsession, "other")
    record = repo.save_chart_record(
        dbsession, owner, None, "tarot", {"seed": 1}, "塔罗 · 愚者 正位",
    )
    assert repo.list_chart_records(dbsession, other.id) == []
    assert repo.delete_chart_record(dbsession, other.id, record.id) is False
    assert len(repo.list_chart_records(dbsession, owner.id)) == 1


def test_deleting_conversation_cascades_records(dbsession):
    user = repo.get_or_create_user(dbsession, "u1")
    conv = repo.create_conversation(dbsession, user, "会话")
    repo.save_chart_record(dbsession, user, conv, "bazi", {}, "八字 · 四柱 甲子")
    repo.delete_conversation(dbsession, conv)
    assert repo.list_chart_records(dbsession, user.id) == []


def test_invalid_kind_or_empty_digest_is_not_saved(dbsession):
    user = repo.get_or_create_user(dbsession, "u1")
    assert repo.save_chart_record(dbsession, user, None, "ziwei", {}, "紫微盘") is None
    assert repo.save_chart_record(dbsession, user, None, "bazi", {}, "   ") is None
    assert repo.list_chart_records(dbsession, user.id) == []


# ---------- 接口层 ----------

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
    "input": {
        "year": 1995, "month": 8, "day": 20, "hour": 14, "minute": 30,
        "gender": "male", "solar": "1995-08-20 14:30", "lunar": "七月廿五",
    },
}

READ = {
    "kind": "read",
    "task": "read",
    "mode": "rag",
    "answer": "日主甲木，盘里缺火。",
    "can_answer": True,
    "refusal_reason": None,
    "citations": [],
    "citations_chunk_ids": [],
    "citation_map": [],
    "invalid_citations": [],
    "invalid_output": False,
    "retrieved_chunk_ids": [],
    "llm_calls": 1,
    "chart_digest": "八字 · 四柱 乙亥 甲申 甲子 辛未 · 日主甲木 · 缺火",
    "sections": [],
    "disclaimer": "",
    "parse_error": False,
    "followups": [],
}


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.delenv("MINGLI_API_TOKEN", raising=False)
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


def _read_once(client, anon="anon-r", chart=None):
    conv = client.post(
        "/v1/conversations", json={}, headers={"X-Anonymous-Id": anon},
    ).json()
    r = client.post(
        f"/v1/conversations/{conv['id']}/chat",
        json={"question": "整体解读", "task": "read", "chart": chart or CHART},
        headers={"X-Anonymous-Id": anon},
    )
    assert r.status_code == 200, r.text
    return conv, r.json()


def test_read_persists_record_with_params_but_api_returns_only_digest(client, monkeypatch):
    monkeypatch.setattr(api_conversations.orchestrator, "read",
                        lambda ctx, **kw: dict(READ))
    headers = {"X-Anonymous-Id": "anon-r"}
    _read_once(client)

    r = client.get("/v1/chart-records", headers=headers)
    assert r.status_code == 200, r.text
    rows = r.json()
    assert len(rows) == 1
    row = rows[0]
    assert row["kind"] == "bazi"
    assert row["chart_digest"].startswith("八字")
    # 接口只回摘要与元信息：没有 params，也没有出生日期
    assert set(row) == {"id", "kind", "chart_digest", "conversation_id", "created_at"}
    assert "1995" not in r.text and "solar" not in r.text


def test_saved_params_are_whitelisted_and_never_include_display_fields(client, monkeypatch):
    from sqlalchemy import select

    from db.models import ChartRecord

    monkeypatch.setattr(api_conversations.orchestrator, "read",
                        lambda ctx, **kw: dict(READ))
    _read_once(client)

    # 接口不返回 params，就从同一个内存库直接读这一行核对落库内容。
    gen = api.app.dependency_overrides[get_session]()
    session = next(gen)
    try:
        record = session.scalar(select(ChartRecord))
        assert record is not None
        assert json.loads(record.params_json) == {
            "year": 1995, "month": 8, "day": 20, "hour": 14, "minute": 30,
            "gender": "male",
        }
        # 展示字段（solar/lunar）不进库
        assert "solar" not in record.params_json
        assert "lunar" not in record.params_json
    finally:
        gen.close()


def test_records_are_isolated_by_anonymous_id(client, monkeypatch):
    monkeypatch.setattr(api_conversations.orchestrator, "read",
                        lambda ctx, **kw: dict(READ))
    _read_once(client, anon="anon-a")
    assert client.get(
        "/v1/chart-records", headers={"X-Anonymous-Id": "anon-b"}
    ).json() == []


def test_delete_chart_record_is_owner_only(client, monkeypatch):
    monkeypatch.setattr(api_conversations.orchestrator, "read",
                        lambda ctx, **kw: dict(READ))
    _read_once(client, anon="anon-a")
    record_id = client.get(
        "/v1/chart-records", headers={"X-Anonymous-Id": "anon-a"}
    ).json()[0]["id"]

    # 别人删不动，也看不出它存在
    assert client.delete(
        f"/v1/chart-records/{record_id}", headers={"X-Anonymous-Id": "anon-b"}
    ).status_code == 404
    # 自己删得掉；再删返回 404
    assert client.delete(
        f"/v1/chart-records/{record_id}", headers={"X-Anonymous-Id": "anon-a"}
    ).status_code == 204
    assert client.get(
        "/v1/chart-records", headers={"X-Anonymous-Id": "anon-a"}
    ).json() == []
    assert client.delete(
        f"/v1/chart-records/{record_id}", headers={"X-Anonymous-Id": "anon-a"}
    ).status_code == 404


def test_deleting_conversation_removes_its_chart_records(client, monkeypatch):
    monkeypatch.setattr(api_conversations.orchestrator, "read",
                        lambda ctx, **kw: dict(READ))
    conv, _ = _read_once(client, anon="anon-a")
    headers = {"X-Anonymous-Id": "anon-a"}
    assert len(client.get("/v1/chart-records", headers=headers).json()) == 1

    assert client.delete(
        f"/v1/conversations/{conv['id']}", headers=headers
    ).status_code == 204
    # 一键删除会话 = 连看盘记录一起走
    assert client.get("/v1/chart-records", headers=headers).json() == []


def test_same_chart_in_same_conversation_is_recorded_once(client, monkeypatch):
    monkeypatch.setattr(api_conversations.orchestrator, "read",
                        lambda ctx, **kw: dict(READ))
    conv, _ = _read_once(client, anon="anon-a")
    headers = {"X-Anonymous-Id": "anon-a"}
    r = client.post(
        f"/v1/conversations/{conv['id']}/chat",
        json={"question": "整体解读", "task": "read", "chart": CHART},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    assert len(client.get("/v1/chart-records", headers=headers).json()) == 1
