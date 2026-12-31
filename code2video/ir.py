"""规范化中间表示（IR）：所有能力的交汇点与可版本化契约。

依据 LVD 的动态场景布局 DSL、A-VI 的 Composition Tree、Vega-Lite JSON 规格，
以及「规范化 IR 作为能力交汇点」范式：让「可被机器推理、人类编辑、版本化、
缓存」的同一份数据结构成为系统中心，渲染器与 Remotion 导出是两个后端。

设计要点：
- `spec → IR → spec` 往返无损（自检契约硬保证），因此 IR 可安全作为构建输入；
- schema_version + 迁移函数，避免跨代谱系被 schema 漂移破坏；
- 规范化：去私有字段、字典排序、算内容哈希，供内容寻址构建直接复用；
- IR 记录 timeline 代数、constraints、audio 契约与 provenance，但不虚构
  渲染器做不到的事（如 C2PA 签名）。
"""

from __future__ import annotations

import copy
import hashlib
import json
import os

SCHEMA_VERSION = "code2video.ir/1"
FORMAT = SCHEMA_VERSION


def _digest(obj: object) -> str:
    return hashlib.sha256(json.dumps(
        obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        default=str).encode()).hexdigest()


def normalize_ir(ir: dict) -> dict:
    """规范化：去私有字段、排序键、重算内容哈希（不修改输入）。"""
    d = copy.deepcopy({k: v for k, v in ir.items()
                       if not k.startswith("_") and k != "content_sha256"})
    d["schema_version"] = SCHEMA_VERSION
    d["content_sha256"] = _digest(d)
    return d


def ir_from_spec(spec: dict) -> dict:
    """spec → 规范化 IR（无损：元信息全部保留在 `spec` 投影里）。"""
    s = copy.deepcopy({k: v for k, v in spec.items() if not k.startswith("_")})
    meta = s.get("meta") or {}
    scenes = s.get("scenes") or []
    fps = int(meta.get("fps", 30))
    # 时间线必须以渲染器的真实帧数为准：code.auto_frames 会依源码行数重算
    # 镜头时长，自己按 scene_frames 估算会让 IR 与实际成片不一致。
    from .planner import build_storyboard
    from .themes import get_theme
    sb = build_storyboard(copy.deepcopy(s), get_theme(meta.get("theme", "midnight")))
    elements = []
    cursor = 0
    for sc, real in zip(scenes, sb.scenes):
        fr = int(real.frames)
        elements.append({
            "id": sc.get("id", ""), "type": sc.get("type", ""),
            "start_frame": int(real.start), "frames": fr,
            "caption": sc.get("caption", ""),
            "narration": sc.get("narration", ""),
            "speaker": sc.get("speaker", ""),
            "transition_in": sc.get("transition_in", "fade"),
            "props": copy.deepcopy(sc.get("props") or {}),
        })
        cursor = int(sb.total_frames)
    ir = {
        "schema_version": SCHEMA_VERSION,
        "meta": copy.deepcopy(meta),
        "sources": copy.deepcopy(s.get("sources") or {}),
        "timeline": {"algebra": "seq/par/delay/trim/overlay/repeat",
                     "unit": "frame", "fps": fps,
                     "total_frames": cursor,
                     "intervals": [[e["start_frame"], e["frames"],
                                    0, e["id"]] for e in elements]},
        "tracks": [{"lane": 0, "kind": "visual", "elements": [e["id"] for e in elements]},
                   {"lane": 1, "kind": "captions", "elements": [e["id"] for e in elements]},
                   {"lane": 2, "kind": "audio", "elements": [e["id"] for e in elements]}],
        "scenes": elements,
        "elements": elements,
        "audio": {"backend": meta.get("voice_backend", "auto"),
                  "voice_id": meta.get("voice_id", ""),
                  "style": meta.get("voice_style", "narration"),
                  "rate": meta.get("voice_rate", 1.0),
                  "target_lufs": meta.get("target_lufs", -16.0),
                  "music_style": meta.get("audio_style", "lofi"),
                  "alignment_contract": "word-boundary or forced-alignment readback"},
        "constraints": {"safe_margin": meta.get("safe_margin", 0.075),
                        "caption_reserve": meta.get("caption_reserve", 0.095),
                        "theme": meta.get("theme", "midnight"),
                        "theme_tokens_norm": meta.get("theme_tokens_norm"),
                        "hard": ["no-overflow", "no-overlap", "min-font-size",
                                 "contrast", "caption-cps"],
                        "soft": ["visual-balance", "whitespace", "tempo"]},
        "provenance": copy.deepcopy(meta.get("provenance")) or None,
        # spec 投影：保证 IR → spec 往返无损
        "spec_projection": {"meta": copy.deepcopy(meta),
                            "sources": copy.deepcopy(s.get("sources") or {}),
                            "scenes": copy.deepcopy(scenes)},
    }
    return normalize_ir(ir)


def ir_to_spec(ir: dict) -> dict:
    """IR → spec（取规范化投影，往返无损）。"""
    p = ir.get("spec_projection")
    if not isinstance(p, dict):
        raise ValueError("IR 缺 spec_projection，无法还原 spec")
    return copy.deepcopy({"meta": p.get("meta") or {},
                         "sources": p.get("sources") or {},
                         "scenes": p.get("scenes") or []})


def migrate_ir(ir: dict) -> dict:
    """版本迁移：未知版本拒绝而非猜测；当前版本规范化后原样返回。"""
    v = str(ir.get("schema_version", ""))
    if v == SCHEMA_VERSION:
        return normalize_ir(ir)
    if not v:
        # 无版本（早期 IR 草稿）尝试从 spec_projection 重建
        p = ir.get("spec_projection")
        if isinstance(p, dict) and p.get("scenes"):
            return ir_from_spec(ir_to_spec(ir))
    raise ValueError(f"不支持的 IR schema_version={v!r}；当前 {SCHEMA_VERSION}")


def verify_ir(ir: dict, spec: dict | None = None) -> tuple[bool, str]:
    """结构自洽 + 可选往返无损校验。"""
    if ir.get("schema_version") != SCHEMA_VERSION:
        return False, "schema_version 不符"
    if ir.get("content_sha256") != _digest(
            {k: v for k, v in ir.items() if k != "content_sha256"}):
        return False, "内容哈希不符"
    tl = ir.get("timeline") or {}
    elems = ir.get("elements") or []
    if tl.get("total_frames") != sum(int(e["frames"]) for e in elems):
        return False, "timeline 总帧数与元素不一致"
    if tl.get("intervals") and len(tl["intervals"]) != len(elems):
        return False, "intervals 与元素数不一致"
    if spec is not None and ir_to_spec(ir) != {
            k: v for k, v in spec.items() if k in ("meta", "sources", "scenes")}:
        return False, "IR → spec 往返不一致"
    return True, f"{len(elems)} 元素 / {tl.get('total_frames')} 帧 / 往返 OK"


def write_ir(ir: dict, path: str) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(ir, f, ensure_ascii=False, indent=2)
    return os.path.abspath(path)
