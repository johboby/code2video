from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from functools import lru_cache

from .renderer_compat import text_w, load_font  # 单一字体入口，避免循环依赖


@dataclass(frozen=True)
class Rect:
    x: float
    y: float
    w: float
    h: float

    @property
    def x2(self): return self.x + self.w
    @property
    def y2(self): return self.y + self.h
    @property
    def box(self): return (int(self.x), int(self.y), int(self.x2), int(self.y2))
    @property
    def cx(self): return self.x + self.w / 2
    @property
    def cy(self): return self.y + self.h / 2

    def pad(self, v: float, *, h: float | None = None) -> "Rect":
        hh = v if h is None else h
        return Rect(self.x + hh, self.y + v, self.w - 2 * hh, self.h - 2 * v)

    def split_h(self, *ratios: float, gap: float = 0) -> list["Rect"]:
        total = sum(ratios)
        avail = self.w - gap * (len(ratios) - 1)
        out, x = [], self.x
        for r in ratios:
            w = avail * r / total
            out.append(Rect(x, self.y, w, self.h))
            x += w + gap
        return out

    def split_v(self, *ratios: float, gap: float = 0) -> list["Rect"]:
        total = sum(ratios)
        avail = self.h - gap * (len(ratios) - 1)
        out, y = [], self.y
        for r in ratios:
            h = avail * r / total
            out.append(Rect(self.x, y, self.w, h))
            y += h + gap
        return out


def clamp(v, lo=0.0, hi=1.0):
    return max(lo, min(hi, v))


def lerp(a, b, t):
    return a + (b - a) * t


def ease(t):
    t = clamp(t)
    return t * t * (3 - 2 * t)


def ease_out(t):
    t = clamp(t)
    return 1 - (1 - t) ** 3


def ease_in(t):
    t = clamp(t)
    return t ** 3


def ease_back(t):
    t = clamp(t)
    c = 1.70158 + 1
    return 1 + c * (t - 1) ** 3 + 1.70158 * (t - 1) ** 2


def spring(t):
    """欠阻尼弹簧，用于弹性入场。"""
    t = clamp(t)
    if t >= 1:
        return 1.0
    return 1 - math.exp(-7 * t) * math.cos(11 * t)


def noise(seed: int, i: int) -> float:
    """确定性伪随机：同一 (seed, i) 永远得到同一 [0,1) 值，不依赖全局随机状态。"""
    h = hashlib.blake2b(f"{seed}:{i}".encode(), digest_size=8).digest()
    return int.from_bytes(h, "big") / 2**64


@lru_cache(maxsize=256)
def fit_font(text: str, max_w: float, base: int, *, bold=False, mono=False, floor=10):
    size = base
    while size > floor:
        f = load_font(size, bold=bold, mono=mono)
        if text_w(f, text) <= max_w:
            return f
        size -= 1
    return load_font(floor, bold=bold, mono=mono)


def wrap(text: str, font, max_w: float) -> list[str]:
    out, cur = [], ""
    for ch in text:
        if text_w(font, cur + ch) > max_w and cur:
            out.append(cur)
            cur = ch
        else:
            cur += ch
    if cur:
        out.append(cur)
    return out


def draw_text(d, xy, text, font, fill, *, anchor=None, max_w=None):
    """统一文字入口：自动处理 CJK 字体、锚点与限宽。"""
    if max_w is not None:
        font = fit_font(text, max_w, font.size, mono=False
                        if any(ord(c) > 127 for c in text) else True)
    if any(ord(c) > 127 for c in text):
        font = load_font(font.size, mono=False, bold=False)
    kwargs = {"anchor": anchor} if anchor else {}
    d.text(xy, text, font=font, fill=fill, **kwargs)
    return font
