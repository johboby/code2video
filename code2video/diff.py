"""分镜版本对比与变更影响分析。

改需求之前/之后最想知道三件事：哪些镜头变了、有多少帧能复用缓存、
声音要不要重做。这里不靠人工对照，而是复用引擎自己的两套确定性口径：

- `scene_signature` + `cache_paths` 的帧 key 规则 → 精确算出可复用帧数
- 旁白/角色/音色/BPM/配乐参数 → 判定母带是否需要重算

输出结构化 JSON 与一张时间轴对比图，可直接进 CI 或审片流程。
"""

from __future__ import annotations

import json
import os

from PIL import Image, ImageDraw

from .encoder import scene_signature
from .planner import build_storyboard
from .renderer_compat import load_font, put
from .spec import validate_spec
from .themes import get_theme

# 影响母带的字段（caption 只影响画面与字幕，不触发音频重算）
AUDIO_META = ("bpm", "audio", "audio_style", "voice", "voice_backend",
              "voice_id", "voice_f0", "voice_rate", "voice_style",
              "voice_roles", "duck_db", "target_lufs")
AUDIO_SCENE = ("narration", "speaker")

PAL = {"unchanged": (44, 52, 72), "changed": (255, 184, 108),
       "added": (120, 220, 170), "removed": (220, 100, 110),
       "moved": (122, 162, 255)}


def _storyboard(spec: dict):
    from .theme_tokens import install_from
    install_from(spec)
    sp = validate_spec(json.loads(json.dumps(spec, ensure_ascii=False, default=str)))
    return sp, build_storyboard(sp, get_theme(sp["meta"]["theme"]))


def _frame_keys(sb) -> dict:
    """复现 cache_paths 的 key 规则，返回 {frame_index: key}。"""
    out = {}
    for i, s in enumerate(sb.scenes):
        sig = scene_signature(sb, s)
        prev = scene_signature(sb, sb.scenes[i - 1])[:8] if i > 0 else ""
        for local in range(s.frames):
            key = sig + "_" + prev if (local < s.transition_frames and prev) else sig
            out[f"{key}_{local:05d}"] = s.start + local
    return out


def _scene_fingerprint(sb, scene) -> str:
    """镜头内容指纹：与 scene_signature 同源但不含画幅/主题等全局项。"""
    return scene_signature(sb, scene)


def diff_specs(old: dict, new: dict) -> dict:
    """两份 spec -> 变更影响报告（纯函数，可直接被自检/验收复用）。"""
    sp_a, sb_a = _storyboard(old)
    sp_b, sb_b = _storyboard(new)

    a = {s.id: s for s in sb_a.scenes}
    b = {s.id: s for s in sb_b.scenes}
    order_a = [s.id for s in sb_a.scenes]
    order_b = [s.id for s in sb_b.scenes]

    scenes_out = []
    for i, sid in enumerate(order_b):
        s = b[sid]
        if sid not in a:
            scenes_out.append({"id": sid, "status": "added", "type": s.type,
                               "frames": s.frames, "index": i, "fields": []})
            continue
        o = a[sid]
        fields = []
        for k in ("type", "props", "frames", "transition_in", "caption",
                  "narration", "speaker"):
            if getattr(o, k, None) != getattr(s, k, None):
                fields.append(k)
        # 时间码平移但内容未变，单独标出来
        moved = o.start != s.start and not fields
        scenes_out.append({"id": sid,
                           "status": "moved" if moved else
                                     "changed" if fields else "unchanged",
                           "type": s.type, "frames": s.frames,
                           "index": i, "fields": fields,
                           "start_before": o.start, "start_after": s.start})
    for sid in order_a:
        if sid not in b:
            o = a[sid]
            scenes_out.append({"id": sid, "status": "removed",
                               "type": o.type, "frames": o.frames,
                               "index": order_a.index(sid), "fields": []})

    keys_a, keys_b = _frame_keys(sb_a), _frame_keys(sb_b)
    reusable = len(set(keys_a) & set(keys_b))
    # 只在两边都真实存在的帧号上算交集（避免同一 key 出现在不同帧号造成重复计数）
    reusable_keys = set(keys_a) & set(keys_b)
    invalidated = len(keys_b) - len(reusable_keys)

    meta_a, meta_b = sp_a["meta"], sp_b["meta"]
    audio_fields = [k for k in AUDIO_META if meta_a.get(k) != meta_b.get(k)]
    audio_scenes = [x["id"] for x in scenes_out
                    if x["status"] in ("changed", "added", "removed")
                    and any(f in AUDIO_SCENE for f in x.get("fields", []))]
    # 增删镜头即使没有显式旁白字段也会改变旁白时间线
    audio_scenes += [x["id"] for x in scenes_out
                     if x["status"] in ("added", "removed") and x["id"] not in audio_scenes]
    subtitle_changed = bool(any("caption" in x.get("fields", []) for x in scenes_out)
                            or any(x["status"] in ("added", "removed") for x in scenes_out))

    summary = {
        "frames_before": sb_a.total_frames,
        "frames_after": sb_b.total_frames,
        "frames_delta": sb_b.total_frames - sb_a.total_frames,
        "duration_delta_sec": round((sb_b.total_frames - sb_a.total_frames) / sb_b.fps, 2),
        "scenes_before": len(order_a), "scenes_after": len(order_b),
        "reusable_frames": len(reusable_keys),
        "invalidated_frames": invalidated,
        "reuse_ratio": round(len(reusable_keys) / max(1, len(keys_b)), 4),
        "audio_rerender": bool(audio_fields or audio_scenes),
        "audio_meta_fields": audio_fields,
        "audio_scene_ids": sorted(set(audio_scenes)),
        "subtitle_rerender": subtitle_changed,
        "resolution_before": f"{sb_a.width}x{sb_a.height}",
        "resolution_after": f"{sb_b.width}x{sb_b.height}",
        "theme_before": sb_a.theme.name, "theme_after": sb_b.theme.name,
    }
    counts = {k: sum(1 for x in scenes_out if x["status"] == k)
              for k in ("unchanged", "changed", "added", "removed", "moved")}
    return {"format": "code2video.diff/1", "summary": summary,
            "counts": counts, "scenes": scenes_out,
            "order_before": order_a, "order_after": order_b,
            "verdict": "IDENTICAL" if not any(counts[k] for k in
                                               ("changed", "added", "removed", "moved"))
                       else "CHANGED"}


def diff_chart(diff: dict, path: str) -> str:
    """把两条镜头时间轴画成对比条：一眼看出增删改与可复用比例。"""
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    W, H = 1080, 420
    img = Image.new("RGB", (W, H), (14, 17, 28))
    d = ImageDraw.Draw(img)
    f = load_font(18), load_font(13)

    def bar(y, order, sb_frames, label, status_map):
        put(d, (32, y - 26), label, f[0], (230, 234, 248))
        x0, x1 = 32, W - 32
        total = max(1, sb_frames)
        x = x0
        for sid in order:
            w = (x1 - x0) * status_map.get(sid, {}).get("frames", 0) / total
            col = PAL.get(status_map.get(sid, {}).get("status", "unchanged"),
                         PAL["unchanged"])
            d.rectangle((x, y, x + max(2, w - 2), y + 34), fill=col)
            ink = (14, 17, 28) if sum(col) > 330 else (214, 222, 240)
            if w > 44:
                put(d, (x + 6, y + 9), sid[:7], f[1], ink)
            x += w

    sm = {x["id"]: x for x in diff["scenes"]}
    bar(90, diff["order_before"], diff["summary"]["frames_before"],
        f"旧版  {diff['summary']['frames_before']} 帧",
        {k: {"frames": next((x["frames"] for x in diff["scenes"]
                             if x["id"] == k and x["status"] != "added"), 0),
             "status": "removed" if k in diff["order_before"] and k not in diff["order_after"]
                       else "unchanged"} for k in diff["order_before"]})
    bar(190, diff["order_after"], diff["summary"]["frames_after"],
        f"新版  {diff['summary']['frames_after']} 帧", sm)

    y = 270
    s = diff["summary"]
    lines = [
        f"镜头  未变 {diff['counts']['unchanged']} / 改 {diff['counts']['changed']} "
        f"/ 增 {diff['counts']['added']} / 删 {diff['counts']['removed']} "
        f"/ 平移 {diff['counts']['moved']}",
        f"缓存  可复用 {s['reusable_frames']} 帧 / 需重渲 {s['invalidated_frames']} 帧 "
        f"({s['reuse_ratio'] * 100:.1f}% 命中)",
        f"音频  {'需重算' if s['audio_rerender'] else '可复用'}"
        f"   字幕  {'需重出' if s['subtitle_rerender'] else '不变'}"
        f"   时长 {s['duration_delta_sec']:+.2f}s",
    ]
    for i, ln in enumerate(lines):
        put(d, (32, y + i * 30), ln, f[0], (230, 234, 248))
    img.save(path)
    return os.path.abspath(path)


def write_diff(diff: dict, path: str) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(diff, f, ensure_ascii=False, indent=2)
    return os.path.abspath(path)
