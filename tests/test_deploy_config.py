# -*- coding: utf-8 -*-
"""部署配置与本机行为对得上。

线上踩过 / 差点踩的两个坑都不是 Python 代码的问题，本机开发（vite 代理、
Windows 直跑）永远测不出来：

1. Nginx 默认 `client_max_body_size` 是 1MB，我们曾经写死 64k——而面相 / 手相
   接口允许 8MB。照片一上传就先被 Nginx 回 413，用户看到“请求失败”，
   API 的 8 条校验根本轮不到。
2. `python:3.11-slim` 里没有 libGL / libglib，OpenCV 与 MediaPipe 的 Linux
   wheel 导入即 `ImportError`。接口是懒加载的，服务能起来、相术接口 500。

这两个数字必须跟着 `vision.MAX_IMAGE_BYTES` 走，所以在这里钉住。
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import vision  # noqa: E402

NGINX_FILES = (
    ROOT / "deploy" / "nginx.conf",
    ROOT / "deploy" / "nginx" / "default.conf.template",
)


def _body_limit_bytes(path: Path) -> int:
    text = path.read_text(encoding="utf-8")
    match = re.search(r"client_max_body_size\s+(\d+)([kKmMgG])\s*;", text)
    assert match, "{} 里没找到 client_max_body_size".format(path)
    value = int(match.group(1))
    unit = match.group(2).lower()
    return value * (1024 if unit == "k" else 1024 * 1024)


def test_nginx_allows_vision_upload_size():
    for path in NGINX_FILES:
        limit = _body_limit_bytes(path)
        assert limit >= vision.MAX_IMAGE_BYTES, (
            "{} 的请求体上限 {} 字节 < 相术接口允许的 {} 字节，"
            "照片会在 Nginx 被 413 掉".format(path.name, limit, vision.MAX_IMAGE_BYTES)
        )


def test_api_image_installs_opencv_runtime_libs():
    """slim 镜像缺 libGL / libglib 时 cv2、mediapipe 导入失败。"""
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    for lib in ("libgl1", "libglib2.0-0"):
        assert lib in dockerfile, "Dockerfile 没装 {}，线上相术会 ImportError".format(lib)
