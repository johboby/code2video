from __future__ import annotations

import hashlib
import io
import os

from PIL import Image

from .layout import ease
from .planner import Storyboard
from .renderer_compat import load_font, mix, put, text_w  # 兼容旧引用
from .scenes import DRAWERS, caption_bar
from .subtitle import caption_at
from .transitions import compose


def scene_at(sb: Storyboard, index: int):
    for i, s in enumerate(sb.scenes):
        if s.start <= index < s.end:
            return s, index - s.start, i
    s = sb.scenes[-1]
    return s, s.frames - 1, len(sb.scenes) - 1


def render_scene_frame(scene, local: int, sb: Storyboard) -> Image.Image:
    return DRAWERS[scene.type](scene, local, sb)


def render_frame_image(index: int, sb: Storyboard) -> Image.Image:
    """帧的纯函数：相同 (index, storyboard) 永远得到相同像素。"""
    scene, local, si = scene_at(sb, index)
    cur = render_scene_frame(scene, local, sb)

    # 跨场景转场：上一镜头末帧 + 当前镜头首帧，按帧号确定性合成
    if scene.transition_frames > 0 and local < scene.transition_frames and si > 0:
        prev = sb.scenes[si - 1]
        prev_img = render_scene_frame(prev, prev.frames - 1, sb)
        seed = int.from_bytes(hashlib.blake2b(scene.id.encode(), digest_size=4).digest(), "big")
        cur = compose(prev_img, cur, scene.transition_in,
                      local / scene.transition_frames, seed, sb.theme.accent)

    # 开场轻微淡入，避免首帧硬切
    if scene.start == 0 and local < sb.fade_frames:
        a = ease(local / sb.fade_frames)
        cur = Image.blend(Image.new("RGB", (sb.width, sb.height), sb.theme.bg), cur, a)

    cap = caption_at(sb, index)
    hi = ""
    if sb.meta.get("karaoke") and sb.meta.get("_word_timings"):
        from .word_timing import highlight_at, segment_at
        timings = sb.meta["_word_timings"]
        sec = index / sb.fps
        hi = highlight_at(timings, sec)
        seg = segment_at(timings, sec)
        if seg:
            # 高亮词来自朗读文本，字幕也切成朗读文本，避免"说 A 显 B"
            cap = seg["spoken_text"]
    caption_bar(cur, sb, cap, hi)
    return cur


def render_frame(index: int, sb: Storyboard) -> bytes:
    buf = io.BytesIO()
    render_frame_image(index, sb).save(buf, format="JPEG", quality=90,
                                       subsampling=2, optimize=False)
    return buf.getvalue()


def render_still(index: int, sb: Storyboard, path: str) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    render_frame_image(min(index, sb.total_frames - 1), sb).save(path)
    return path
