"""产品构建器：把学术范式落成一条可交付的确定性流水线。

`--product-build DIR` 一键完成：

    spec → 规范化 IR → 硬/软约束 → 确定性渲染 → 38+ 项验收
         → L0/L1/L2 标准门禁 → 内容寻址构建清单 → 交付目录

产出目录即**产品交付物**：成片、报告、验收、门禁、构建 manifest、IR、
约束报告、范式对照、DELIVERY.md（可发布结论 + 复现命令 + 边界）。

设计约束（来自研究结论）：
- LLM/人工只在规划与诊断旁路，渲染关键路径完全确定性；
- L0 失败 = 阻断发布，但仍产出全部报告供诊断（退出码 2）；
- 可复现承诺分层：同版本逐位一致，跨版本只承诺帧哈希一致。
"""

from __future__ import annotations

import json
import os
import zipfile

FORMAT = "code2video.product-delivery/1"


def pack_delivery(d: str, package: str | None = None) -> dict:
    """把交付目录打成单个成品包（排除包自身，条目带目录名前缀）。"""
    d = os.path.abspath(d)
    name = os.path.basename(d.rstrip(os.sep)) or "delivery"
    pkg = os.path.abspath(package or (d + ".zip"))
    os.makedirs(os.path.dirname(pkg) or ".", exist_ok=True)
    files = []
    with zipfile.ZipFile(pkg, "w", zipfile.ZIP_DEFLATED) as z:
        for root, _, fns in os.walk(d):
            for fn in sorted(fns):
                if fn.startswith("."):   # 增量构建 stamp 等内部状态不进成品包
                    continue
                p = os.path.join(root, fn)
                if os.path.abspath(p) == pkg:
                    continue
                rel = os.path.relpath(p, d)
                z.write(p, os.path.join(name, rel))
                files.append(rel)
    return {"package": pkg, "package_name": os.path.basename(pkg),
            "files": sorted(files), "count": len(files),
            "size_bytes": os.path.getsize(pkg)}


def _root() -> str:
    return os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def deliver(spec: dict, out_dir: str, *, standard: str = "streaming",
            workers: int = 4, crf: int = 20, preset: str = "veryfast",
            title: str = "", engine_root: str | None = None,
            voice_overrides: dict | None = None) -> dict:
    import copy
    import code2video
    from .encoder import render_video, save_report
    from .ir import ir_from_spec, write_ir, verify_ir
    from .snapshot import read_snapshot
    from .buildgraph import build_manifest, verify_manifest, write_manifest
    from .constraints import solve
    from .paradigm import paradigm_map, write_map
    from .planner import build_storyboard
    from .standards import gate_report, write_gate
    from .themes import get_theme
    from .verify import verify
    from .voice import VoiceConfig

    root = os.path.abspath(engine_root or _root())
    d = os.path.abspath(out_dir)
    os.makedirs(d, exist_ok=True)
    video = os.path.join(d, "video.mp4")
    rp = os.path.join(d, "report.json")

    # --- 1. 约束与范式对照（渲染前，纯计算） ---
    sb = build_storyboard(spec, get_theme(spec["meta"]["theme"]))
    cons = solve(sb, sb.theme)
    pm = paradigm_map(root)
    with open(os.path.join(d, "constraints.json"), "w", encoding="utf-8") as f:
        json.dump(cons, f, ensure_ascii=False, indent=2)
    write_map(os.path.join(d, "paradigms.json"), root)

    # --- 2. 确定性渲染（关键路径无 LLM） ---
    m = spec["meta"]
    # 路径类语音字段不写进 spec.meta（避免绝对路径污染输入快照），
    # 由调用方经 voice_overrides 传入；与 CLI 主路径的 VoiceConfig 口径一致。
    ov = dict(voice_overrides or {})
    allowed_ov = ("segments_dir", "external_track", "require_neural",
                  "voice_role", "auto_voice_roles", "volume")
    cfg_kw = {
        "backend": m.get("voice_backend", "auto") if m.get("voice", True) else "none",
        "voice": m.get("voice_id", "zh-CN-YunxiNeural"),
        "f0": float(m.get("voice_f0", 132.0)),
        "rate": float(m.get("voice_rate", 1.0)),
        "style": m.get("voice_style", "narration"),
        "voice_role": m.get("voice_role", ""),
        "auto_voice_roles": bool(m.get("auto_voice_roles", True)),
        "volume": float(m.get("voice_volume", 1.0)),
        "require_neural": bool(m.get("require_neural", False)),
    }
    cfg_kw.update({k: v for k, v in ov.items() if k in allowed_ov})
    cfg = VoiceConfig(**cfg_kw)
    rep = render_video(sb, video, workers=workers, crf=crf, preset=preset,
                       voice_cfg=cfg)
    if isinstance(m.get("provenance"), dict):
        rep["provenance"] = copy.deepcopy(m["provenance"])
    # --- 2b. IR 锚定「最终渲染输入快照」：与验收复算、构建清单同源 ---
    final_spec = read_snapshot(rep) or copy.deepcopy(spec)
    ir = ir_from_spec(final_spec)
    ir_ok, ir_detail = verify_ir(ir, final_spec)
    write_ir(ir, os.path.join(d, "ir.json"))
    rep["product"] = {"format": FORMAT, "standard": standard,
                      "ir_sha256": ir["content_sha256"],
                      "paradigms_implemented": pm["implemented"],
                      "constraint_verdict": cons["verdict"],
                      "package_name": os.path.basename(d.rstrip(os.sep)) + ".zip",
                      "media_previews": ["contact.png", "audio.png"]}
    save_report(rep, rp)

    # --- 2c. 人可看的预览媒体：镜头墙 + 波形/响度图 ---
    from .contact_sheet import render_contact_sheet
    from .audio_report import render_chart
    contact = render_contact_sheet(video, rp, os.path.join(d, "contact.png"),
                                   cols=3)
    chart = render_chart(video, rp, os.path.join(d, "audio.png"),
                         os.path.join(d, "video.wav"))
    # --- 2d. 离线审片台（验收前先生成，让第 42 项能真查） ---
    from .review_deck import render_review
    review = render_review(d)
    first_pack = pack_delivery(d)

    # --- 3. 验收 / 门禁 / 内容寻址构建清单 ---
    v = verify(video, rp)
    with open(os.path.join(d, "verify.json"), "w", encoding="utf-8") as f:
        json.dump(v, f, ensure_ascii=False, indent=2)
    g = gate_report(rep, standard=standard)
    write_gate(g, os.path.join(d, "gate.json"))
    man = build_manifest(final_spec, out=video, report=rep,
                         encode_params={"fps": sb.fps, "crf": crf, "preset": preset})
    man_ok, man_detail = verify_manifest(man, final_spec)
    write_manifest(man, os.path.join(d, "build_manifest.json"))
    review = render_review(d)  # 带上门禁/验收/清单的完整数据刷新一次

    publishable = (v["verdict"] == "PASS" and g["verdict"] == "PASS"
                   and cons["verdict"] == "PASS" and ir_ok and man_ok)
    summary = {
        "format": FORMAT, "ok": publishable,
        "video": video, "delivery_dir": d,
        "engine_version": code2video.__version__,
        "standard": standard,
        "ir": {"ok": ir_ok, "detail": ir_detail,
               "sha256": ir["content_sha256"]},
        "constraints": {"verdict": cons["verdict"],
                        "violations": cons["hard"]["violations"],
                        "soft_score": cons["soft"]["total"],
                        "strategy": cons["strategy"]},
        "paradigms": {"implemented": pm["implemented"], "cards": pm["cards"],
                      "p0": pm["by_priority"]["P0"]},
        "render": {"frames": rep["total_frames"],
                   "duration_sec": rep["duration_sec"],
                   "deterministic": rep["deterministic"],
                   "audio_deterministic": rep["audio_deterministic"]},
        "verify": {"verdict": v["verdict"], "passed": v["passed"],
                   "total": v["total"]},
        "gate": {"verdict": g["verdict"],
                 "L0": f"{g['L0']['passed']}/{g['L0']['total']}",
                 "failed": g["L0"]["failed"], "L1": g["L1"]["total"],
                 "policy": g["L0"]["policy"]},
        "build": {"key": man["build_key_short"], "ok": man_ok,
                  "detail": man_detail, "artifacts": len(man["artifacts"]),
                  "cross_version": man["determinism"]["cross_version"]},
        "media_previews": {"contact": os.path.basename(contact),
                           "audio": os.path.basename(chart)},
        "review": {"path": review["path"], "scenes": review["scenes"],
                   "words": review["words"], "vtt_cues": review["vtt"]["cues"],
                   "self_contained": review["self_contained"],
                   "html_bytes": review["html_bytes"]},
        "files": sorted(os.listdir(d)),
    }
    # 摘要里只记包的位置，不回写包自身大小/计数，避免 zip 内自指不一致
    summary["package"] = {"path": first_pack["package"],
                          "name": first_pack["package_name"],
                          "relative": "../" + first_pack["package_name"]}
    review = render_review(d)  # 摘要定稿前刷新，记录与包内一致的最终值
    summary["review"]["html_bytes"] = review["html_bytes"]
    with open(os.path.join(d, "delivery.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    render_review(d)
    _write_delivery_md(d, summary, g, man)
    # 摘要与说明写完后重打一次，让成品包自身也完整
    pack_delivery(d)
    return summary


def _write_delivery_md(d: str, s: dict, g: dict, man: dict):
    lines = [
        f"# 产品交付：{s.get('engine_version','')} 确定性视频构建",
        "",
        f"**结论：{'✅ 可发布' if s['ok'] else '⛔ 阻断发布（报告已产出供诊断）'}**",
        "",
        "| 环节 | 结果 |",
        "| --- | --- |",
        f"| 规范化 IR | {'OK' if s['ir']['ok'] else 'FAIL'} · `{s['ir']['sha256'][:12]}` |",
        f"| 硬/软约束 | {s['constraints']['verdict']} · 硬违规 {s['constraints']['violations']} · 软评分 {s['constraints']['soft_score']} |",
        f"| 学术范式 | {s['paradigms']['implemented']}/{s['paradigms']['cards']} 项可探测能力（P0 {s['paradigms']['p0']['implemented']}/{s['paradigms']['p0']['total']}） |",
        f"| 渲染 | {s['render']['frames']} 帧 / {s['render']['duration_sec']}s · 画面确定性 {s['render']['deterministic']} |",
        f"| 成片验收 | {s['verify']['verdict']} {s['verify']['passed']}/{s['verify']['total']} |",
        f"| 标准门禁（{s['standard']}） | {s['gate']['verdict']} L0 {s['gate']['L0']} · L1 {s['gate']['L1']} |",
        f"| 内容寻址构建 | `{s['build']['key']}` · {s['build']['artifacts']} 产物 |",
        f"| 成品包 | `{s['package']['relative']}`（含本目录全部文件） |",
        "",
        "## 一眼可看",
        "",
        "| 文件 | 内容 |",
        "| --- | --- |",
        "| `index.html` | 离线审片台：双击即开，无网络依赖 |",
        "| `contact.png` | 逐镜头中点的画面墙（带镜头标注） |",
        "| `audio.png` | 波形、镜头边界、响度与语音覆盖图 |",
        "| `video.mp4` | 成片 |",
        "",
        f"成品包 `{s['package']['relative']}` 已包含本目录全部文件，解包即得到同一份交付物。",
        "",
        "## 交付文件",
        "",
        "| 文件 | 作用 |",
        "| --- | --- |",
        "| `video.mp4` | 成片 |",
        "| `report.json` | 渲染报告（含输入快照/谱系/产品标记） |",
        "| `verify.json` | 逐项验收 |",
        "| `gate.json` | L0/L1/L2 分层门禁 |",
        "| `build_manifest.json` | 缓存键、输入清单、工具版本、产物哈希 |",
        "| `ir.json` | 规范化 IR（可版本化、可复算） |",
        "| `constraints.json` | 硬约束违规与软约束评分 |",
        "| `paradigms.json` | 16 个学术范式的落地状态对照 |",
        "| `contact.png` / `audio.png` | 镜头墙与音频分析图 |",
        "| `index.html` / `video.vtt` | 离线审片台（播放器 + 逐词高亮 + 门禁/验收/构建/范式/谱系） |",
        "| `delivery.json` / `DELIVERY.md` | 交付摘要与结论 |",
        "",
        "## 复现",
        "",
        "```bash",
        f"python -m code2video --spec <同一份spec> --product-build {d} --standard {s['standard']}",
        "```",
        "",
        "## 承诺与边界",
        "",
        f"- 可复现：{man['determinism']['scope']} 内 MP4 逐位一致；"
        f"{man['determinism']['cross_version']}。",
        f"- 门禁策略：{g['L0']['policy']}；{g['L1']['policy']}；"
        "L2 语义评审需人工/VLM 抽检，不自动阻断。",
        "- 字幕/响度阈值按所选 standard 的口径判定，中文阈值由全角宽度折算推得，"
        "非英语监管阈值的直接照搬。",
        "- 语音：本环境未接入神经 TTS 服务时仍为本地合成音轨；"
        "接入后可用 `--voice-backend edge` 类路径替换，画面帧缓存可复用。",
    ]
    with open(os.path.join(d, "DELIVERY.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
