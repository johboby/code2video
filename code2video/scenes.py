from __future__ import annotations

import math
import os
from functools import lru_cache

from PIL import Image, ImageDraw

from .layout import (
    Rect, clamp, draw_text, ease, ease_back, ease_out, fit_font,
    lerp, noise, spring, wrap,
)
from .renderer_compat import load_font, mix, put, text_w


# ---------------------------------------------------------------- 基础绘制

@lru_cache(maxsize=8)
def _background(w: int, h: int, theme_name: str) -> Image.Image:
    from .themes import get_theme
    t = get_theme(theme_name)
    img = Image.new("RGB", (w, h), t.bg)
    d = ImageDraw.Draw(img)
    step = max(24, w // 36)
    dot = mix(t.bg, t.border, 0.5)
    for x in range(step, w, step):
        for y in range(step, h, step):
            d.ellipse((x, y, x + 1, y + 1), fill=dot)
    d.line((0, 3, w, 3), fill=mix(t.bg, t.accent, 0.55), width=2)
    return img


def canvas(sb) -> Image.Image:
    # 背景与帧号无关，预生成一次后每帧只做一次内存拷贝
    return _background(sb.width, sb.height, sb.theme.name).copy()


def beat_pulse(sb, scene, local: int) -> float:
    """与 BPM 对齐的脉冲；相位在每个镜头起点重置，使时间码平移不影响其他镜头。"""
    beat_frames = sb.fps * 60.0 / max(1, sb.bpm)
    phase = (local % beat_frames) / beat_frames
    return math.exp(-phase * 5) * (1 - phase)


def header(d, sb, left: str, right: str = ""):
    t = sb.theme
    m = sb.width * sb.safe_margin
    f = load_font(sb.fs(0.030), bold=True, mono=False)
    put(d, (m, sb.height * 0.045), left, f, t.fg)
    if right:
        put(d, (m, sb.height * 0.045 + sb.height * 0.050), right,
            load_font(sb.fs(0.020)), t.dim)


def panel(d, sb, r: Rect, *, title: str | None = None):
    t = sb.theme
    d.rounded_rectangle(r.box, radius=14, fill=t.panel, outline=t.border, width=1)
    if title is not None:
        d.rounded_rectangle((r.x, r.y, r.x2, r.y + 36), radius=14, fill=t.panel2)
        d.rectangle((r.x, r.y + 22, r.x2, r.y + 36), fill=t.panel2)
        for i, c in enumerate((t.accent2, t.good, t.accent)):
            cx = r.x + 18 + i * 17
            d.ellipse((cx, r.y + 13, cx + 8, r.y + 21), fill=mix(t.panel2, c, 0.85))
        put(d, (r.x + 78, r.y + 10), title, load_font(sb.fs(0.020)), t.dim)


def body_rect(sb) -> Rect:
    m = sb.width * sb.safe_margin
    top = sb.height * 0.17
    bottom = sb.height * 0.89
    if sb.caption_reserve > 0.10:   # 竖屏/方屏：内容区收到底部字幕条之上
        bottom = min(bottom, sb.caption_y - sb.fs(0.075))
    return Rect(m, top, sb.width - 2 * m, max(sb.height * 0.30, bottom - top))


def caption_bar(img, sb, text: str, highlight: str = ""):
    """把字幕烧进画面（比 FFmpeg subtitles 滤镜更确定、无字体依赖）。

    竖屏横向窄，超过一行时按汉字/词边界折成两行；底部按 caption_reserve
    抬升字幕条，避开短视频平台的按钮与文案区。传入 highlight 时把正在
    朗读的词染成强调色（画面内卡拉OK，时间码来自韵律规划）。
    """
    if not text or not sb.burn_captions:
        return img
    t = sb.theme
    d = ImageDraw.Draw(img, "RGBA")
    f = load_font(sb.fs(0.033), mono=False)
    max_w = sb.width * (1 - 2 * sb.safe_margin) - 36
    lines = wrap(text, f, max_w)[:3]
    widths = [text_w(f, ln) for ln in lines]
    w = max(widths) if widths else 0
    lh = f.size + 6
    base_y = sb.caption_y
    # 单行时与旧版布局逐像素一致；多行时只向上扩展，底部锚点不变
    top = base_y - 9 - (len(lines) - 1) * lh
    bottom = base_y + 9 + f.size
    d.rounded_rectangle(((sb.width - w) / 2 - 18, top,
                         (sb.width + w) / 2 + 18, bottom),
                        radius=8, fill=(*t.bg[:3], 210))
    for i, ln in enumerate(lines):
        x0 = (sb.width - widths[i]) / 2
        y = top + 9 + i * lh
        k = ln.find(highlight) if highlight else -1
        if k < 0:
            put(d, (x0, y), ln, f, t.fg)
            continue
        pre, cur, post = ln[:k], ln[k:k + len(highlight)], ln[k + len(highlight):]
        if pre:
            put(d, (x0, y), pre, f, t.fg)
        put(d, (x0 + text_w(f, pre), y), cur, f, t.accent2)
        if post:
            put(d, (x0 + text_w(f, pre + cur), y), post, f, t.fg)
    return img


@lru_cache(maxsize=16)
def _load_image(path: str):
    return Image.open(path).convert("RGB")


# ---------------------------------------------------------------- 场景：title

def draw_title(scene, local, sb) -> Image.Image:
    t, p = sb.theme, scene.props
    img = canvas(sb)
    d = ImageDraw.Draw(img)
    m = sb.width * sb.safe_margin
    pulse = beat_pulse(sb, scene, local)

    put(d, (m, sb.height * 0.26), p.get("kicker", "CODE -> VIDEO"),
        load_font(sb.fs(0.026), bold=True), t.accent)

    big = fit_font(p.get("title", sb.meta.get("title", "")), sb.width * 0.84,
                   sb.fs(0.095), bold=False, mono=False)
    q = ease_out(local / 22)
    put(d, (m, sb.height * 0.335 + (1 - q) * 18), p.get("title", sb.meta.get("title", "")),
        big, t.fg)

    sub = p.get("subtitle", sb.meta.get("subtitle", ""))
    if sub and local > 12:
        a = ease((local - 12) / 22)
        put(d, (m + (1 - a) * 12, sb.height * 0.52), sub,
            load_font(sb.fs(0.036), mono=False), mix(t.bg, t.dim, a))

    lw = sb.width * 0.84 * ease(local / 30)
    d.rounded_rectangle((m, sb.height * 0.63, m + lw, sb.height * 0.63 + 3),
                        radius=2, fill=mix(t.accent, t.fg, pulse * 0.5))

    badge = p.get("badge", "100% LOCAL  /  DETERMINISTIC  /  FFMPEG H.264")
    put(d, (m, sb.height * 0.71), badge, load_font(sb.fs(0.021)), t.dim)
    # 节拍光点
    for i in range(5):
        x = m + i * 26
        c = mix(t.bg, t.accent, 0.25 + pulse * (0.7 if i == (local // 6) % 5 else 0.1))
        d.ellipse((x, sb.height * 0.80, x + 9, sb.height * 0.80 + 9), fill=c)
    return img


# ---------------------------------------------------------------- 场景：code

def _source(sb, key):
    return sb.sources.get(key, {})


def draw_code(scene, local, sb) -> Image.Image:
    t, p = sb.theme, scene.props
    src = _source(sb, p.get("source", "main"))
    lines = src.get("lines", [])
    raw = src.get("raw", [])
    n = len(lines)
    fpl = max(3, int(p.get("frames_per_line", sb.frames_per_line)))
    mode = p.get("mode", "typing")
    marks = set(p.get("highlight_lines", []))
    callouts = {c["line"]: c["text"] for c in p.get("callouts", [])}
    diff = mode == "diff"

    img = canvas(sb)
    d = ImageDraw.Draw(img)
    r = body_rect(sb)
    header(d, sb, p.get("heading", "逐行解读"),
           f"{src.get('filename','')}  ·  {src.get('language','')}  ·  mode={mode}")
    panel(d, sb, r, title=src.get("filename", "source"))

    cy0, cy1 = r.y + 46, r.y2 - 14
    visible = max(1, int((cy1 - cy0) // sb.line_height))
    focus_f = min(local / fpl, max(0, n - 0.001))
    cur = int(focus_f)
    frac = (local % fpl) / fpl
    scroll = max(0.0, focus_f - visible * 0.48) * sb.line_height
    font = load_font(sb.font_size)
    gutter = load_font(max(9, sb.font_size - 2))
    tx = r.x + 56

    for li, segs in enumerate(lines):
        y = cy0 + li * sb.line_height - scroll
        if y < cy0 - sb.line_height or y > cy1:
            continue
        raw_line = raw[li] if li < len(raw) else ""
        is_diff_add = raw_line.startswith("+")
        is_diff_del = raw_line.startswith("-")
        focused = abs(li - focus_f) < 0.55
        marked = li in marks

        if is_diff_add or is_diff_del or marked or focused:
            base = t.good if is_diff_add else (t.builtin if is_diff_del else t.accent)
            d.rounded_rectangle((r.x + 8, y - 1, r.x2 - 8, y + sb.line_height - 2), radius=5,
                                fill=mix(t.panel, base, 0.14 if focused else 0.10))
            if focused:
                d.rectangle((r.x + 8, y - 1, r.x + 11, y + sb.line_height - 2), fill=t.accent)
        put(d, (r.x + 18, y + 1),
            ("+" if is_diff_add else "-" if is_diff_del else f"{li+1:>2}"),
            gutter, t.accent if focused else t.dim)

        body = raw_line[1:] if (is_diff_add or is_diff_del) else raw_line
        full = "".join(s[0] for s in segs).expandtabs(4)
        if diff or mode == "focus":
            budget = len(full)
        elif li < cur:
            budget = len(full)
        elif li == cur:
            budget = int(len(full) * min(1.0, frac * 1.6))
        else:
            continue
        x, used = tx, 0
        for piece, color in segs:
            piece = piece.expandtabs(4)
            if used >= budget or x > r.x2 - 18:
                break
            shown = piece[:max(0, budget - used)]
            used += len(piece)
            if not shown:
                continue
            col = color if focused or marked else mix(color, t.panel, 0.20)
            uf = put(d, (x, y + 1), shown, font, col)
            x += text_w(uf, shown)
        if li == cur and budget < len(full) and local % 6 < 3:
            d.rectangle((x + 1, y + 3, x + 2, y + sb.line_height - 5), fill=t.accent2)

    # callout 气泡
    if cur in callouts:
        text = callouts[cur]
        f = load_font(sb.fs(0.024), mono=False)
        w = min(text_w(f, text) + 28, sb.width * 0.5)
        bx, by = r.x2 - w - 22, r.y + 48
        d.rounded_rectangle((bx, by, bx + w, by + 42), radius=9, fill=t.panel2,
                            outline=t.accent, width=1)
        put(d, (bx + 14, by + 10), text, f, t.fg)

    py = r.y2 - 10
    d.rounded_rectangle((r.x + 14, py, r.x2 - 14, py + 4), radius=2, fill=t.panel2)
    prog = max(0.02, (focus_f + 1) / max(1, n))
    d.rounded_rectangle((r.x + 14, py, r.x + 14 + (r.x2 - r.x - 28) * prog, py + 4),
                        radius=2, fill=t.accent)
    return img


# ---------------------------------------------------------------- 场景：terminal

def draw_terminal(scene, local, sb) -> Image.Image:
    t, p = sb.theme, scene.props
    src = _source(sb, p.get("source", "main"))
    lines = p.get("lines") or src.get("output_lines") or ["(无输出，可用 --no-exec 跳过执行)"]
    img = canvas(sb)
    d = ImageDraw.Draw(img)
    r = Rect(sb.width * 0.14, sb.height * 0.20, sb.width * 0.72, sb.height * 0.64)
    if sb.caption_reserve > 0.10:
        r = Rect(r.x, r.y, r.w,
                 max(sb.height * 0.30, min(r.h, sb.caption_y - sb.fs(0.075) - r.y)))
    header(d, sb, p.get("heading", "运行结果 · 本地真实执行"),
           f"{src.get('filename','')}  ·  {src.get('status','ok')}")
    panel(d, sb, r, title="TERMINAL")
    f = load_font(int(sb.font_size * 1.08))
    lh = int(sb.line_height * 1.30)
    cy = r.y + 54
    put(d, (r.x + 20, cy), f"$ python {src.get('filename','demo.py')}", f, t.accent2)
    cy += lh + 6
    for i, line in enumerate(lines[:14]):
        if local < 6 + i * 5:
            break
        shown = line[:int(len(line) * min(1.0, max(0.05, (local - 6 - i * 5) / 8) * 1.6))]
        put(d, (r.x + 20, cy), shown, f, t.good if i < len(lines) - 1 else t.fg)
        cy += lh
    if local % 12 < 6 and cy < r.y2 - 22:
        d.rectangle((r.x + 20, cy + 2, r.x + 30, cy + lh - 4), fill=t.accent)
    return img


# ---------------------------------------------------------------- 场景：chart

def draw_chart(scene, local, sb) -> Image.Image:
    t, p = sb.theme, scene.props
    labels = p.get("labels", [])
    values = [float(v) for v in p.get("values", [])]
    kind = p.get("kind", "bar")
    img = canvas(sb)
    d = ImageDraw.Draw(img)
    r = body_rect(sb).pad(6)
    header(d, sb, p.get("heading", "数据可视化"), p.get("note", ""))
    panel(d, sb, r)
    if p.get("unit"):
        put(d, (r.x + 20, r.y + 16), p["unit"],
            load_font(sb.fs(0.019), mono=False), t.dim)
    if not values:
        return img
    vmax = max(values) * 1.18 or 1
    px0, px1 = r.x + 60, r.x2 - 30
    py0, py1 = r.y + 62, r.y2 - 52
    for k in range(5):
        y = py1 - (py1 - py0) * k / 4
        d.line((px0, y, px1, y), fill=mix(t.panel, t.border, 0.8), width=1)
        put(d, (r.x + 10, y - 8), f"{int(vmax*k/4)}", load_font(sb.fs(0.019)), t.dim)
    prog = ease_out(local / max(12, scene.frames * 0.55))
    f = load_font(sb.fs(0.022), mono=False)
    n = len(values)
    slot = (px1 - px0) / n
    bw = slot * 0.56

    if kind == "bar":
        for i, v in enumerate(values):
            h = (py1 - py0) * (v / vmax) * prog
            x = px0 + i * slot + (slot - bw) / 2
            c = mix(t.accent, t.accent2, i / max(1, n - 1))
            d.rounded_rectangle((x, py1 - h, x + bw, py1), radius=5, fill=c)
            put(d, (x, py1 - h - 22), f"{v:g}", load_font(sb.fs(0.021)), t.fg)
            put(d, (x, py1 + 10), labels[i] if i < len(labels) else str(i), f, t.dim)
    else:
        pts = []
        for i, v in enumerate(values):
            x = px0 + i * slot + slot / 2
            y = py1 - (py1 - py0) * (v / vmax) * prog
            pts.append((x, y))
        for i in range(min(len(pts) - 1, int((len(pts) - 1) * prog) + 1)):
            d.line((*pts[i], *pts[i + 1]), fill=t.accent, width=3)
        for i, (x, y) in enumerate(pts):
            if i / max(1, n - 1) <= prog:
                d.ellipse((x - 5, y - 5, x + 5, y + 5), fill=t.accent2)
                put(d, (x - 14, y - 26), f"{values[i]:g}", load_font(sb.fs(0.019)), t.fg)
            if i < len(labels):
                put(d, (x - 14, py1 + 10), labels[i], f, t.dim)
    return img


# ---------------------------------------------------------------- 场景：flow

def draw_flow(scene, local, sb) -> Image.Image:
    t, p = sb.theme, scene.props
    nodes = p.get("nodes", [])
    edges = p.get("edges", [])
    img = canvas(sb)
    d = ImageDraw.Draw(img)
    r = body_rect(sb)
    header(d, sb, p.get("heading", "流程与依赖"), p.get("note", ""))
    panel(d, sb, r)
    if not nodes:
        return img
    n = len(nodes)
    cols = min(n, int(p.get("cols", min(4, n))))
    rows = math.ceil(n / cols)
    cw, ch = (r.w - 60) / cols, (r.h - 70) / max(1, rows)
    boxes = []
    for i, node in enumerate(nodes):
        cx = r.x + 30 + (i % cols + 0.5) * cw
        cy = r.y + 45 + (i // cols + 0.5) * ch
        w, h = cw * 0.76, min(ch * 0.52, sb.height * 0.13)
        boxes.append((cx - w/2, cy - h/2, cx + w/2, cy + h/2, cx, cy))

    appear = ease_out(local / max(10, scene.frames * 0.4))
    for ei, e in enumerate(edges):
        if not isinstance(e, (list, tuple)) or len(e) < 2:
            continue
        a, b = int(e[0]), int(e[1])
        if a >= n or b >= n:
            continue
        q = clamp((appear - ei / max(1, len(edges)) * 0.6) * 3)
        if q <= 0:
            continue
        ax0, ay0, ax1, ay1, acx, acy = boxes[a]
        bx0, by0, bx1, by1, bcx, bcy = boxes[b]
        sx = ax1 if bcx > acx else (ax0 if bcx < acx else acx)
        sy = ay1 if bcy > acy else (ay0 if bcy < acy else acy)
        tx = bx0 if bcx > acx else (bx1 if bcx < acx else bcx)
        ty = by0 if bcy > acy else (by1 if bcy < acy else bcy)
        ex, ey = lerp(sx, tx, q), lerp(sy, ty, q)
        d.line((sx, sy, ex, ey), fill=mix(t.panel, t.accent, 0.9), width=2)
        ang = math.atan2(ey - sy, ex - sx)
        d.polygon([(ex, ey),
                   (ex - 10*math.cos(ang-0.4), ey - 10*math.sin(ang-0.4)),
                   (ex - 10*math.cos(ang+0.4), ey - 10*math.sin(ang+0.4))], fill=t.accent)

    f = load_font(sb.fs(0.025), mono=False)
    for i, node in enumerate(nodes):
        x0, y0, x1, y1, cx, cy = boxes[i]
        q = ease_back(clamp((local - 6 - i * 7) / 18))
        if q <= 0.01:
            continue
        yy = y0 + 18 * (1 - q)
        bottom = y1 + 18 * (1 - q)
        d.rounded_rectangle((x0, yy, x1, bottom), radius=10,
                            fill=mix(t.panel2, t.accent, 0.08 + beat_pulse(sb, scene, local) * 0.06),
                            outline=t.accent if i == 0 else t.border, width=2)
        label = node.get("label", str(i)) if isinstance(node, dict) else str(node)
        ff = fit_font(label, (x1 - x0) - 20, f.size, mono=False)
        w = text_w(load_font(ff.size, mono=False), label)
        put(d, (cx - w / 2, (yy + bottom) / 2 - ff.size * 0.75), label, ff, t.fg)
        if isinstance(node, dict) and node.get("tag"):
            tf = load_font(sb.fs(0.017), mono=False)
            tw = text_w(tf, node["tag"])
            put(d, (cx - tw / 2, bottom - tf.size - 10), node["tag"], tf, t.dim)
    return img


# ---------------------------------------------------------------- 场景：compare

def draw_compare(scene, local, sb) -> Image.Image:
    t, p = sb.theme, scene.props
    sides = [p.get("left", {}), p.get("right", {})]
    img = canvas(sb)
    d = ImageDraw.Draw(img)
    r = body_rect(sb)
    header(d, sb, p.get("heading", "前后对比"), p.get("note", ""))
    left_r, right_r = r.pad(4).split_h(1, 1, gap=26)
    q = ease_out(local / 18)
    f = load_font(int(sb.font_size * 1.02))
    for k, (sr, side) in enumerate(zip((left_r, right_r), sides)):
        panel(d, sb, sr, title=side.get("title", "BEFORE" if k == 0 else "AFTER"))
        y = sr.y + 56
        for i, line in enumerate(side.get("lines", [])[:14]):
            if local < 8 + i * 4:
                break
            c = t.fg
            if line.startswith("+"):
                c, line = t.good, line[1:]
            elif line.startswith("-"):
                c, line = t.builtin, line[1:]
            put(d, (sr.x + 18, y), line, f, c)
            y += sb.line_height * 1.16
        badge = side.get("badge", "")
        if badge and q > 0.3:
            bf = load_font(sb.fs(0.024), bold=True, mono=False)
            d.rounded_rectangle((sr.x + 16, sr.y2 - 46, sr.x + text_w(load_font(bf.size, mono=False), badge) + 48,
                                 sr.y2 - 12), radius=8, fill=mix(t.panel2, t.accent if k else t.builtin, 0.2))
            put(d, (sr.x + 30, sr.y2 - 40), badge, bf, t.accent if k else t.builtin)
    mx = (left_r.x2 + right_r.x) / 2
    d.line((mx, r.y + 20, mx, r.y + (r.h - 40) * q), fill=t.accent, width=2)
    return img


# ---------------------------------------------------------------- 场景：text

def draw_text_scene(scene, local, sb) -> Image.Image:
    t, p = sb.theme, scene.props
    img = canvas(sb)
    d = ImageDraw.Draw(img)
    head = p.get("headline", "")
    f = fit_font(head, sb.width * 0.86, sb.fs(0.085), mono=False)
    q = ease_out(local / 16)
    w = text_w(load_font(f.size, mono=False), head)
    align = p.get("align", "center")
    x = (sb.width - w) / 2 if align == "center" else sb.width * sb.safe_margin
    y = sb.height * 0.38 + (1 - q) * 16
    if p.get("typing", True):
        shown = head[:int(len(head) * min(1.0, local / 22))]
        put(d, (x, y), shown, f, t.fg)
    else:
        put(d, (x, y), head, f, t.fg)
    if p.get("sub") and local > 20:
        a = ease((local - 20) / 18)
        sub = p["sub"]
        sf = load_font(sb.fs(0.034), mono=False)
        sw = text_w(load_font(sf.size, mono=False), sub)
        put(d, ((sb.width - sw) / 2 if align == "center" else x, sb.height * 0.55),
            sub, sf, mix(t.bg, t.dim, a))
    pulse = beat_pulse(sb, scene, local)
    d.rounded_rectangle((x, sb.height * 0.66, x + sb.width * 0.2 * ease(local / 26),
                         sb.height * 0.66 + 4), radius=2, fill=mix(t.accent, t.fg, pulse * 0.6))
    return img


# ---------------------------------------------------------------- 场景：recap

def draw_recap(scene, local, sb) -> Image.Image:
    t, p = sb.theme, scene.props
    img = canvas(sb)
    d = ImageDraw.Draw(img)
    m = sb.width * sb.safe_margin
    put(d, (m, sb.height * 0.14), p.get("heading", "要点回顾"),
        load_font(sb.fs(0.068), mono=False), t.fg)
    put(d, (m, sb.height * 0.14 + sb.height * 0.090), p.get("title", sb.meta.get("title", "")),
        load_font(sb.fs(0.022)), t.accent)
    item = load_font(sb.fs(0.034), mono=False)
    for i, point in enumerate(p.get("points", [])[:6]):
        q = ease((local - 6 - i * 11) / 16)
        if q <= 0:
            continue
        y = sb.height * 0.36 + i * sb.height * 0.105 + (1 - q) * 16
        d.ellipse((m + 2, y + 9, m + 13, y + 20), fill=mix(t.bg, t.accent, q))
        put(d, (m + 34, y), point, item, mix(t.bg, t.fg, q))
        d.line((m + 34, y + sb.height * 0.064,
                m + 34 + sb.width * 0.76 * q, y + sb.height * 0.064),
               fill=mix(t.bg, t.border, q), width=1)
    put(d, (m, sb.height * 0.91), "RENDERED BY CODE   ·   NO BROWSER   ·   NO CLOUD",
        load_font(sb.fs(0.019)), t.dim)
    return img


# ---------------------------------------------------------------- 场景：image

@lru_cache(maxsize=32)
def _scaled_level(path: str, w: int, h: int, level: int, levels: int) -> Image.Image:
    src = _load_image(path)
    scale = 1.05 + 0.12 * level / max(1, levels - 1)
    ratio = max(w / src.width, h / src.height) * scale
    return src.resize((int(src.width * ratio), int(src.height * ratio)), Image.LANCZOS)


def draw_image(scene, local, sb) -> Image.Image:
    t, p = sb.theme, scene.props
    path = p.get("path", "")
    if not path or not os.path.isfile(path):
        img = canvas(sb)
        put(ImageDraw.Draw(img), (sb.width * 0.1, sb.height * 0.45),
            f"[image not found] {path}", load_font(sb.fs(0.03), mono=False), t.dim)
        return img
    w, h, levels = sb.width, sb.height, 8
    prog = clamp(local / max(1, scene.frames))
    level = min(levels - 1, int(prog * (levels - 1))) if p.get("kenburns", True) else 0
    src = _scaled_level(path, w, h, level, levels)
    ox = (src.width - w) / 2 * (1 - 0.3 * prog)
    oy = (src.height - h) / 2
    img = src.crop((int(ox), int(oy), int(ox) + w, int(oy) + h))
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(overlay).rectangle((0, int(h * 0.78), w, h), fill=(*t.bg[:3], 205))
    img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
    d = ImageDraw.Draw(img)
    label = p.get("label", "")
    if label:
        put(d, (w * sb.safe_margin, h * 0.83), label,
            load_font(int(h * 0.045), mono=False), t.fg)
    return img


# ---------------------------------------------------------------- 场景：metric

def draw_metric(scene, local, sb) -> Image.Image:
    t, p = sb.theme, scene.props
    metrics = p.get("metrics", [])
    img = canvas(sb)
    d = ImageDraw.Draw(img)
    r = body_rect(sb)
    header(d, sb, p.get("heading", "关键指标"), p.get("note", ""))
    if not metrics:
        return img
    q = ease_out(local / max(12, scene.frames * 0.6))
    cols = min(len(metrics), 3)
    cells = r.pad(4).split_h(*([1] * cols), gap=18)
    for cell, m in zip(cells, metrics):
        panel(d, sb, cell)
        value = float(m.get("value", 0))
        shown = value * q
        fmt = m.get("format", "{:.0f}")
        try:
            text = fmt.format(shown)
        except Exception:  # noqa: BLE001
            text = f"{shown:.0f}"
        big = fit_font(text + m.get("suffix", ""), cell.w - 30,
                       sb.fs(0.105), mono=False)
        tw = text_w(load_font(big.size, mono=False), text + m.get("suffix", ""))
        put(d, (cell.cx - tw / 2, cell.y + cell.h * 0.30),
            text + m.get("suffix", ""), big, mix(t.accent, t.accent2, 0.4))
        put(d, (cell.cx - text_w(load_font(sb.fs(0.026), mono=False), m.get("label", "")) / 2,
                cell.y + cell.h * 0.66),
            m.get("label", ""), load_font(sb.fs(0.026), mono=False), t.fg)
        d.line((cell.x + 24, cell.y + cell.h * 0.58, cell.x2 - 24, cell.y + cell.h * 0.58),
               fill=mix(t.panel, t.accent, 0.5), width=1)
    return img


DRAWERS = {
    "title": draw_title,
    "code": draw_code,
    "terminal": draw_terminal,
    "chart": draw_chart,
    "flow": draw_flow,
    "compare": draw_compare,
    "text": draw_text_scene,
    "recap": draw_recap,
    "image": draw_image,
    "metric": draw_metric,
}
