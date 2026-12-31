"""出片输入快照：把完整 spec 随报告一起带走，让反推从「有损」变「无损」。

背景：反推（reverse.py）此前只能从报告还原时长、镜头边界、字幕、旁白，
画面内的 props（图表数值、代码行、指标、图片路径）没写进报告，只能按镜头
类型补一组默认值。用户「出片 → 反推 → 改需求 → 再出片」时会丢掉原片画面，
这是编辑闭环里最实质的信息损失。

本模块在出片时把**净化后的原始 spec** 写进报告 `spec_snapshot`，反推优先读它，
逐镜头恢复 props / sources / meta；老成片没有快照则沿用原来的默认 props 路径。

净化规则：
- 去掉 `_` 开头的加载器私有字段（如 `_base_dir`）；
- sources 里的绝对/相对 `path` 改写为 `<basename>` 并记 `snapshot_relative`，
  避免报告绑定某台机器的目录；渲染时按报告所在目录解析，找不到就按
  引擎原有的「文件缺失」逻辑降级，不会因为搬家而崩溃；
- 记录内容 sha256，供验收核对快照未被篡改。
"""

from __future__ import annotations

import copy
import hashlib
import json
import os

FORMAT = "code2video.spec-snapshot/1"


def _payload(spec: dict) -> str:
    return json.dumps(spec, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha_of(spec: dict) -> str:
    return hashlib.sha256(_payload(spec).encode()).hexdigest()


def make_snapshot(spec: dict) -> dict:
    """从出片用的 spec 生成可随报告搬走的快照（纯函数，不改动输入）。"""
    s = copy.deepcopy({k: v for k, v in spec.items() if not k.startswith("_")})
    src = s.get("sources") or {}
    for v in src.values():
        if not isinstance(v, dict):
            continue
        p = v.get("path")
        if p:
            v["snapshot_basename"] = os.path.basename(str(p))
            v["snapshot_relative"] = True
            v["path"] = os.path.basename(str(p))
    return {"format": FORMAT, "sha256": sha_of(s),
            "scene_count": len(s.get("scenes", [])),
            "spec": s,
            "note": "完整出片输入；反推据此无损恢复画面 props 与 meta"}


def enrich_snapshot(snap: dict, sources: dict) -> dict:
    """把渲染时已解析的源码正文并入快照，并**重算哈希**。

    只净化 path 不带走文件内容的话，反推出的 spec 虽然 props 无损，
    code / terminal 镜头仍会因为源文件搬家而变成空画面（auto_frames 重算
    会把镜头压到 48 帧，旁白随后被裁切）。这里让快照真正自包含。
    """
    spec = snap["spec"]
    for key, cfg in (spec.get("sources") or {}).items():
        src = sources.get(key) or {}
        raw = src.get("raw")
        if not isinstance(cfg, dict) or not raw:
            continue
        if src.get("status") == "missing":
            continue
        cfg["inline_raw"] = list(raw)
        cfg["inline_output"] = list(src.get("output_lines") or [])
        cfg["filename"] = src.get("filename") or cfg.get("snapshot_basename", "")
        cfg["snapshot_inlined"] = True
    snap["sha256"] = sha_of(spec)
    snap["inlined_sources"] = sum(1 for v in (spec.get("sources") or {}).values()
                                  if isinstance(v, dict) and v.get("inline_raw"))
    return snap


def read_snapshot(rep: dict) -> dict | None:
    """取回并校验快照；格式不对/哈希不符返回 None（退化为旧版有损反推）。"""
    snap = rep.get("spec_snapshot")
    if not isinstance(snap, dict) or snap.get("format") != FORMAT:
        return None
    s = snap.get("spec")
    if not isinstance(s, dict) or "scenes" not in s or "meta" not in s:
        return None
    if snap.get("sha256") and snap["sha256"] != sha_of(s):
        return None
    return copy.deepcopy(s)


def restore_sources(snap: dict, report_dir: str | None = None) -> dict:
    """快照 sources 还原为可直接 load_spec 的形态；路径按报告目录就近解析。"""
    out = copy.deepcopy(snap.get("sources") or {})
    for v in out.values():
        if not isinstance(v, dict):
            continue
        v.pop("snapshot_relative", None)
        base = v.pop("snapshot_basename", None)
        p = v.get("path")
        # 内联源码已自包含，不需要把 path 拼成绝对路径
        if p and base and report_dir and not os.path.isabs(str(p)) \
                and not v.get("inline_raw"):
            cand = os.path.join(report_dir, str(base))
            if os.path.isfile(cand):
                v["path"] = cand
    return out


def attach_snapshot(mp4: str, spec: dict, report: str | None = None) -> dict:
    """给**老成片**补挂输入快照，把有损反推升级为无损。

    会先核对 spec 展开后的帧数与镜头 id 序列是否与报告一致，防止挂错分镜。
    """
    mp4 = os.path.abspath(mp4)
    rp = report if report and os.path.isfile(report) \
        else os.path.splitext(mp4)[0] + "_report.json"
    if not os.path.isfile(rp):
        raise FileNotFoundError(f"找不到报告 {rp}")
    rep = json.load(open(rp, encoding="utf-8"))
    from .planner import build_storyboard
    from .themes import get_theme
    from .spec import validate_spec
    from .reverse import spec_from_report
    clean = validate_spec(copy.deepcopy({k: v for k, v in spec.items()
                                         if not k.startswith("_")}))
    sb = build_storyboard(clean, get_theme(clean["meta"]["theme"]))
    rep_ids = [s.get("id", "") for s in rep.get("scenes", [])]
    spec_ids = [s.get("id", "") for s in clean.get("scenes", [])]
    issues = []
    if sb.total_frames != int(rep.get("total_frames", -1)):
        issues.append(f"帧数 {sb.total_frames} != 报告 {rep.get('total_frames')}")
    if spec_ids != rep_ids:
        issues.append("镜头 id 序列与报告不一致")
    if f"{sb.width}x{sb.height}" != rep.get("resolution"):
        issues.append(f"画幅 {sb.width}x{sb.height} != 报告 {rep.get('resolution')}")
    if issues:
        return {"ok": False, "issues": issues, "report": rp,
                "hint": "请确认这是当初出片用的 spec（含相同的 quality/aspect 覆盖）"}
    snap = make_snapshot(clean)
    rep["spec_snapshot"] = snap
    with open(rp, "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False, indent=2)
    rs = spec_from_report(rep)
    by = {x.get("id", ""): x.get("props") or {} for x in clean["scenes"]}
    bad = [s["id"] for s in rs["scenes"] if (s.get("props") or {}) != by.get(s["id"])]
    return {"ok": not bad, "report": rp, "sha256": snap["sha256"],
            "scenes": len(clean["scenes"]), "frames": sb.total_frames,
            "lossless": not bad, "mismatched_props": bad,
            "note": "老成片已补挂输入快照，后续反推可无损恢复画面数据"}
