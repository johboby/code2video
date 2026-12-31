"""给已有成片补词级时间码：不重渲画面，只按报告重建韵律规划。

因为语音本来就是确定性合成的，从报告里的分镜与旁白文本可以**精确重算**
每个音节的时间码，再导出 ASS/JSON 并回填报告。外部音轨或 edge 后端合成的
片子没有韵律规划可依，会明确拒绝而不是猜测。
"""

from __future__ import annotations

import json
import os
from types import SimpleNamespace

from .mix import build_narration
from .subtitle import write_ass, write_words_json
from .voice import VoiceConfig
from .word_timing import timing_stats


def _mini_storyboard(rep: dict):
    q = rep["audio_master"]
    fps = int(rep["fps"])
    seg_by_id = {x["scene_id"]: x for x in q.get("segments", [])}
    scenes = []
    for s in rep["scenes"]:
        seg = seg_by_id.get(s["id"], {})
        scenes.append(SimpleNamespace(
            id=s["id"], type=s.get("type", "text"),
            start=int(s["start_frame"]), end=int(s["end_frame"]),
            frames=int(s["end_frame"]) - int(s["start_frame"]),
            transition_in=s.get("transition_in", "fade"),
            transition_frames=int(s.get("transition_frames", 0)),
            props={},
            narration=seg.get("text", ""), caption=s.get("caption", ""),
            speaker=seg.get("speaker", "")))
    w, h = (int(x) for x in rep["resolution"].split("x"))
    from .themes import get_theme
    from .theme_tokens import install_from
    install_from(rep)
    return SimpleNamespace(
        total_frames=int(rep["total_frames"]), fps=fps, scenes=scenes,
        meta={"voice_roles": q.get("voice_roles") or {},
              "title": rep.get("title", ""), "subtitle": rep.get("subtitle", ""),
              "aspect_label": rep.get("aspect_label", "")},
        width=w, height=h,
        theme=get_theme(rep.get("theme", "midnight")),
        bpm=float(rep.get("bpm", 100)),
        burn_captions=True, safe_margin=0.075,
    )


def export_word_timings(mp4: str, report_path: str | None = None) -> dict:
    """补算并落盘 <stem>_words.json / <stem>.ass，回填报告；返回摘要。"""
    mp4 = os.path.abspath(mp4)
    rp = os.path.abspath(report_path or (os.path.splitext(mp4)[0] + "_report.json"))
    with open(rp, encoding="utf-8") as f:
        rep = json.load(f)
    from .theme_tokens import install_from
    install_from(rep)
    q = rep["audio_master"]
    if q.get("backend") != "local-prosody":
        raise ValueError(f"后端 {q.get('backend')!r} 不是本地韵律合成，"
                         "无韵律规划可依，无法生成精确词级时间码")
    sb = _mini_storyboard(rep)
    cfg = VoiceConfig(backend="local", f0=float(q["f0_hz"]),
                      rate=float(q["rate"]), style=q.get("style", "narration"))
    _, segments, warnings, _, _, _ = build_narration(sb, cfg)
    timings = [x.timing for x in segments if x.timing]
    stem = os.path.splitext(mp4)[0]
    wj = write_words_json(stem + "_words.json", timings, fps=sb.fps,
                          resolution=rep["resolution"])
    ass = write_ass(sb, stem + ".ass", timings)
    stats = timing_stats(timings)
    rep["word_timings"] = {"json": wj, "ass": ass, "stats": stats,
                           "karaoke_burned": False, "rebuilt": True}
    q["word_timings"] = timings
    q["word_timing_stats"] = stats
    with open(rp, "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False, indent=2)
    return {"report": rp, "stats": stats, "ass": ass["path"],
            "json": wj["path"], "warnings": warnings}
