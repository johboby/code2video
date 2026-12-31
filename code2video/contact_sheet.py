"""分镜联系表：把一支成片按镜头抽帧拼成一张可审片的总览图。

用途：出片前/出片后快速检查「镜头顺序、画面类型、字幕、说话人」是否编排对，
不必逐段拖进度条。纯 Pillow + FFmpeg，确定性、无额外依赖。
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile

from PIL import Image, ImageDraw

from .renderer_compat import load_font, put, text_w
from .themes import get_theme

BG = (14, 17, 28)
PANEL = (23, 27, 42)
FG = (230, 234, 248)
DIM = (124, 133, 160)
ACCENT = (122, 162, 255)
ACCENT2 = (255, 184, 108)


def _grab(mp4: str, sec: float, path: str) -> bool:
    proc = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", f"{sec:.3f}", "-i", mp4,
         "-frames:v", "1", "-y", path],
        capture_output=True,
    )
    return proc.returncode == 0 and os.path.isfile(path)


def _ellipsis(d, text: str, font, max_w: float) -> str:
    if text_w(font, text) <= max_w:
        return text
    out = ""
    for c in text:
        if text_w(font, out + c + "…") > max_w:
            break
        out += c
    return out + "…"


def render_contact_sheet(mp4: str, report: str | None = None,
                         out_png: str | None = None, *, cols: int = 3,
                         cell_w: int = 420) -> str:
    """按 report.scenes 的中点抽帧，拼成带标注的网格图。"""
    mp4 = os.path.abspath(mp4)
    rep_path = report or (os.path.splitext(mp4)[0] + "_report.json")
    with open(rep_path, encoding="utf-8") as f:
        rep = json.load(f)
    from .theme_tokens import install_from
    install_from(rep)
    scenes = rep.get("scenes", [])
    if not scenes:
        raise ValueError(f"报告里没有 scenes: {rep_path}")
    out_png = os.path.abspath(out_png or (os.path.splitext(mp4)[0] + "_contact.png"))
    os.makedirs(os.path.dirname(out_png) or ".", exist_ok=True)

    theme = get_theme(rep.get("theme", "midnight"))
    label_font = load_font(15, mono=False)
    small_font = load_font(13, mono=False)
    head_font = load_font(23, mono=False)
    foot_font = load_font(15, mono=False)

    cells = []
    with tempfile.TemporaryDirectory(prefix="c2v_sheet_") as td:
        for i, sc in enumerate(scenes):
            t = (float(sc.get("start_sec", 0)) + float(sc.get("end_sec", 0))) / 2
            p = os.path.join(td, f"f{i:03d}.png")
            img = None
            if _grab(mp4, t, p):
                try:
                    img = Image.open(p).convert("RGB")
                except Exception:  # noqa: BLE001
                    img = None
            if img is None:
                img = Image.new("RGB", (640, 360), theme.bg)
            ratio = img.height / img.width
            cell_h = int(cell_w * ratio)
            img = img.resize((cell_w, cell_h), Image.LANCZOS)
            cells.append((sc, img, cell_h))

    # 统一 cell 高度（不同画幅混用时以第一格为准）
    img_h = cells[0][2]
    bar_h = 66
    gap = 14
    rows = (len(cells) + cols - 1) // cols
    head_h, foot_h = 64, 52
    W = cols * cell_w + (cols + 1) * gap
    H = head_h + rows * (img_h + bar_h) + (rows + 1) * gap + foot_h
    sheet = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(sheet)

    name = os.path.basename(mp4)
    put(d, (gap, 18), f"分镜联系表 · {name}", head_font, FG)
    put(d, (gap, 46), f"{rep.get('duration_sec', 0)}s · {len(scenes)} 镜头 · "
        f"{rep.get('resolution','')} · theme={rep.get('theme','')} · "
        f"音轨={bool(rep.get('audio'))}", small_font, DIM)

    for i, (sc, img, _) in enumerate(cells):
        c, r = i % cols, i // cols
        x = gap + c * (cell_w + gap)
        y = head_h + gap + r * (img_h + bar_h + gap)
        sheet.paste(img, (x, y))
        d.rectangle((x, y + img_h, x + cell_w, y + img_h + bar_h), fill=PANEL)
        dur = float(sc.get("end_sec", 0)) - float(sc.get("start_sec", 0))
        tag = f"{i+1:02d} · {sc.get('type','?')} · {dur:.2f}s"
        put(d, (x + 10, y + img_h + 7), tag, label_font, ACCENT)
        spk = sc.get("speaker") or ""
        if spk:
            tw = text_w(label_font, tag)
            put(d, (x + 14 + tw, y + img_h + 7), f"[{spk}]", label_font, ACCENT2)
        cap = _ellipsis(d, str(sc.get("caption", "")), small_font, cell_w - 20)
        put(d, (x + 10, y + img_h + 32), cap or "(无字幕)", small_font, FG)
        put(d, (x + 10, y + img_h + 49),
            f"{sc.get('start_sec',0):.2f} → {sc.get('end_sec',0):.2f}s  ·  "
            f"{sc.get('transition_in','')}", small_font, DIM)

    foot_y = H - foot_h + 12
    q = rep.get("audio_master", {})
    put(d, (gap, foot_y),
        f"旁白 {q.get('speech_sec',0)}s / 覆盖 {q.get('speech_coverage_pct',0)}% · "
        f"响度 {q.get('integrated_lufs',0)} LUFS · 角色 {q.get('speakers_used') or '单声'} · "
        f"确定性 {rep.get('deterministic')}/{rep.get('audio_deterministic')}",
        foot_font, DIM)
    sheet.save(out_png)
    return out_png
