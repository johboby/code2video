"""来源谱系（provenance）：让「剪辑片的剪辑片」也能一路追到原始素材。

v0.22 的 `--remix` 把来源审计写进了报告 `remix` 字段，但那份审计**不随
spec 走**：反推、再出片、再剪辑一代之后，第一代来源就断了。用户要的是
「可复用、可追溯到各种场景」的编排程序，跨代复用时谱系应当是一等公民。

本模块把谱系做成：

- `remix()` 产出 spec 时把谱系摘要写进 `meta.provenance`，因此它随
  `spec_snapshot` 一起走（v0.21 起所有出片路径自动带快照）；
- 出片报告同时写 `provenance`，内含每个 clip 的**子谱系**，形成天然递归树；
- CLI `--provenance MP4` 展开整棵树，逐镜头标出原始素材与是否无损；
- 验收第 38 项核对报告、快照、逐镜头 origins 三者一致，且代际递增。

代际上限 `MAX_GENERATION` 防止恶意/误用清单把报告撑爆，超限时截断并标记。
"""

from __future__ import annotations

import hashlib
import json
import os

FORMAT = "code2video.provenance/1"
MAX_GENERATION = 12


def _digest(obj: object) -> str:
    return hashlib.sha256(json.dumps(
        obj, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _clip_generation(rep: dict) -> int:
    p = rep.get("provenance") or {}
    return int(p.get("generation", 1)) if isinstance(p, dict) else 1


def build_provenance(clips: list[dict], remix_state: dict, *,
                     spec_sha256: str = "") -> dict:
    """从已加载的 clip 报告 + remix 审计构造当前片的谱系摘要。"""
    subs, gens = [], []
    for i, (c, e) in enumerate(zip(clips, remix_state.get("clips") or [])):
        rep = c["rep"]
        sub = rep.get("provenance")
        if not isinstance(sub, dict) and isinstance(rep.get("remix"), dict):
            # 兼容 v0.22 报告：把当时的 remix 审计升级成谱系节点
            sub = {"format": FORMAT, "generation": 2,
                   "video": os.path.basename(c["video"]),
                   "origins": rep["remix"].get("origins", []),
                   "clips": [], "upgraded_from": "remix"}
        gens.append(_clip_generation(rep))
        subs.append({
            "index": i,
            "video": os.path.basename(c["video"]),
            "report": os.path.basename(c["report"]),
            "generation": _clip_generation(rep),
            "lossless": bool(c["lossless"]),
            "resolution": c["resolution"], "fps": c["fps"],
            "picked": e.get("picked", 0), "repeat": e.get("repeat", 1),
            "provenance": sub,  # 递归：上一代谱系原样嵌入
        })
    generation = min(MAX_GENERATION, (max(gens) if gens else 0) + 1)
    truncated = (max(gens) if gens else 0) + 1 > MAX_GENERATION
    origins = remix_state.get("origins") or []
    out = {
        "format": FORMAT,
        "generation": generation,
        "truncated": truncated,
        "clips": subs,
        "origins": origins,
        "scenes": len(origins),
        "lossless": bool(remix_state.get("lossless")),
        "spec_sha256": spec_sha256,
        "lineage_sha256": _digest({"clips": subs, "origins": origins,
                                   "generation": generation}),
    }
    return out


def from_report(rep: dict) -> dict | None:
    """报告 -> 谱系；优先新字段，兼容 v0.22 的 remix 审计，老片返回 None。"""
    p = rep.get("provenance")
    if isinstance(p, dict) and p.get("format") == FORMAT:
        return p
    rm = rep.get("remix")
    if isinstance(rm, dict) and rm.get("ok"):
        return {"format": FORMAT, "generation": 2,
                "video": os.path.basename(str(rep.get("output", ""))),
                "origins": rm.get("origins", []), "clips": [],
                "lossless": bool(rm.get("lossless")),
                "upgraded_from": "remix"}
    return None


def verify_provenance(p: dict | None) -> tuple[bool, str]:
    """结构自洽检查（不依赖成片，供验收与 CLI 复用）。"""
    if not p:
        return True, "非剪辑成片，不适用"
    if p.get("format") != FORMAT:
        return False, "谱系格式不符"
    origins = p.get("origins") or []
    clips = p.get("clips") or []
    gen = int(p.get("generation", 0))
    if gen < 2 or gen > MAX_GENERATION:
        return False, f"代际 {gen} 越界"
    if not origins or len(origins) != int(p.get("scenes", -1)):
        return False, "origins 数量与 scenes 不符"
    if any(o.get("clip") is None or o.get("video") is None
           or o.get("origin_scene_id") is None for o in origins):
        return False, "origins 存在缺字段"
    if clips and any(int(c.get("generation", 0)) >= gen for c in clips):
        return False, "子代际未严格小于当前代际"
    expect = _digest({"clips": clips, "origins": origins, "generation": gen})
    if p.get("lineage_sha256") and p["lineage_sha256"] != expect:
        return False, "谱系哈希不符"
    return True, f"第 {gen} 代 / {len(origins)} 条来源 / {len(clips)} 支素材"


def lineage_tree(rep: dict, *, max_depth: int = MAX_GENERATION) -> dict:
    """把一支成片的谱系递归展开成树（含逐镜头来源）。"""
    p = from_report(rep)
    root_video = os.path.basename(str(rep.get("output", "video.mp4")))

    def node(video: str, sub: dict | None, depth: int) -> dict:
        if depth > max_depth or not sub:
            return {"video": video, "generation": _clip_generation(
                {"provenance": sub}), "leaf": True, "children": [],
                "origins": [], "lossless": None}
        origins = sub.get("origins") or []
        return {
            "video": video,
            "generation": int(sub.get("generation", 1)),
            "leaf": not (sub.get("clips")),
            "lossless": sub.get("lossless"),
            "origins": [{"scene_id": o.get("scene_id"),
                         "from_video": o.get("video"),
                         "from_scene": o.get("origin_scene_id"),
                         "lossless": o.get("lossless")}
                        for o in origins],
            "children": [node(c.get("video", "?"), c.get("provenance"), depth + 1)
                         for c in (sub.get("clips") or [])],
        }

    root = node(root_video, p, 1) if p else {
        "video": root_video, "generation": 1, "leaf": True,
        "children": [], "origins": [], "lossless": None}
    ok, detail = verify_provenance(p)
    leaves = []

    def walk(n: dict):
        if n.get("leaf"):
            leaves.append(n["video"])
        for c in n.get("children", []):
            walk(c)
    walk(root)
    return {"format": FORMAT, "root": root, "ok": ok, "detail": detail,
            "generation": root["generation"], "leaves": leaves,
            "leaf_count": len(leaves), "text": tree_text(root)}


def tree_text(root: dict, *, indent: str = "") -> str:
    """人类可读的谱系树，便于贴进审片记录。"""
    lines = [f"{indent}{root['video']}  (第 {root['generation']} 代"
             + ("" if root.get("lossless") is None
                else f" / {'无损' if root['lossless'] else '有损'}") + ")"]
    for o in root.get("origins", []):
        lines.append(f"{indent}  ├─ {o['scene_id']}  <- "
                     f"{o['from_video']}:{o['from_scene']}")
    for i, c in enumerate(root.get("children", [])):
        last = i == len(root["children"]) - 1
        sub = tree_text(c, indent=indent + ("   " if last else "│  "))
        lines.append(sub.rstrip())
    return "\n".join(lines)


def find_report(mp4: str, report: str | None = None) -> str:
    candidates = [p for p in (report, os.path.splitext(mp4)[0] + "_report.json") if p]
    for p in candidates:
        if os.path.isfile(p):
            return os.path.abspath(p)
    raise FileNotFoundError(f"找不到报告：{candidates}")
