# -*- coding: utf-8 -*-
"""拍照质量检查（糊/暗/过曝/手掌张开度）单元测试，不调模型、不联网。"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import vision


def _checker(value_a, value_b):
    import numpy as np

    img = np.zeros((600, 600, 3), dtype=np.uint8)
    for y in range(0, 600, 8):
        for x in range(0, 600, 8):
            img[y:y + 8, x:x + 8] = value_a if ((x // 8 + y // 8) % 2 == 0) else value_b
    return img


def test_sharp_normal_image_passes_and_reports_metrics():
    metrics = vision._image_quality(_checker(120, 170))
    assert metrics["laplacian_var"] > vision.BLUR_VAR_MIN
    assert vision.DARK_MEAN_MIN <= metrics["brightness"] <= vision.BRIGHT_MEAN_MAX


def test_dark_image_rejected_with_reshoot_message():
    with pytest.raises(vision.VisionError) as exc:
        vision._image_quality(_checker(5, 15))
    assert "太暗" in str(exc.value)


def test_overexposed_image_rejected():
    with pytest.raises(vision.VisionError) as exc:
        vision._image_quality(_checker(245, 255))
    assert "过曝" in str(exc.value)


def test_blurry_image_rejected():
    import cv2

    sharp = _checker(120, 170)
    blurred = cv2.GaussianBlur(sharp, (31, 31), 0)
    with pytest.raises(vision.VisionError) as exc:
        vision._image_quality(blurred)
    assert "模糊" in str(exc.value)


def _hand(tip_y, scale=1.0):
    pts = [(0.0, 100.0)] * 21
    pts[0] = (50.0, 100.0)
    pts[9] = (50.0, 100.0 - 50.0 * scale)
    pts[5] = (30.0, 45.0)
    pts[17] = (70.0, 45.0)
    for mcp, tip, x in ((5, 8, 30.0), (9, 12, 45.0), (13, 16, 58.0), (17, 20, 72.0)):
        pts[mcp] = (x, 45.0)
        pts[tip] = (x, tip_y)
    return pts


def test_open_hand_openness_above_threshold():
    pts = _hand(tip_y=0.0)
    assert vision._hand_openness(pts) >= vision.PALM_OPEN_MIN


def test_fist_openness_below_threshold():
    pts = _hand(tip_y=55.0)
    assert vision._hand_openness(pts) < vision.PALM_OPEN_MIN


def test_analyze_rejects_bad_image_before_detector():
    import cv2

    ok, buf = cv2.imencode(".jpg", _checker(5, 15))
    assert ok
    with pytest.raises(vision.VisionError) as exc:
        vision.analyze(buf.tobytes(), "palm")
    assert "太暗" in str(exc.value)
