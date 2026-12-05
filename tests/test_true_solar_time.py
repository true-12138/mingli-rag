# -*- coding: utf-8 -*-
"""真太阳时校正：出生地钟表时 → 当地日影时。

古人按当地日影定时辰，东八区统一用 120°E 的钟表时，北京（116.4°E）
就差约 15 分钟；再叠加 ±16 分钟的均时差。13:05 这种贴着时辰边界出生的盘，
校正后会直接换时柱——所以这一步不是展示用的小数点，是排盘的一部分。
"""
import sys
from datetime import datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import api_fortune  # noqa: E402
from fortune import places  # noqa: E402
from fortune.bazi import (  # noqa: E402
    equation_of_time, format_bazi, paipan, solar_offset_minutes, true_solar_time,
)

BAZI = {
    "year": 1995, "month": 8, "day": 20,
    "hour": 13, "minute": 5, "gender": "male",
}


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.delenv("MINGLI_API_TOKEN", raising=False)
    app = FastAPI()
    app.include_router(api_fortune.router)
    return TestClient(app)


# ---------- 计算本身 ----------


def test_equation_of_time_matches_published_extremes():
    """均时差全年极值：11 月初约 +16 分，2 月中旬约 -14 分。"""
    assert 15.0 <= equation_of_time(datetime(2024, 11, 3, 12)) <= 17.0
    assert -15.5 <= equation_of_time(datetime(2024, 2, 11, 12)) <= -13.0


def test_offset_is_longitude_term_plus_equation_of_time():
    dt = datetime(1995, 8, 20, 13, 5)
    longitude_term = (116.40 - 120.0) * 4.0
    assert solar_offset_minutes(dt, 116.40) == pytest.approx(
        longitude_term + equation_of_time(dt)
    )
    # 北京比东八区中央经线早约 14 分钟，再叠 8 月的 -3 分钟均时差
    assert -19.0 <= solar_offset_minutes(dt, 116.40) <= -15.0


def test_correction_can_move_the_hour_pillar():
    clock = paipan(1995, 8, 20, 13, 5, "male")
    beijing = paipan(1995, 8, 20, 13, 5, "male", city="北京")
    st = beijing["solar_time"]
    assert st["applied"] is True
    assert st["city"] == "北京"

    true_dt, _, _ = true_solar_time(datetime(1995, 8, 20, 13, 5), 116.40)
    assert st["true_solar"] == true_dt.strftime("%Y-%m-%d %H:%M")
    # 13:05 钟表时落在未时，校正后回到午时：时柱必须跟着变
    assert beijing["sizhu"]["时柱"] != clock["sizhu"]["时柱"]
    reference = paipan(
        true_dt.year, true_dt.month, true_dt.day,
        true_dt.hour, true_dt.minute, "male",
    )
    assert beijing["sizhu"] == reference["sizhu"]
    assert beijing["day_master"] == clock["day_master"]


def test_correction_crossing_midnight_moves_to_previous_day():
    chart = paipan(1995, 8, 20, 0, 5, "male", lon=116.40)
    assert chart["solar_time"]["true_solar"].startswith("1995-08-19")
    true_dt, _, _ = true_solar_time(datetime(1995, 8, 20, 0, 5), 116.40)
    reference = paipan(
        true_dt.year, true_dt.month, true_dt.day,
        true_dt.hour, true_dt.minute, "male",
    )
    assert chart["sizhu"] == reference["sizhu"]


def test_without_birthplace_nothing_changes():
    a = paipan(1995, 8, 20, 14, 30, "male")
    b = paipan(1995, 8, 20, 14, 30, "male", lon=None, city=None)
    assert a["sizhu"] == b["sizhu"]
    assert a["solar_time"]["applied"] is False
    assert "真太阳时" not in a["text"]


def test_unknown_city_is_not_silently_beijing():
    chart = paipan(1995, 8, 20, 14, 30, "male", city="不存在的城市")
    assert chart["solar_time"]["applied"] is False


def test_city_lookup_normalizes_suffix():
    assert places.lookup("杭州市") == places.lookup("杭州")
    assert places.lookup(None) is None
    assert places.lookup("") is None


def test_text_shows_clock_time_and_true_solar_time():
    text = format_bazi(paipan(1995, 8, 20, 13, 5, "male", city="北京"))
    assert "真太阳时" in text
    assert "116.40" in text
    assert "13:05" in text
    assert "钟表时" in text


# ---------- 接口 ----------


def test_api_applies_true_solar_time_when_city_given(client):
    r = client.post("/v1/fortune/bazi", json={**BAZI, "city": "北京"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["solar_time"]["applied"] is True
    assert body["solar_time"]["city"] == "北京"
    assert body["input"]["city"] == "北京"


def test_api_stays_on_clock_time_without_birthplace(client):
    r = client.post("/v1/fortune/bazi", json=BAZI)
    assert r.status_code == 200, r.text
    assert r.json()["solar_time"]["applied"] is False


def test_intake_accepts_city_for_bazi(client):
    r = client.post("/v1/fortune/intake", json={
        "kind": "bazi", "params": {**BAZI, "city": "杭州"},
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "ready"
    assert body["params"]["city"] == "杭州"
    assert body["chart"]["solar_time"]["applied"] is True
