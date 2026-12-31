"""成片反推：把一支已出好的 MP4 还原成可编辑需求与分镜。

闭环是「本地出片 → 反推需求 → 改需求 → 出新片」。反推不靠猜画面：
时长、镜头边界、字幕、旁白、说话人、词级时间码本来就在报告与音轨里，
把这些结构化数据还原成两种可编辑格式：

- `spec.json` **精确重建**：帧数、镜头顺序、字幕、旁白逐条对齐
- `brief.json` **近似重建**：需求层描述，方便换配方/换语气/换画幅

丢失的是画面内的 props（图表数值、代码行、指标等）——这些没有被写进
报告，所以按镜头类型补一组可读的默认 props，保证反推出的 spec 直接
`--spec` 就能出片，而不是空画面。这一步会明确标注 `reversed: true`。
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import subprocess

FORMAT_SPEC = "code2video.reversed-spec/1"
FORMAT_BRIEF = "code2video.reversed-brief/1"


def _probe(mp4: str) -> dict:
    out = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries",
        "format=duration,size:stream=index,codec_type,codec_name,width,height,"
        "r_frame_rate,nb_frames,sample_rate,channels",
        "-of", "json", mp4], text=True)
    return json.loads(out)


def _find_report(mp4: str, report: str | None) -> str:
    # --report 有全局默认值，不一定属于这支成片；失效时回退到同名报告
    candidates = [p for p in (report, os.path.splitext(mp4)[0] + "_report.json") if p]
    for p in candidates:
        if os.path.isfile(p):
            return p
    raise FileNotFoundError(f"找不到报告 {candidates[0]}；成片反推需要同名 _report.json")


def _report_dir(rep: dict) -> str | None:
    """报告所在目录（用成片 output 推导），用于就近解析快照里的素材路径。"""
    o = rep.get("output")
    return os.path.dirname(os.path.abspath(str(o))) if o else None


def _segments(rep: dict) -> dict:
    return {s.get("scene_id", ""): s for s in
            rep.get("audio_master", {}).get("segments", [])}


def _default_props(scene: dict, caption: str) -> dict:
    """按镜头类型补一组能直接渲染的默认 props（不伪造原片数据）。"""
    t = scene.get("type", "text")
    if t == "title":
        return {"title": caption[:24], "kicker": "REVERSED FROM VIDEO"}
    if t == "text":
        return {"headline": caption[:36], "typing": True}
    if t == "recap":
        return {"heading": "要点回顾", "points": [caption[:28]]}
    if t == "metric":
        return {"heading": "指标", "metrics": [{"label": "镜头", "value": 1, "suffix": ""}]}
    if t == "chart":
        return {"kind": "bar", "labels": ["A", "B"], "values": [1, 2], "unit": ""}
    if t == "terminal":
        return {"heading": "运行结果", "lines": [caption[:40]]}
    if t == "code":
        return {"mode": "typing", "auto_frames": False}
    if t == "flow":
        return {"nodes": [{"label": caption[:12]}, {"label": "下一阶段"}]}
    if t == "compare":
        return {"before": "BEFORE", "after": caption[:24]}
    return {}


def spec_from_report(rep: dict, *, stem: str = "video",
                     known_types=None) -> dict:
    """报告 -> 完整可渲染 spec（纯函数，可被自检与验收复用）。

    成片若用了插件场景而当前会话没加载该插件，直接写回原 type 会让
    `validate_spec` 拒绝，反推工程也就出不了片。这时降级为 `text`，
    并把原类型记在 props/meta 里，用户装好插件后可自行改回。
    """
    from .spec import scene_types
    from .snapshot import read_snapshot, restore_sources
    known = set(known_types) if known_types is not None else set(scene_types())
    snap = read_snapshot(rep)
    if snap:
        # 无损路径：meta / sources / props 全部来自出片时的原始输入快照
        meta = copy.deepcopy(snap["meta"])
        meta.update({"reversed": FORMAT_SPEC, "lossless": True,
                     "spec_snapshot_sha256": rep["spec_snapshot"].get("sha256", "")})
        sources = restore_sources(snap, _report_dir(rep))
        by_id = {s.get("id", ""): s for s in snap["scenes"]}
    else:
        w, h = (int(x) for x in str(rep["resolution"]).split("x"))
        q = rep.get("audio_master", {})
        meta = {
            "title": rep.get("title", stem),
            "subtitle": rep.get("subtitle", "由成片反推的可编辑分镜"),
            "theme": rep.get("theme", "midnight"),
            "width": w, "height": h, "fps": int(rep["fps"]),
            "bpm": float(rep.get("bpm", 100)),
            "audio": bool(rep.get("audio", True)),
            "audio_style": q.get("music_style", "lofi"),
            "voice": bool(q.get("backend") and q["backend"] != "none"),
            "voice_backend": "local" if q.get("backend") == "local-prosody"
                             else q.get("backend", "auto"),
            "voice_f0": float(q.get("f0_hz", 132.0)),
            "voice_rate": float(q.get("rate", 1.0)),
            "voice_style": q.get("style", "narration"),
            "voice_roles": dict(q.get("voice_roles") or {}),
            "duck_db": float(q.get("duck_db", -9.0)),
            "target_lufs": float(q.get("target_lufs", -16.0)),
            "burn_captions": True,
            "transition": "fade",
            "transition_sec": float(rep.get("transition_sec", 0.45)),
            "karaoke": bool(rep.get("word_timings", {}).get("karaoke_burned", False)),
            "reversed": FORMAT_SPEC, "lossless": False,
        }
        from .provenance import from_report
        pv = from_report(rep)
        if pv:
            meta["provenance"] = copy.deepcopy(pv)
        if rep.get("aspect_label"):
            meta["aspect_label"] = rep["aspect_label"]
        if rep.get("caption_reserve"):
            meta["caption_reserve"] = rep["caption_reserve"]
        if rep.get("theme_tokens"):
            meta["theme_tokens_norm"] = rep["theme_tokens"]
            meta["theme_tokens_hash"] = tokens_hash_from_norm(rep["theme_tokens"])
        sources, by_id = {}, {}
    segs = _segments(rep)
    scenes, unmapped, restored = [], [], 0
    for s in rep.get("scenes", []):
        cap = s.get("caption", "")
        seg = segs.get(s.get("id", ""), {})
        t = s.get("type", "text")
        mapped = t if t in known else "text"
        snap_scene = by_id.get(s.get("id", ""))
        if isinstance(snap_scene, dict):
            props = copy.deepcopy(snap_scene.get("props") or {})
            restored += 1
            # 快照里可能存了其他出片字段（如 duration），不写回反推 spec
        else:
            props = _default_props(s, cap)
        if mapped != t:
            props["_original_type"] = t
            unmapped.append(t)
        scenes.append({
            "id": s["id"], "type": mapped,
            "frames": int(s["end_frame"]) - int(s["start_frame"]),
            "transition_in": s.get("transition_in", "fade"),
            "caption": cap,
            "narration": seg.get("text", ""),
            "speaker": seg.get("speaker", ""),
            "props": props,
        })
    if unmapped:
        meta["unmapped_scene_types"] = sorted(set(unmapped))
    if snap:
        meta["restored_props_scenes"] = restored
    return {"meta": meta, "sources": sources, "scenes": scenes}


def brief_from_report(rep: dict, *, stem: str = "video",
                      known_types=None) -> dict:
    """报告 -> 需求简写（保留可编辑语义，时长/权重为近似）。"""
    from .spec import scene_types
    from .snapshot import read_snapshot
    from .provenance import from_report
    known = set(known_types) if known_types is not None else set(scene_types())
    snap = read_snapshot(rep)
    by_id = {s.get("id", ""): s for s in snap["scenes"]} if snap else {}
    w, h = (int(x) for x in str(rep["resolution"]).split("x"))
    q = rep.get("audio_master", {})
    segs = _segments(rep)
    scenes = rep.get("scenes", [])
    total = max(1, sum(int(s["end_frame"]) - int(s["start_frame"]) for s in scenes))
    out = {
        "title": rep.get("title", stem),
        "subtitle": rep.get("subtitle", "由成片反推，可自由改写"),
        "resolution": f"{w}x{h}",
        "recipe": "custom",
        "duration": float(rep.get("duration_sec", total / int(rep["fps"]))),
        "fps": int(rep["fps"]),
        "bpm": float(rep.get("bpm", 100)),
        "theme": rep.get("theme", "midnight"),
        "music": q.get("music_style", "lofi"),
        "voice": bool(q.get("backend") and q["backend"] != "none"),
        "voice_f0": float(q.get("f0_hz", 132.0)),
        "voice_rate": float(q.get("rate", 1.0)),
        "voice_roles": dict(q.get("voice_roles") or {}),
        "theme_tokens": rep.get("theme_tokens"),
        "reversed": FORMAT_BRIEF,
        "lossless": bool(snap),
        "provenance": (copy.deepcopy(from_report(rep))
                       if from_report(rep) else None),
        "scenes": [],
    }
    unmapped = []
    for s in scenes:
        cap = s.get("caption", "")
        seg = segs.get(s.get("id", ""), {})
        frames = int(s["end_frame"]) - int(s["start_frame"])
        t = s.get("type", "text")
        mapped = t if t in known else "text"
        snap_scene = by_id.get(s.get("id", ""))
        props = (copy.deepcopy(snap_scene.get("props") or {})
                 if isinstance(snap_scene, dict) else _default_props(s, cap))
        if mapped != t:
            props["_original_type"] = t
            unmapped.append(t)
        out["scenes"].append({
            "type": mapped,
            "weight": round(frames / total * len(scenes), 3),
            "caption": cap,
            "narration": seg.get("text", ""),
            "speaker": seg.get("speaker", ""),
            "props": props,
        })
    if unmapped:
        out["unmapped_scene_types"] = sorted(set(unmapped))
    return out


def inspect_video(mp4: str, report: str | None = None) -> dict:
    """只读分析：ffprobe 与报告是否一致，并给出可反推的字段摘要。"""
    mp4 = os.path.abspath(mp4)
    rp = _find_report(mp4, report)
    with open(rp, encoding="utf-8") as f:
        rep = json.load(f)
    pr = _probe(mp4)
    v = next((s for s in pr.get("streams", []) if s.get("codec_type") == "video"), {})
    a = next((s for s in pr.get("streams", []) if s.get("codec_type") == "audio"), {})
    issues = []
    if f"{v.get('width')}x{v.get('height')}" != rep.get("resolution"):
        issues.append("分辨率与报告不一致")
    if v.get("nb_frames") and int(v["nb_frames"]) != int(rep.get("total_frames", 0)):
        issues.append("帧数与报告不一致")
    rate = str(v.get("r_frame_rate", "0/1")).split("/")
    try:
        fps = float(rate[0]) / float(rate[1])
        if abs(fps - int(rep["fps"])) > 0.01:
            issues.append("帧率与报告不一致")
    except (ValueError, ZeroDivisionError, KeyError):
        issues.append("帧率无法解析")
    wt = rep.get("word_timings", {})
    return {
        "mp4": mp4, "report": rp, "ok": not issues, "issues": issues,
        "video": {"codec": v.get("codec_name"), "width": v.get("width"),
                  "height": v.get("height"), "fps": v.get("r_frame_rate"),
                  "frames": v.get("nb_frames")},
        "audio": {"codec": a.get("codec_name"), "sample_rate": a.get("sample_rate"),
                  "channels": a.get("channels")},
        "duration_sec": float(pr.get("format", {}).get("duration", 0)),
        "size_bytes": int(pr.get("format", {}).get("size", 0)),
        "scenes": len(rep.get("scenes", [])),
        "captions": sum(1 for s in rep.get("scenes", []) if s.get("caption")),
        "narration_segments": len(rep.get("audio_master", {}).get("segments", [])),
        "word_count": (wt.get("stats") or {}).get("words", 0),
        "reversible": not issues and bool(rep.get("scenes")),
    }


def tokens_hash_from_norm(norm: dict) -> str:
    from .theme_tokens import tokens_hash
    return tokens_hash(norm)


def _grab(mp4: str, sec: float, path: str) -> bool:
    proc = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", f"{sec:.3f}", "-i", mp4,
         "-frames:v", "1", "-y", path], capture_output=True)
    return proc.returncode == 0 and os.path.isfile(path)


PROJECT_README = '''# 由成片反推的可编辑工程

```bash
# 精确重建：帧数、镜头顺序、字幕、旁白逐条对齐原片
python -m code2video --spec spec.json --out new.mp4 --report new_report.json

# 需求层近似重建：可换配方 / 换语气 / 换画幅
python -m code2video --brief brief.json --plan
python -m code2video --brief brief.json --aspect 9:16 --out vertical.mp4

# 导出 React 工程继续改
python -m code2video --spec spec.json --emit-remotion ./remotion
```

`frames/` 是原片每个镜头中点的参考帧，用来对照反推后重出的画面。
`inspect.json` 记录 ffprobe 与报告的一致性检查、词级字幕数量等摘要。

**精确还原**：时长、镜头边界、字幕、旁白、说话人、画幅、帧率、BPM、主题。
**近似还原**：brief 的 duration/weight（配方会自动补片头/回顾）、音乐风格。
**按类型补默认值**：画面内的 props（图表数值、代码行、指标等）没有写进报告，
`spec.json` 里按镜头类型补了一组可读的默认 props，保证直接能出片，
但**不是原片画面数据的逐项还原**——请对照 `frames/` 自行替换。
'''


def reverse_video(mp4: str, out_dir: str, *, report: str | None = None,
                  grab_frames: bool = True, force: bool = False) -> dict:
    """落盘 spec / brief / 镜头参考帧 / 分析摘要；返回结构摘要。"""
    mp4 = os.path.abspath(mp4)
    root = os.path.abspath(out_dir)
    if os.path.exists(root) and os.listdir(root) and not force:
        raise FileExistsError(f"目录非空: {root}（--force 覆盖）")
    os.makedirs(root, exist_ok=True)
    info = inspect_video(mp4, report)
    if not info["reversible"]:
        raise ValueError(f"成片不可反推: {'; '.join(info['issues']) or '报告缺 scenes'}")
    with open(info["report"], encoding="utf-8") as f:
        rep = json.load(f)
    stem = os.path.splitext(os.path.basename(mp4))[0]
    spec = spec_from_report(rep, stem=stem)
    brief = brief_from_report(rep, stem=stem)

    from .spec import validate_spec
    from .planner import build_storyboard
    from .themes import get_theme
    from .theme_tokens import install_from
    from .provenance import from_report
    install_from(rep)
    spec = validate_spec(spec)
    sb = build_storyboard(spec, get_theme(spec["meta"]["theme"]))
    if sb.total_frames != int(rep["total_frames"]):
        raise ValueError(f"反推帧数 {sb.total_frames} != 原片 {rep['total_frames']}")

    paths = {
        "spec": os.path.join(root, "spec.json"),
        "brief": os.path.join(root, "brief.json"),
        "inspect": os.path.join(root, "inspect.json"),
    }
    with open(paths["spec"], "w", encoding="utf-8") as f:
        json.dump(spec, f, ensure_ascii=False, indent=2)
    with open(paths["brief"], "w", encoding="utf-8") as f:
        json.dump(brief, f, ensure_ascii=False, indent=2)

    frames_dir = os.path.join(root, "frames")
    os.makedirs(frames_dir, exist_ok=True)
    grabbed = 0
    if grab_frames:
        for s in rep["scenes"]:
            sec = (int(s["start_frame"]) + int(s["end_frame"])) / 2 / int(rep["fps"])
            p = os.path.join(frames_dir, f"{s['id']}.png")
            if _grab(mp4, sec, p):
                grabbed += 1

    payload = {**info,
               "spec": paths["spec"], "brief": paths["brief"],
               "frames_dir": frames_dir, "frames_grabbed": grabbed,
               "reversed_scenes": len(spec["scenes"]),
               "reversed_frames": sb.total_frames,
               # 自包含：工程搬走后不再依赖原报告绝对路径
               "segments": rep.get("audio_master", {}).get("segments", []),
               "theme_tokens": rep.get("theme_tokens"),
               "unmapped_scene_types": spec["meta"].get("unmapped_scene_types", []),
               "lossless": bool(spec["meta"].get("lossless")),
               "restored_props_scenes": spec["meta"].get("restored_props_scenes", 0),
               "spec_snapshot_sha256": spec["meta"].get("spec_snapshot_sha256", ""),
               "provenance": copy.deepcopy(from_report(rep)) if from_report(rep) else None,
               "note": ("画面 props 已由出片输入快照无损还原"
                        if spec["meta"].get("lossless")
                        else "历史成片无输入快照，props 为按镜头类型补的默认值，"
                             "非原片画面数据的逐项还原")}
    with open(paths["inspect"], "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    with open(os.path.join(root, "README.md"), "w", encoding="utf-8") as f:
        f.write(PROJECT_README)
    payload["md5"] = hashlib.md5(
        json.dumps(spec, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]
    return payload


def validate_reverse(out_dir: str) -> dict:
    """不重渲也能检查反推产物是否自洽、可编辑。"""
    import tempfile
    from .spec import validate_spec
    from .planner import build_storyboard
    from .themes import get_theme
    from .brief import expand_brief
    from .theme_tokens import install_from
    issues: list[str] = []
    for name in ("spec.json", "brief.json", "inspect.json", "README.md"):
        if not os.path.isfile(os.path.join(out_dir, name)):
            issues.append(f"缺少 {name}")
    if issues:
        return {"ok": False, "issues": issues}
    spec = validate_spec(json.load(open(os.path.join(out_dir, "spec.json"),
                                       encoding="utf-8")))
    brief = json.load(open(os.path.join(out_dir, "brief.json"), encoding="utf-8"))
    insp = json.load(open(os.path.join(out_dir, "inspect.json"), encoding="utf-8"))
    install_from(spec)
    install_from(insp)
    sb = build_storyboard(spec, get_theme(spec["meta"]["theme"]))
    if sb.total_frames != insp["reversed_frames"]:
        issues.append("spec 帧数与反推摘要不一致")
    if len(sb.scenes) != insp["reversed_scenes"]:
        issues.append("spec 镜头数与反推摘要不一致")
    if f"{sb.width}x{sb.height}" != f"{insp['video']['width']}x{insp['video']['height']}":
        issues.append("spec 画幅与原片不一致")
    segs = {s.get("scene_id", ""): s for s in insp.get("segments", [])}
    for s in sb.scenes:
        if s.caption and not str(s.narration or "").strip() and s.id in segs:
            issues.append(f"{s.id} 旁白未还原")
    # brief 必须能被编排引擎展开（近似重建也要可编辑）
    try:
        spec2, info2 = expand_brief(dict(brief))
        if not spec2["scenes"]:
            issues.append("brief 展开后无镜头")
    except Exception as e:  # noqa: BLE001
        issues.append(f"brief 无法展开: {type(e).__name__}: {e}")
    return {"ok": not issues, "issues": issues,
            "scenes": len(sb.scenes), "frames": sb.total_frames,
            "brief_scenes": len(brief["scenes"]),
            "captions": sum(1 for s in sb.scenes if s.caption)}
