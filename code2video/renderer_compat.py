from __future__ import annotations

import subprocess
from functools import lru_cache

from PIL import ImageFont


def _fc_match(pattern: str) -> str:
    try:
        return subprocess.check_output(
            ["fc-match", "-f", "%{file}", pattern], text=True, stderr=subprocess.DEVNULL
        ).strip()
    except Exception:  # noqa: BLE001
        return ""


@lru_cache(maxsize=128)
def load_font(size: int, bold: bool = False, mono: bool = True) -> ImageFont.FreeTypeFont:
    if mono:
        pattern = "DejaVu Sans Mono:style=Bold" if bold else "DejaVu Sans Mono"
    else:
        pattern = "WenQuanYi Micro Hei:style=Bold" if bold else "WenQuanYi Micro Hei"
    path = _fc_match(pattern)
    try:
        return ImageFont.truetype(path, max(8, int(size)))
    except Exception:  # noqa: BLE001
        return ImageFont.load_default()


def text_w(font, s: str) -> float:
    return font.getlength(s) if hasattr(font, "getlength") else font.getsize(s)[0]


def put(d, xy, text: str, font, fill):
    """含非 ASCII 字符时切到 CJK 字体，返回实际使用的字体以便计算宽度。"""
    f = font
    if text and any(ord(c) > 127 for c in text):
        try:
            f = load_font(font.size, mono=False)
        except Exception:  # noqa: BLE001
            pass
    d.text(xy, text, font=f, fill=fill)
    return f


def mix(c1, c2, t: float):
    return tuple(int(a + (b - a) * t) for a, b in zip(c1, c2))
