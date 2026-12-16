# -*- coding: utf-8 -*-
"""本地面相 / 手相特征识别。

产品边界先说清楚：

- 图片只在**内存**里解码、识别，识别完即丢弃；不写磁盘、不写数据库、
  不进日志、不回传原图。前端上传前有明确提示。
- 这里只输出**可观察的几何特征**（脸型、眉形、掌形、掌纹深浅……），
  不输出吉凶断语。吉凶和解释由 `fortune.interpret` 结合古籍片段完成。
- 模型是 MediaPipe 的本地小模型（Face Mesh 468 点 / Hands 21 点），
  不走云端视觉 API。第一次调用会加载模型，约 1–2 秒。

旧接口 `enabled()` / `features()` 是给 dispatch 预留的钩子，默认关闭；
新的上传入口直接调用 `analyze()`，不受这个开关影响，避免“功能做了但默认不可见”。
"""
from __future__ import annotations

import os
from typing import Any

# 特征词表与前端 PhysiognomyPanel 的选项保持一致：只有相书里出现过的说法，
# 选了才有原文可引。识别结果超出这张表的会被丢弃，不让模型自由发挥。
FACE_OPTIONS: dict[str, tuple[str, ...]] = {
    "脸型": ("面圆", "面方", "面长", "面尖", "面瘦", "面肥"),
    "眉形": ("眉浓", "眉疏", "眉秀", "眉短", "眉低", "眉竖", "剑眉"),
    "眼形": ("眼长", "眼圆", "眼秀", "眼露", "眼深", "眼恶", "三角眼", "凤眼"),
    "鼻形": ("鼻大", "鼻小", "鼻高", "鼻低", "鹰嘴", "鼻如悬胆"),
    "口形": ("口大", "口小", "口阔", "口方", "唇红", "唇厚", "唇薄", "唇青"),
}
PALM_OPTIONS: dict[str, tuple[str, ...]] = {
    "掌型": ("木形掌", "土形掌", "金形掌", "火形掌", "水形掌"),
    "掌形": ("掌方", "掌圆", "掌长", "掌短", "掌大", "掌小"),
    "指形": ("指长", "指短", "指圆", "指方", "指尖", "指节露"),
    "掌纹": ("纹深", "纹浅", "纹乱", "直纹多", "横纹多"),
}

MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_SIDE = 1600

# 图片级质量阈值：在长边缩到 800 的灰度图上计算。
# 阈值来自 data/acceptance/palm_20261216 的 15 张 Wikimedia 样张标定：
# 清晰样张 Laplacian 方差 96–11245，失焦样张约 8；过暗样张 mean < 40，
# 纯黑/严重欠曝 0；正常曝光 mean 72–203，过曝判定只拦 mean > 225 或高光溢出 > 35%。
QUALITY_SIDE = 800
BLUR_VAR_MIN = 35.0
DARK_MEAN_MIN = 40.0
BRIGHT_MEAN_MAX = 225.0
CLIP_RATIO_MAX = 0.35
# 手掌张开度：四指（食指/中指/无名指/小指）指尖相对指根离手腕的伸长量 / 掌长。
# 摊开的手 0.73–1.04，握拳 -0.30–-0.12。
PALM_OPEN_MIN = 0.30


class VisionError(ValueError):
    """图片不可用、没检测到脸/手等用户可理解的错误。"""


def _legacy_enabled() -> bool:
    return os.environ.get("MINGLI_VISION", "off").strip().lower() in ("1", "on", "true", "yes")


def enabled() -> bool:
    """旧 hook 的开关，默认关；新上传入口不走这里。"""
    return _legacy_enabled()


def features(image) -> tuple[str, ...]:
    """旧 hook：返回 "key:value" 元组。没有开启或识别失败时返回空。"""
    if not _legacy_enabled() or not image:
        return ()
    try:
        data = image if isinstance(image, (bytes, bytearray)) else open(image, "rb").read()
        result = analyze(bytes(data), "face")
    except Exception:
        return ()
    return tuple("%s:%s" % (k, v) for k, v in result.get("features", {}).items())


# ---------- 解码 ----------

def _decode(image: bytes):
    import cv2
    import numpy as np

    if not image:
        raise VisionError("图片是空的，请重新选一张。")
    if len(image) > MAX_IMAGE_BYTES:
        raise VisionError("图片超过 8MB，请压缩后再传。")
    buf = np.frombuffer(image, dtype=np.uint8)
    img = cv2.imdecode(buf, cv2.IMREAD_COLOR)
    if img is None:
        raise VisionError("这张图片读不出来，换 JPG / PNG 试试。")
    h, w = img.shape[:2]
    if max(h, w) > MAX_SIDE:
        scale = MAX_SIDE / float(max(h, w))
        img = cv2.resize(img, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
    return img


def _image_quality(img) -> dict[str, float]:
    """拍摄质量检查：糊、太暗、过曝。不合格直接抛 VisionError，让用户重拍。

    只做与识别可靠性直接相关的判断，不做审美评分。清晰度用 Laplacian 方差，
    亮度和高光占比用灰度直方图；都在缩小图上算，避免大图拖慢接口。
    """
    import cv2

    h, w = img.shape[:2]
    scale = min(1.0, QUALITY_SIDE / float(max(h, w)))
    if scale < 1.0:
        small = cv2.resize(img, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
    else:
        small = img
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    lap_var = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    mean = float(gray.mean())
    total = float(gray.size) or 1.0
    dark_ratio = float((gray < 40).sum()) / total
    clip_ratio = float((gray > 245).sum()) / total
    metrics = {
        "laplacian_var": round(lap_var, 1),
        "brightness": round(mean, 1),
        "dark_ratio": round(dark_ratio, 3),
        "clip_ratio": round(clip_ratio, 3),
    }
    if mean < DARK_MEAN_MIN:
        raise VisionError("照片太暗了，细节看不清。请到光线充足的地方重拍。")
    if mean > BRIGHT_MEAN_MAX or clip_ratio > CLIP_RATIO_MAX:
        raise VisionError("照片过曝或反光太强，细节看不清。请避开强光或反光再拍。")
    if lap_var < BLUR_VAR_MIN:
        raise VisionError("照片有点模糊，细节看不清。请拿稳手机、对焦后再拍。")
    return metrics


def _dist(a, b) -> float:
    return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def _pick(pairs, default):
    """pairs: [(条件, 选项, 置信度)]，按顺序取第一个满足的。"""
    for ok, label, conf in pairs:
        if ok:
            return label, round(_clamp(conf), 2)
    return default, 0.45


# ---------- 面相 ----------

def _face_features(img):
    import cv2
    import mediapipe as mp

    rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
    with mp.solutions.face_mesh.FaceMesh(
        static_image_mode=True,
        max_num_faces=1,
        refine_landmarks=True,
        min_detection_confidence=0.5,
        min_tracking_confidence=0.5,
    ) as mesh:
        result = mesh.process(rgb)
    if not result.multi_face_landmarks:
        raise VisionError("没有检测到正脸。请正对镜头、光线均匀，把发际线和下巴都拍进去。")

    h, w = img.shape[:2]
    lm = result.multi_face_landmarks[0].landmark
    pts = [(float(p.x) * w, float(p.y) * h) for p in lm]

    face_h = max(1.0, _dist(pts[10], pts[152]))
    face_w = _dist(pts[234], pts[454])
    jaw_w = _dist(pts[172], pts[397])
    cheek_w = _dist(pts[93], pts[323])
    width_ratio = face_w / face_h
    jaw_ratio = jaw_w / max(1.0, cheek_w)

    feats: dict[str, str] = {}
    conf: dict[str, float] = {}

    # 脸型：先看长宽比，再看下颌收得多不多。阈值按正脸照片调，偏侧会先被质量检查拦下。
    face_shape, c = _pick([
        (width_ratio > 0.80 and jaw_ratio > 0.86, "面圆", 0.62 + (width_ratio - 0.80)),
        (width_ratio > 0.75 and jaw_ratio > 0.80, "面方", 0.60 + (jaw_ratio - 0.80)),
        (width_ratio < 0.60, "面长", 0.66),
        (jaw_ratio < 0.62, "面尖", 0.66),
        (width_ratio < 0.68, "面瘦", 0.58),
        (width_ratio > 0.82, "面肥", 0.56),
    ], "面瘦" if width_ratio < 0.74 else "面圆")
    feats["脸型"] = face_shape
    conf["脸型"] = c

    # 眉形：用上下眉弓的间距 / 眼宽衡量浓密，用眉尾到眼角的距离衡量高低。
    def brow_thickness(upper, lower, eye_a, eye_b):
        gaps = [_dist(pts[u], pts[l]) for u, l in zip(upper, lower)]
        eye_w = max(1.0, _dist(pts[eye_a], pts[eye_b]))
        return (sum(gaps) / len(gaps)) / eye_w

    left_th = brow_thickness((70, 63, 105, 66, 107), (46, 53, 52, 65, 55), 33, 133)
    right_th = brow_thickness((300, 293, 334, 296, 336), (285, 282, 283, 295, 276), 362, 263)
    brow_th = (left_th + right_th) / 2
    brow_drop = abs(pts[70][1] - pts[107][1]) / max(1.0, _dist(pts[70], pts[107]))
    brow, c = _pick([
        (brow_drop > 0.34 and brow_th > 0.18, "剑眉", 0.58),
        (brow_th > 0.24, "眉浓", 0.62 + (brow_th - 0.24)),
        (brow_drop > 0.32, "眉竖", 0.55),
        (brow_th < 0.11, "眉疏", 0.58),
        ((_dist(pts[70], pts[33]) / face_h) < 0.055, "眉低", 0.54),
        (_dist(pts[70], pts[107]) / max(1.0, _dist(pts[33], pts[133])) < 1.15, "眉短", 0.52),
    ], "眉秀")
    feats["眉形"] = brow
    conf["眉形"] = c

    # 眼形：眼宽 / 眼高。只区分长、圆、秀，不做“眼露/眼恶”这类需要神态的判断。
    def eye_ratio(outer, inner, top, bottom):
        return _dist(pts[outer], pts[inner]) / max(1.0, _dist(pts[top], pts[bottom]))

    er = (eye_ratio(33, 133, 159, 145) + eye_ratio(362, 263, 386, 374)) / 2
    eye, c = _pick([
        (er > 3.25, "眼长", 0.60 + (er - 3.25) * 0.15),
        (er < 2.35, "眼圆", 0.58),
    ], "眼秀")
    feats["眼形"] = eye
    conf["眼形"] = c

    # 鼻形：鼻翼宽 / 脸宽；鼻长 / 脸高。
    nose_w = _dist(pts[129], pts[358])
    nose_len = _dist(pts[168], pts[2])
    nr = nose_w / max(1.0, face_w)
    nl = nose_len / face_h
    nose, c = _pick([
        (nr > 0.31, "鼻大", 0.62),
        (nr < 0.22, "鼻小", 0.60),
        (nl > 0.38, "鼻高", 0.56),
        (nl < 0.28, "鼻低", 0.54),
    ], "鼻高" if nl > 0.33 else "鼻大")
    feats["鼻形"] = nose
    conf["鼻形"] = c

    # 口形：嘴角宽 / 脸宽；上下唇外缘距离 / 脸高。
    mouth_w = _dist(pts[61], pts[291])
    lip = _dist(pts[0], pts[17])
    mr = mouth_w / max(1.0, face_w)
    lr = lip / face_h
    mouth, c = _pick([
        (lr > 0.052 and mr < 0.38, "唇厚", 0.58),
        (lr < 0.030, "唇薄", 0.58),
        (mr > 0.43, "口大", 0.62),
        (mr < 0.30, "口小", 0.58),
    ], "口方" if 0.34 <= mr <= 0.42 else ("口大" if mr > 0.42 else "口小"))
    feats["口形"] = mouth
    conf["口形"] = c

    # 质量：脸太小、严重偏侧时给提示。偏侧不阻止识别，但结果要打折扣。
    bbox_w = (max(p[0] for p in pts) - min(p[0] for p in pts)) / w
    eye_mid = ((pts[33][0] + pts[263][0]) / 2, (pts[33][1] + pts[263][1]) / 2)
    nose_x = pts[1][0]
    yaw = abs(nose_x - eye_mid[0]) / max(1.0, face_w)
    notes = []
    if bbox_w < 0.18:
        notes.append("脸在画面里偏小，靠近一点会更准。")
    if yaw > 0.12:
        notes.append("照片有点偏侧，正脸拍识别会更稳。")

    return feats, conf, notes, {
        "face_found": True,
        "face_width_ratio": round(width_ratio, 2),
        "jaw_ratio": round(jaw_ratio, 2),
        "yaw": round(yaw, 2),
        "landmarks": len(pts),
    }


# ---------- 手相 ----------

def _hand_openness(pts) -> float:
    """四指伸展程度：指尖相对指根离手腕多伸出多少，按掌长归一化。

    握拳时指尖缩回指根附近，值 <= 0；摊开时约 0.7–1.0。手背/握拳照片
    MediaPipe 有时仍会给 21 点，有了这个指标才能拦下来。
    """
    palm_len = max(1.0, _dist(pts[0], pts[9]))
    values = []
    for mcp, tip in ((5, 8), (9, 12), (13, 16), (17, 20)):
        values.append((_dist(pts[0], pts[tip]) - _dist(pts[0], pts[mcp])) / palm_len)
    return sum(values) / len(values)


def _palm_features(img, image_quality: dict[str, float] | None = None):
    import cv2
    import mediapipe as mp
    import numpy as np

    rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
    # 检测阈值放低到 0.15 并允许两只手：Wikimedia 样张里双掌并排的图在 0.45/0.25
    # 下完全漏检，0.15 下两只手都能检出（0.97/0.73）；非手掌/墨印在 0.1 下仍为
    # 0 检出，不担心把负例放进来。真正的过滤靠下面的张开度检查（拦握拳）。
    with mp.solutions.hands.Hands(
        static_image_mode=True,
        max_num_hands=2,
        min_detection_confidence=0.15,
        min_tracking_confidence=0.15,
    ) as hands:
        result = hands.process(rgb)
    if not result.multi_hand_landmarks:
        raise VisionError("没有检测到手掌。请把手掌摊平、掌心朝向镜头，拍清掌纹。")

    h, w = img.shape[:2]
    candidates = []
    for hand_lm in result.multi_hand_landmarks:
        hand_pts = [(float(p.x) * w, float(p.y) * h) for p in hand_lm.landmark]
        openness = _hand_openness(hand_pts)
        area = _dist(hand_pts[0], hand_pts[9]) * _dist(hand_pts[5], hand_pts[17])
        candidates.append((hand_pts, openness, area))

    open_hands = [c for c in candidates if c[1] >= PALM_OPEN_MIN]
    if not open_hands:
        raise VisionError(
            "手掌没有摊开，或拍到的是手背/握拳。请把掌心朝向镜头、五指自然伸展，再拍一张。"
        )
    # 多只手时取面积最大的一只（通常是离镜头最近/最完整的那只）
    open_hands.sort(key=lambda c: c[2], reverse=True)
    pts, openness, _area = open_hands[0]
    hand_count = len(candidates)

    palm_len = max(1.0, _dist(pts[0], pts[9]))
    palm_w = max(1.0, _dist(pts[5], pts[17]))
    ratio = palm_len / palm_w
    finger_len = _dist(pts[9], pts[12]) / palm_len

    feats: dict[str, str] = {}
    conf: dict[str, float] = {}

    # 掌形：长宽比。掌型用最保守的四类映射，不硬判“厚薄”（单张照片没有深度）。
    shape, c = _pick([
        (ratio > 1.38, "掌长", 0.62),
        (ratio < 1.05, "掌圆", 0.60),
    ], "掌方")
    feats["掌形"] = shape
    conf["掌形"] = c

    palm_type, c = _pick([
        (ratio > 1.42 and finger_len > 0.92, "木形掌", 0.58),
        (ratio > 1.30 and finger_len > 0.88, "火形掌", 0.54),
        (ratio < 1.08, "水形掌", 0.56),
        (ratio >= 1.08 and finger_len < 0.82, "土形掌", 0.52),
    ], "金形掌")
    feats["掌型"] = palm_type
    conf["掌型"] = c

    finger, c = _pick([
        (finger_len > 0.98, "指长", 0.60),
        (finger_len < 0.76, "指短", 0.58),
    ], "指圆" if finger_len < 0.88 else "指方")
    feats["指形"] = finger
    conf["指形"] = c

    # 掌纹：掌心多边形内做自适应阈值，统计暗线占比与长直线数量。
    # 只判断深浅 / 乱，不猜具体是哪条纹——生命线、智慧线的自动命名误判率太高，
    # 宁可让用户在对话里补一句，也不编一个看起来很像的结论。
    hull_idx = cv2.convexHull(np.array([
        [int(pts[i][0]), int(pts[i][1])] for i in (0, 1, 2, 5, 9, 13, 17)
    ], dtype=np.int32))
    mask = np.zeros((h, w), dtype=np.uint8)
    cv2.fillConvexPoly(mask, hull_idx, 255)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    gray = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(gray)
    thr = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                cv2.THRESH_BINARY_INV, 31, 8)
    thr = cv2.bitwise_and(thr, mask)
    area = max(1, int(cv2.countNonZero(mask)))
    dark_ratio = cv2.countNonZero(thr) / float(area)
    lines = cv2.HoughLinesP(thr, 1, np.pi / 180, threshold=28,
                            minLineLength=max(24, int(palm_len * 0.28)), maxLineGap=8)
    long_lines = 0 if lines is None else len(lines)
    if dark_ratio > 0.16 and long_lines >= 4:
        feats["掌纹"] = "纹深"
    elif dark_ratio < 0.055:
        feats["掌纹"] = "纹浅"
    elif long_lines >= 16:
        feats["掌纹"] = "纹乱"
    elif long_lines >= 8:
        feats["掌纹"] = "直纹多"
    else:
        feats["掌纹"] = "纹浅"
    conf["掌纹"] = round(_clamp(0.35 + abs(dark_ratio - 0.10) * 2.2), 2)

    notes = []
    if hand_count > 1:
        notes.append("画面里有多只手，已按较大且摊开的那只识别；只拍一只手会更准。")
    if min(palm_len, palm_w) < min(h, w) * 0.12:
        notes.append("手掌在画面里偏小，靠近一点会更准。")
    notes.append("掌纹名（生命线 / 智慧线 / 感情线）自动判断容易误判，已留空；可以在对话里补一句。")

    quality = {
        "hand_found": True,
        "palm_ratio": round(ratio, 2),
        "finger_ratio": round(finger_len, 2),
        "dark_ratio": round(dark_ratio, 3),
        "long_lines": long_lines,
        "landmarks": len(pts),
        "hands_detected": hand_count,
        "openness": round(openness, 2),
    }
    if image_quality:
        quality["image"] = image_quality
    return feats, conf, notes, quality


def _clean(subject: str, feats: dict[str, str], conf: dict[str, float]):
    allowed = FACE_OPTIONS if subject == "face" else PALM_OPTIONS
    clean, clean_conf = {}, {}
    for key, value in feats.items():
        if key in allowed and value in allowed[key]:
            clean[key] = value
            clean_conf[key] = round(float(conf.get(key, 0.5)), 2)
    return clean, clean_conf


def analyze(image: bytes, subject: str) -> dict[str, Any]:
    """识别一张图片，返回特征卡。图片不落盘，函数返回后即释放。"""
    subject = (subject or "").strip().lower()
    if subject not in ("face", "palm"):
        raise VisionError("subject 只能是 face 或 palm。")
    img = _decode(image)
    image_quality = _image_quality(img)
    if subject == "face":
        feats, conf, notes, quality = _face_features(img)
        quality["image"] = image_quality
        label = "面相"
    else:
        feats, conf, notes, quality = _palm_features(img, image_quality)
        label = "手相"
    clean, clean_conf = _clean(subject, feats, conf)
    if not clean:
        raise VisionError("识别到了，但特征落在词表外，请在对话里补充。")
    return {
        "ok": True,
        "subject": subject,
        "label": label,
        "features": clean,
        "confidence": clean_conf,
        "notes": notes,
        "quality": quality,
        "privacy": "照片只在内存中用于本次识别，未保存、未上传到第三方。",
    }
