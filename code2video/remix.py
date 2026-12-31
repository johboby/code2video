"""成片剪辑编排（remix）：把已有成片当素材库，跨片抽镜头拼成新片。

前几轮打通了「出片 → 无损反推」，但反推出的 spec 只能整支重出或整支改。
用户最初要的是「可复用到各种场景里」的编排程序——最自然的下一步就是
**片段级复用**：从 A 片取封面和数据镜头、从 B 片取结论镜头，重排成 C 片。

一份 remix 清单就是剪辑台：

    {
      "out": "output/remix.mp4",
      "meta": {"title": "合集", "theme": "midnight"},
      "clips": [
        {"video": "output/a.mp4", "scenes": ["cover", "cost"]},
        {"video": "output/b.mp4", "scenes": [
            {"id": "recap", "caption": "新结论"}], "repeat": 2}
      ]
    }

实现要点：
- 镜头内容来自报告的 `spec_snapshot`（v0.20 起所有出片路径自动带快照），
  因此 props / 字幕 / 旁白 / 说话人 **逐镜头无损**；老成片无快照则明确降级标注，
  不假装无损（可用 --attach-snapshot 补挂）。
- id 与 sources 键自动加 clip 前缀，避免跨片冲突；code 场景的 `props.source`
  同步改写，保证源码引用不断。
- 画幅/fps 不一致默认拒绝拼（帧数是绝对值，混 fps 会悄悄改时长），
  主题不一致允许统一但记为 warning。
- 词级时间码、字幕、旁白不复制旧时间轴：新片按新时间线重新生成，
  由渲染器与母带保证确定性。
"""

from __future__ import annotations

import copy
import hashlib
import json
import os

from .reverse import spec_from_report
from .snapshot import read_snapshot
from .spec import validate_spec

FORMAT = "code2video.remix-manifest/1"


def _resolve(p: str, base: str) -> str:
    return p if os.path.isabs(p) else os.path.join(base, p)


def _load_clip(entry: dict, base: str, idx: int) -> dict:
    """读一支成片的报告，还原成可抽镜头的片段描述。"""
    video = os.path.abspath(_resolve(str(entry["video"]), base))
    rp = entry.get("report")
    candidates = [_resolve(str(rp), base)] if rp else []
    candidates.append(os.path.splitext(video)[0] + "_report.json")
    report = next((p for p in candidates if os.path.isfile(p)), None)
    if report is None:
        raise FileNotFoundError(f"clip[{idx}] 找不到报告：{candidates}")
    rep = json.load(open(report, encoding="utf-8"))
    snap = read_snapshot(rep)
    spec = spec_from_report(rep, stem=os.path.splitext(os.path.basename(video))[0])
    return {"video": video, "report": report, "rep": rep, "spec": spec,
            "lossless": bool(spec["meta"].get("lossless")),
            "resolution": rep.get("resolution"), "fps": int(rep["fps"]),
            "theme": rep.get("theme"),
            "scenes": {s["id"]: s for s in spec["scenes"]},
            "sources": dict(spec.get("sources") or {})}


def _pick(clip: dict, entry: dict, idx: int) -> tuple[list[dict], list[str]]:
    """按清单挑选镜头并应用逐场景覆盖，返回 (场景列表, 告警)。"""
    want = entry.get("scenes", "all")
    by_id = clip["scenes"]
    picks, warns = [], []
    if want in (None, "all", "*"):
        items = [{"id": k} for k in by_id]
    elif isinstance(want, list):
        items = [x if isinstance(x, dict) else {"id": str(x)} for x in want]
    else:
        raise ValueError(f"clip[{idx}].scenes 必须是 'all' / id 列表 / 覆盖列表")
    allowed = ("id", "caption", "narration", "duration", "frames",
               "transition_in", "speaker", "props", "type")
    for it in items:
        sid = str(it.get("id", ""))
        if sid not in by_id:
            warns.append(f"clip[{idx}] 镜头 {sid!r} 不存在，已跳过"
                         f"（可用: {', '.join(list(by_id)[:8])}）")
            continue
        s = copy.deepcopy(by_id[sid])
        for k, v in it.items():
            if k == "id":
                continue
            if k not in allowed:
                warns.append(f"clip[{idx}].{sid} 忽略不支持的覆盖字段 {k!r}")
                continue
            if k == "props" and isinstance(v, dict):
                s["props"] = {**(s.get("props") or {}), **v}
            elif k in ("duration", "frames"):
                # spec 里 frames 优先于 duration，覆盖其一必须删掉另一个
                s.pop("frames" if k == "duration" else "duration", None)
                s[k] = v
            else:
                s[k] = v
        picks.append(s)
    return picks, warns


def remix(manifest: dict, *, base_dir: str = ".") -> dict:
    """剪辑清单 -> 完整可渲染 spec + 逐镜头来源审计（纯计算，不出片）。"""
    base = os.path.abspath(base_dir)
    clips = manifest.get("clips") or []
    issues: list[str] = []
    warnings: list[str] = []
    if not clips:
        return {"ok": False, "issues": ["manifest.clips 为空"], "warnings": [],
                "origins": [], "clips": []}

    loaded = []
    for i, e in enumerate(clips):
        if not isinstance(e, dict) or not e.get("video"):
            issues.append(f"clip[{i}] 缺 video")
            continue
        try:
            loaded.append(_load_clip(e, base, i))
        except Exception as exc:  # noqa: BLE001
            issues.append(f"clip[{i}] 读取失败: {type(exc).__name__}: {exc}")
    if issues:
        return {"ok": False, "issues": issues, "warnings": warnings,
                "origins": [], "clips": []}

    # 画幅 / fps 一致性：frames 是绝对帧数，混 fps 会悄悄改镜头时长
    dims = {(c["resolution"], c["fps"]) for c in loaded}
    if len(dims) > 1 and not manifest.get("allow_mismatch"):
        return {"ok": False,
                "issues": [f"素材画幅/帧率不一致 {sorted(map(str, dims))}；"
                           "请统一后重出片，或显式写 allow_mismatch=true"],
                "warnings": warnings, "origins": [], "clips": []}
    if len(dims) > 1:
        warnings.append(f"allow_mismatch 已开启，按首个素材的画幅/帧率统一：{dims}")

    first = loaded[0]
    meta = copy.deepcopy(first["spec"]["meta"])
    # 反推标记不继承到新片
    for k in ("reversed", "lossless", "spec_snapshot_sha256",
              "restored_props_scenes", "unmapped_scene_types"):
        meta.pop(k, None)
    meta.update(copy.deepcopy(manifest.get("meta") or {}))

    keep_ids = bool(manifest.get("keep_ids"))
    scenes: list[dict] = []
    origins: list[dict] = []
    sources: dict = {}
    seen_ids: set[str] = set()
    clip_audit = []

    for i, (c, e) in enumerate(zip(loaded, clips)):
        picks, warns = _pick(c, e, i)
        warnings.extend(warns)
        times = max(1, min(20, int(e.get("repeat", 1))))
        # sources 键冲突：加 clip 前缀，并同步改场景里的 source 引用
        keymap = {}
        for k, v in c["sources"].items():
            nk = k if (i == 0 or k not in sources) else f"c{i}_{k}"
            keymap[k] = nk
            if nk != k:
                warnings.append(f"clip[{i}] sources 键 {k!r} 冲突，改用 {nk!r}")
            sources[nk] = copy.deepcopy(v)
        for rep_i in range(times):
            for s in picks:
                d = copy.deepcopy(s)
                orig_id = d["id"]
                if keep_ids:
                    if orig_id in seen_ids:
                        d["id"] = f"c{i}_{orig_id}"
                else:
                    d["id"] = f"c{i}_{orig_id}"
                if d["id"] in seen_ids:
                    d["id"] = f"{d['id']}_r{rep_i}"
                seen_ids.add(d["id"])
                if isinstance(d.get("props"), dict):
                    sk = d["props"].get("source")
                    if sk in keymap and keymap[sk] != sk:
                        d["props"]["source"] = keymap[sk]
                # 时间轴重排：只有新片第一镜不转场，其余沿用各自原转场
                if not scenes:
                    d["transition_in"] = "none"
                scenes.append(d)
                origins.append({"scene_id": d["id"], "origin_scene_id": orig_id,
                                "clip": i, "video": os.path.basename(c["video"]),
                                "lossless": c["lossless"], "repeat": rep_i})
        clip_audit.append({"clip": i, "video": os.path.basename(c["video"]),
                           "lossless": c["lossless"], "picked": len(picks),
                           "repeat": times, "available": len(c["scenes"]),
                           "resolution": c["resolution"], "fps": c["fps"]})

    if not scenes:
        issues.append("没有选中任何镜头")
        return {"ok": False, "issues": issues, "warnings": warnings,
                "origins": [], "clips": clip_audit}
    if len({c["theme"] for c in loaded}) > 1:
        warnings.append(f"素材主题不同 {sorted({c['theme'] for c in loaded})}，"
                        f"新片统一为 {meta.get('theme')}")
    if not all(c["lossless"] for c in loaded):
        warnings.append("部分素材无出片输入快照（有损反推），画面 props 为默认值；"
                        "可用 --attach-snapshot 补挂后再剪辑")

    spec = {"meta": meta, "sources": sources, "scenes": scenes}
    try:
        spec = validate_spec(spec)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "issues": [f"组合后 spec 校验失败: {exc}"],
                "warnings": warnings, "origins": origins, "clips": clip_audit}

    fps = int(meta["fps"])
    frames = sum(max(1, int(s.get("frames", round(float(s.get("duration", 3.0)) * fps))))
                 for s in scenes)
    audit = {
        "format": FORMAT,
        "ok": True, "issues": issues, "warnings": warnings,
        "origins": origins, "clips": clip_audit,
        "scenes": len(scenes), "frames": frames,
        "duration_sec": round(frames / fps, 2),
        "lossless": all(c["lossless"] for c in loaded),
        "id_prefix": not keep_ids,
        "sources": len(sources),
        "spec_sha256": hashlib.sha256(json.dumps(
            spec, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16],
        "note": "镜头内容按报告的输入快照还原；词级时间码/字幕/旁白按新时间线重新生成",
    }
    # 谱系随 spec 走：反推、再出片、再剪辑一代都不会丢第一代来源。
    # spec_sha256 用「未写 provenance 的基线 spec」做锚点，避免自引用哈希。
    from .provenance import build_provenance
    spec["meta"]["provenance"] = build_provenance(
        loaded, audit, spec_sha256=audit["spec_sha256"])
    return {**audit, "spec": spec}


def load_manifest(path: str) -> tuple[dict, str]:
    """读清单并返回 (manifest, 清单所在目录)。"""
    p = os.path.abspath(path)
    return json.load(open(p, encoding="utf-8")), os.path.dirname(p)


def write_spec(spec: dict, path: str) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(spec, f, ensure_ascii=False, indent=2)
    return os.path.abspath(path)
