"""字幕导出：SRT（镜级）、ASS 卡拉OK（词级）、词级时间码 JSON。

ASS 的 `\\k` 标签让播放器按时间逐词变色；词级 JSON 可直接被
Remotion / Web 播放器 / 剪辑工具消费，是「Video as Code → 别的工具链」的出口。
"""

from __future__ import annotations

import json
import os

from .word_timing import timing_stats


def _ts(sec: float) -> str:
    ms = int(round(sec * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _ass_ts(sec: float) -> str:
    cs = int(round(sec * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h:d}:{m:02d}:{s:02d}.{cs:02d}"


def caption_at(sb, index: int) -> str:
    for s in sb.scenes:
        if s.start <= index < s.end:
            return s.caption or ""
    return ""


def write_srt(sb, path: str) -> dict:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    lines, count = [], 0
    for s in sb.scenes:
        if not s.caption:
            continue
        count += 1
        lines += [
            str(count),
            f"{_ts(s.start / sb.fps)} --> {_ts(s.end / sb.fps)}",
            s.caption,
            "",
        ]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return {"path": os.path.abspath(path), "cues": count}


def _esc(s: str) -> str:
    return s.replace("\\", "").replace("{", "(").replace("}", ")")


def write_ass(sb, path: str, timings: list[dict]) -> dict:
    """词级时间码 -> ASS 卡拉OK 字幕（每个词一个 \\k 段）。"""
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    w, h = sb.width, sb.height
    size = max(18, int(min(w, h) * 0.045))
    margin_v = max(20, int(h * 0.095))
    head = [
        "[Script Info]", "ScriptType: v4.00+",
        f"PlayResX: {w}", f"PlayResY: {h}", "WrapStyle: 2",
        "ScaledBorderAndShadow: yes", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
        "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
        "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Default,WenQuanYi Micro Hei,{size},&H00FFFFFF,&H0000A0FF,"
        f"&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,2,1,2,30,30,{margin_v},1",
        "", "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    lines = list(head)
    count = 0
    for t in timings:
        if not t["words"]:
            continue
        parts = []
        for word in t["words"]:
            cs = max(1, int(round((word["end_sec"] - word["start_sec"]) * 100)))
            parts.append(f"{{\\k{cs}}}{_esc(word['text'])}")
        text = "".join(parts)
        lines.append(f"Dialogue: 0,{_ass_ts(t['start_sec'])},{_ass_ts(t['end_sec'])},"
                     f"Default,,0,0,0,,{text}")
        count += 1
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return {"path": os.path.abspath(path), "cues": count,
            "words": sum(len(t["words"]) for t in timings),
            "format": "ass-karaoke"}


def write_words_json(path: str, timings: list[dict], *, fps: int = 30,
                     resolution: str = "") -> dict:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    data = {
        "format": "code2video.word-timings/1",
        "fps": fps, "resolution": resolution,
        "source": "prosody-plan (deterministic, no ASR)",
        "stats": timing_stats(timings),
        "segments": timings,
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return {"path": os.path.abspath(path),
            "words": data["stats"]["words"]}
