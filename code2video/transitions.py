from __future__ import annotations

from PIL import Image, ImageDraw

from .layout import clamp, ease, noise
from .renderer_compat import mix


def compose(prev: Image.Image, cur: Image.Image, kind: str, t: float,
            seed: int, accent: tuple) -> Image.Image:
    """把上一镜头末帧与当前镜头首帧合成为转场帧。t: 0 -> 1。"""
    t = clamp(t)
    if kind == "none" or t >= 1 or prev is None:
        return cur
    w, h = cur.size
    p = ease(t)

    if kind == "fade":
        return Image.blend(prev, cur, p)

    if kind in ("slide_left", "slide_up"):
        out = Image.new("RGB", (w, h), (0, 0, 0))
        if kind == "slide_left":
            off = int(w * p)
            out.paste(prev, (-off, 0))
            out.paste(cur, (w - off, 0))
        else:
            off = int(h * p)
            out.paste(prev, (0, -off))
            out.paste(cur, (0, h - off))
        return out

    if kind == "wipe":
        out = prev.copy()
        x = int(w * p)
        out.paste(cur.crop((0, 0, x, h)), (0, 0))
        d = ImageDraw.Draw(out)
        d.rectangle((x - 2, 0, x + 2, h), fill=accent)
        return out

    if kind == "dissolve":
        out = prev.copy()
        block = max(12, w // 20)
        for by in range(0, h, block):
            for bx in range(0, w, block):
                idx = (by // block) * 1000 + (bx // block)
                if noise(seed, idx) < p:
                    box = (bx, by, min(bx + block, w), min(by + block, h))
                    out.paste(cur.crop(box), (box[0], box[1]))
        return out

    if kind == "zoom":
        scale = 1.0 + 0.10 * (1 - p)
        nw, nh = int(w * scale), int(h * scale)
        zoomed = cur.resize((nw, nh), Image.BICUBIC).crop(
            ((nw - w) // 2, (nh - h) // 2, (nw - w) // 2 + w, (nh - h) // 2 + h))
        return Image.blend(prev, zoomed, p)

    return cur
