# -*- coding: utf-8 -*-
"""八字排盘。

干支、节气、大运这些是**历法计算**，交给 lunar_python（6tail 那套算法）做，
不自己实现——自己写节气误差一天，整个盘就全错了。

这里负责的是：调用 + 整理成统一结构 + 拼一段人能读的文字。
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta

from lunar_python import Solar

from . import places

# 天干地支 → 五行。统计"命里缺什么"用，只数八个字，不数藏干。
_GAN_WUXING = {
    "甲": "木", "乙": "木", "丙": "火", "丁": "火", "戊": "土",
    "己": "土", "庚": "金", "辛": "金", "壬": "水", "癸": "水",
}
_ZHI_WUXING = {
    "寅": "木", "卯": "木", "巳": "火", "午": "火",
    "申": "金", "酉": "金", "亥": "水", "子": "水",
    "辰": "土", "戌": "土", "丑": "土", "未": "土",
}

PILLAR_NAMES = ("年柱", "月柱", "日柱", "时柱")


def equation_of_time(dt):
    """均时差（分钟）：真太阳时 = 平太阳时 + 均时差。

    用 NOAA 的简化公式（B = 2π(N−81)/364），全年误差在一分钟以内，
    排盘只需要判断时辰，这个精度足够。
    """
    b = 2.0 * math.pi * (dt.timetuple().tm_yday - 81) / 364.0
    return 9.87 * math.sin(2.0 * b) - 7.53 * math.cos(b) - 1.5 * math.sin(b)


def solar_offset_minutes(dt, lon, tz=8.0):
    """钟表时 → 真太阳时的总修正（分钟），正数表示真太阳时更晚。

    - 经度项：每偏离时区中央经线 1° 差 4 分钟。东经为正，北京（116.4°E）
      在东八区中央经线 120°E 以西，得到负值，真太阳时比钟表时早。
    - 均时差：地球轨道偏心和黄赤交角造成，约 ±16 分钟，按日期算。
    """
    return (float(lon) - 15.0 * float(tz)) * 4.0 + equation_of_time(dt)


def true_solar_time(dt, lon, tz=8.0):
    """把当地钟表时换成真太阳时。返回 (修正后的 datetime, 总修正, 均时差)。"""
    eot = equation_of_time(dt)
    total = solar_offset_minutes(dt, lon, tz)
    return dt + timedelta(minutes=total), total, eot


def _wuxing_count(sizhu):
    """四柱八个字的五行分布。"""
    counts = {"木": 0, "火": 0, "土": 0, "金": 0, "水": 0}
    for ganzhi in sizhu:
        if len(ganzhi) != 2:
            continue
        gan, zhi = ganzhi[0], ganzhi[1]
        if gan in _GAN_WUXING:
            counts[_GAN_WUXING[gan]] += 1
        if zhi in _ZHI_WUXING:
            counts[_ZHI_WUXING[zhi]] += 1
    return counts


def paipan(year, month, day, hour=0, minute=0, gender="male", *,
           lon=None, tz=8.0, city=None):
    """排八字盘。

    Args:
        year/month/day/hour/minute: 出生地**当地**钟表时间（不是 UTC）。
        gender: "male" / "female"，只影响大运顺逆和起运岁数。
        lon/tz/city: 出生地经度、时区、城市名。给了 lon 或能查到的 city 才做真太阳时校正——
            古人按当地日影定时辰，钟表时在东八区西部能差出近一小时，足以跨时辰。
            两者都没有时按钟表时排，行为和以前一致。

    Returns:
        dict，字段见下方 out 的构造。算不出来会抛 ValueError。
    """
    gender = (gender or "male").lower()
    if gender not in ("male", "female"):
        raise ValueError("gender 只能是 male 或 female")
    try:
        # lunar_python 会把 2 月 30 日静默地顺延，所以先自己验一遍
        clock = datetime(int(year), int(month), int(day), int(hour), int(minute))
    except (TypeError, ValueError) as exc:
        raise ValueError("出生时间不合法：%s" % exc)

    chart_time = clock
    tz_value = tz
    lon_value = None
    solar_time = {
        "applied": False,
        "city": city,
        "lon": None,
        "tz": None,
        "clock": clock.strftime("%Y-%m-%d %H:%M"),
        "true_solar": None,
        "offset_minutes": 0.0,
        "longitude_minutes": 0.0,
        "equation_of_time": 0.0,
    }
    if lon is None and city:
        place = places.lookup(city)
        if place is not None:
            lon = place[1]
    if lon is not None:
        try:
            lon_value = float(lon)
            tz_value = float(tz)
        except (TypeError, ValueError):
            raise ValueError("经度或时区不合法：%s / %s" % (lon, tz))
        if not -180.0 <= lon_value <= 180.0:
            raise ValueError("经度应在 -180 到 180 之间")
        chart_time, total, eot = true_solar_time(clock, lon_value, tz_value)
        solar_time.update({
            "applied": True,
            "lon": round(lon_value, 4),
            "tz": tz_value,
            "true_solar": chart_time.strftime("%Y-%m-%d %H:%M"),
            "offset_minutes": round(total, 1),
            "longitude_minutes": round((lon_value - 15.0 * tz_value) * 4.0, 1),
            "equation_of_time": round(eot, 1),
        })

    try:
        solar = Solar.fromYmdHms(
            chart_time.year, chart_time.month, chart_time.day,
            chart_time.hour, chart_time.minute, 0,
        )
    except Exception as exc:
        raise ValueError("出生时间不合法：%s" % exc)

    lunar = solar.getLunar()
    ec = lunar.getEightChar()

    sizhu = [ec.getYear(), ec.getMonth(), ec.getDay(), ec.getTime()]
    # 数值 1 = 男，0 = 女；这是 lunar_python 的约定
    yun = ec.getYun(1 if gender == "male" else 0)

    dayun = []
    for d in yun.getDaYun():
        ganzhi = d.getGanZhi()
        if not ganzhi:  # 起运前那一段没有干支，跳过
            continue
        dayun.append({
            "start_year": d.getStartYear(),
            "start_age": d.getStartAge(),
            "ganzhi": ganzhi,
        })
        if len(dayun) >= 8:
            break

    now_year = datetime.now().year
    liunian = next(
        (d for d in dayun if d["start_year"] <= now_year < d["start_year"] + 10),
        None,
    )

    out = {
        "kind": "bazi",
        "input": {
            "year": clock.year, "month": clock.month, "day": clock.day,
            "hour": clock.hour, "minute": clock.minute, "gender": gender,
            "lon": solar_time["lon"], "tz": solar_time["tz"], "city": city,
            "solar": clock.strftime("%Y-%m-%d %H:%M"),
            "lunar": lunar.toString(),
        },
        "solar_time": solar_time,
        "sizhu": dict(zip(PILLAR_NAMES, sizhu)),
        "rizhu": ec.getDay(),           # 日柱，命主本身
        "day_master": ec.getDayGan(),   # 日干，所有十神都相对它来定
        "shengxiao": lunar.getYearShengXiao(),
        "canggan": dict(zip(PILLAR_NAMES, [
            ec.getYearHideGan(), ec.getMonthHideGan(), ec.getDayHideGan(), ec.getTimeHideGan(),
        ])),
        "shishen_gan": dict(zip(PILLAR_NAMES, [
            ec.getYearShiShenGan(), ec.getMonthShiShenGan(),
            "日主", ec.getTimeShiShenGan(),
        ])),
        "shishen_zhi": dict(zip(PILLAR_NAMES, [
            ec.getYearShiShenZhi(), ec.getMonthShiShenZhi(),
            ec.getDayShiShenZhi(), ec.getTimeShiShenZhi(),
        ])),
        "nayin": dict(zip(PILLAR_NAMES, [
            ec.getYearNaYin(), ec.getMonthNaYin(), ec.getDayNaYin(), ec.getTimeNaYin(),
        ])),
        "wuxing": _wuxing_count(sizhu),
        "xunkong": dict(zip(PILLAR_NAMES, [
            ec.getYearXunKong(), ec.getMonthXunKong(),
            ec.getDayXunKong(), ec.getTimeXunKong(),
        ])),
        "taiyuan": ec.getTaiYuan(),
        "minggong": ec.getMingGong(),
        "shengong": ec.getShenGong(),
        "qiyun": {
            "years": yun.getStartYear(),
            "months": yun.getStartMonth(),
            "days": yun.getStartDay(),
            "forward": bool(yun.isForward()),
        },
        "dayun": dayun,
        "current_dayun": liunian,
    }

    missing = [k for k, v in out["wuxing"].items() if v == 0]
    out["wuxing_missing"] = missing
    out["text"] = format_bazi(out)
    return out


def format_bazi(chart):
    """把盘压成一段紧凑文本，给模型和界面用。"""
    s = chart["sizhu"]
    st = chart.get("solar_time") or {}
    lines = [
        "公历 %s（%s），%s" % (
            chart["input"]["solar"], chart["input"]["lunar"],
            "男" if chart["input"]["gender"] == "male" else "女",
        ),
    ]
    if st.get("applied"):
        lines.append(
            "真太阳时：钟表时 %s → %s（%s 东经 %.2f°，合计 %+.1f 分＝经度 %+.1f ＋ 均时差 %+.1f）" % (
                st["clock"].split(" ")[-1], st["true_solar"].split(" ")[-1],
                st.get("city") or "出生地", st["lon"],
                st["offset_minutes"], st["longitude_minutes"], st["equation_of_time"],
            )
        )
    lines += [
        "四柱：年 %s ｜ 月 %s ｜ 日 %s ｜ 时 %s" % (s["年柱"], s["月柱"], s["日柱"], s["时柱"]),
        "日主：%s（十神都以它为准）  生肖：%s" % (chart["day_master"], chart["shengxiao"]),
        "藏干：年 %s ｜ 月 %s ｜ 日 %s ｜ 时 %s" % (
            "、".join(chart["canggan"]["年柱"]), "、".join(chart["canggan"]["月柱"]),
            "、".join(chart["canggan"]["日柱"]), "、".join(chart["canggan"]["时柱"]),
        ),
        "十神：年 %s ｜ 月 %s ｜ 时 %s" % (
            chart["shishen_gan"]["年柱"], chart["shishen_gan"]["月柱"], chart["shishen_gan"]["时柱"],
        ),
        "五行：木%d 火%d 土%d 金%d 水%d" % tuple(chart["wuxing"][k] for k in "木火土金水"),
        "纳音：年 %s ｜ 日 %s" % (chart["nayin"]["年柱"], chart["nayin"]["日柱"]),
        "起运：%d 岁 %d 个月，%s" % (
            chart["qiyun"]["years"], chart["qiyun"]["months"],
            "顺排" if chart["qiyun"]["forward"] else "逆排",
        ),
    ]
    if chart["wuxing_missing"]:
        lines.append("五行缺：" + "、".join(chart["wuxing_missing"]))
    if chart["dayun"]:
        lines.append("大运：" + "  ".join(
            "%d岁 %s" % (d["start_age"], d["ganzhi"]) for d in chart["dayun"][:6]
        ))
    if chart["current_dayun"]:
        cur = chart["current_dayun"]
        lines.append("当前大运：%s（%d 岁起）" % (cur["ganzhi"], cur["start_age"]))
    return "\n".join(lines)


if __name__ == "__main__":
    import io
    import sys

    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
    print(format_bazi(paipan(1995, 8, 20, 14, 30, "male")))
