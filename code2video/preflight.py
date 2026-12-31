"""出片前预检（preflight）：把成片验收中可从 spec 推算的部分前移。

为什么需要它：历史上真实踩过的坑——封面旁白 15 字塞进 3 秒镜头、
4 处旁白与字幕零共享汉字——都要等整片渲完才由验收报错，再改文案重渲。
但这些其实在 spec 阶段就能算出来：韵律规划是确定性的，字幕/旁白文本、
镜头时长、画幅安全区、音色声明全都在输入里。

本模块完全离线、确定性，不渲染任何画面、不调用 TTS 服务。输出逐项
`ok / detail / fix / verify_id`（对应成片验收项编号）与预计失败项清单，
让用户改 spec 而不是改完再赌一次渲染。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass

from .audio import SR
from .textnorm import alignment_score, speech_chars
from .voice import (NEURAL_BACKENDS, EDGE_ZH_VOICES, VoiceConfig,
                    auto_assign_edge_voices, probe_backends)

LEAD = 0.14
TAIL_ALLOW = 0.22
MAX_ATEMPO = 1.60


@dataclass
class _Seg:
    text: str


def _speech_seconds(text: str, cfg: VoiceConfig) -> float:
    """与 brief._speech_seconds / 本地韵律合成口径一致的朗读时长估计。"""
    from .voice import plan_prosody
    syls = plan_prosody(text, cfg)
    return sum(s.dur + s.pause_after for s in syls) + 0.18


def preflight(spec: dict, *, probe_cfg: VoiceConfig | None = None) -> dict:
    """对 spec 做纯计算预检，返回诊断与可执行修复建议。"""
    from .critic import check_layout
    from .planner import build_storyboard, storyboard_summary
    from .themes import get_theme
    from .mix import prosody_metrics
    from .voice_plan import _scene_rows

    meta = spec["meta"]
    checks: list[dict] = []

    def ck(name, ok, detail, *, fix="", verify_id=None, severity="error"):
        checks.append({"check": name, "pass": bool(ok), "severity": severity,
                       "detail": str(detail), "fix": fix,
                       "verify_id": verify_id})

    sb = build_storyboard(spec, get_theme(meta["theme"]))
    rows = _scene_rows(spec)
    fps = float(meta["fps"])
    total_sec = sb.total_frames / fps
    cfg = VoiceConfig(f0=float(meta.get("voice_f0", 132.0)),
                      rate=float(meta.get("voice_rate", 1.0)),
                      style=meta.get("voice_style", "narration")
                      if meta.get("voice_style") in ("narration", "calm", "bright")
                      else "narration")

    # --- 画面与布局 ---
    layout = check_layout(sb)
    ck("布局自检通过", any("通过" in x for x in layout),
       "; ".join(layout)[:220], fix="按提示精简文案或加长镜头", verify_id=22)

    # 画幅安全区与字幕折行（与 verify 第 24 项同口径）
    from .layout import wrap
    from .renderer_compat import load_font
    w, h = sb.width, sb.height
    unit = min(w, h)
    reserve = float(meta.get("caption_reserve", 0.095))
    margin = 0.075 if not meta.get("aspect_label") else float(meta.get("safe_margin", 0.075))
    f = load_font(max(8, int(unit * 0.033)), mono=False)
    max_w = w * (1 - 2 * margin) - 36
    over = [s.id for s in sb.scenes if s.caption and len(wrap(s.caption, f, max_w)) > 3]
    safe = (not over) and (h * reserve > 0)
    ck("画幅安全区与字幕折行", safe,
       f"{w}x{h} reserve={reserve} 超行={over}",
       fix="缩短字幕或换更宽画幅" if over else "", verify_id=24)

    # --- 旁白与字幕文本 ---
    pairs = [(r["scene_id"], r["caption"], r["narration"]) for r in rows]
    scored = [(sid, alignment_score(cap, nar)) for sid, cap, nar in pairs if cap]
    shared = [(sid, len(speech_chars(cap) & speech_chars(nar)))
              for sid, cap, nar in pairs if cap]
    worst = min((v for _, v in scored), default=1.0)
    least = min((v for _, v in shared), default=99)
    worst_id = min(scored, key=lambda x: x[1])[0] if scored else "-"
    bad_ids = [sid for sid, v in scored if v < 0.15] + \
              [sid for sid, v in shared if v < 2]
    ck("旁白与字幕无内容错配", (worst >= 0.15 and least >= 2),
       f"最低覆盖 {worst:.2f}（{worst_id}）/ 最少共享汉字 {least}"
       + (f" / 风险镜头 {sorted(set(bad_ids))}" if bad_ids else ""),
       fix="让旁白口语化改写时保留至少 2 个共享汉字，或同步改字幕"
           if bad_ids else "", verify_id=16)

    # --- 旁白时长：预测裁切、加速、告警（验收 13 / 35） ---
    fits, atempo, crop, skipped = [], [], [], []
    estimates = []
    for r in rows:
        est = _speech_seconds(r["spoken_text"], cfg) if r["spoken_text"] else 0.0
        avail, target = r["available_sec"], r["target_speech_sec"]
        estimates.append({"scene_id": r["scene_id"],
                          "estimated_speech_sec": round(est, 2),
                          "available_sec": avail,
                          "target_speech_sec": target})
        if avail <= 0.3:
            skipped.append(r["scene_id"])
        elif est > avail * MAX_ATEMPO:
            crop.append(f"{r['scene_id']}({est:.2f}s > {avail * MAX_ATEMPO:.2f}s)")
        elif est > target:
            atempo.append(f"{r['scene_id']}(rate×{min(MAX_ATEMPO, est / max(.1, target)):.2f})")
        else:
            fits.append(r["scene_id"])
    ck("无旁白裁切与渲染告警", not crop and not skipped,
       f"可容纳 {len(fits)}/{len(rows)} / 需加速 {atempo}"
       + (f" / 会裁切 {crop}" if crop else "")
       + (f" / 镜头过短会跳过旁白 {skipped}" if skipped else ""),
       fix="加长镜头或精简旁白；也可用 --voice-rate 加速（上限 1.6 倍）"
           if (crop or skipped) else "",
       verify_id="13,35", severity="error" if (crop or skipped) else "warn")

    # --- 语音覆盖率（验收 12） ---
    speech_total = sum(e["estimated_speech_sec"] for e in estimates)
    coverage = 100.0 * speech_total / max(0.1, total_sec)
    ck("语音覆盖率预估 >= 60%", coverage >= 60,
       f"预估 {coverage:.1f}%（朗读 {speech_total:.1f}s / 片长 {total_sec:.1f}s）",
       fix="补旁白或缩短镜头总时长" if coverage < 60 else "", verify_id=12)

    # --- 韵律起伏（验收 17） ---
    pm = prosody_metrics([_Seg(r["narration"]) for r in rows], cfg)
    pm_ok = (pm["f0_scale_std"] > 0.02 and pm["duration_cv"] > 0.05
             and pm["pauses_per_segment"] >= 0.5 and pm["syllables"] >= 8)
    ck("韵律起伏与停顿达标", pm_ok,
       f"F0σ={pm['f0_scale_std']} 时长CV={pm['duration_cv']} "
       f"停顿/段={pm['pauses_per_segment']} 音节={pm['syllables']}",
       fix="旁白至少 8 音节并保留句读停顿" if not pm_ok else "", verify_id=17)

    # --- 段数 / 字幕末镜头 ---
    n_scene = len(spec["scenes"])
    ck("旁白段数覆盖全片", len(rows) == n_scene,
       f"{len(rows)} 段 / {n_scene} 镜头",
       fix="给缺旁白的镜头补 caption 或 narration" if len(rows) != n_scene else "",
       verify_id=11)
    last_cap = bool(spec["scenes"][-1].get("caption"))
    ck("字幕覆盖到末镜头", last_cap,
       f"末镜头 {spec['scenes'][-1]['id']} caption={'有' if last_cap else '无'}",
       fix="给末镜头补 caption" if not last_cap else "", verify_id=19)

    # --- 多角色 ---
    roles = meta.get("voice_roles") or {}
    speakers = {r["speaker"] for r in rows if r["speaker"]}
    unknown = speakers - set(roles)
    f0s = [float(v.get("f0", 0)) for v in roles.values() if v.get("f0")]
    gaps = [abs(a - b) for i, a in enumerate(f0s) for b in f0s[i + 1:]]
    distinct = len(set(f0s)) == len(f0s) and (not gaps or min(gaps) >= 20)
    ck("角色音色区分与引用有效",
       (not roles) or (distinct and not unknown and bool(speakers)),
       f"{len(roles)} 角色 / 使用 {sorted(speakers)} / 未知 {sorted(unknown)}",
       fix="voice_roles 的 f0 至少差 20Hz，且 speaker 必须在角色表内"
           if roles and (not distinct or unknown) else "", verify_id=23)
    eff, info = ({}, {})
    if roles and meta.get("auto_voice_roles", True):
        eff, info = auto_assign_edge_voices(roles, meta.get("voice_id", "zh-CN-XiaoxiaoNeural"))
    v_ids = [v.get("voice", "") for v in eff.values()]
    ck("神经后端多说话人音色区分", (not roles) or (len(set(v_ids)) == len(v_ids) and all(v_ids)),
       f"生效音色 {sorted(set(v_ids))}" if eff else "未启用多说话人",
       fix="给角色显式指定不同 voice，或开启 auto_voice_roles"
           if roles and len(set(v_ids)) != len(v_ids) else "", verify_id=32)

    # --- 语音来源声明（验收 29 / 30 / 33） ---
    vb = meta.get("voice_backend", "auto")
    declared = bool(meta.get("require_neural")) or vb in NEURAL_BACKENDS | {"edge", "neural"}
    probes = probe_backends(probe_cfg or VoiceConfig(backend=vb))
    neural_ready = bool(probes.get("neural_ready"))
    service_needed = vb in ("edge", "neural") or declared
    ck("语音来源与后端可用性一致", (not service_needed) or neural_ready,
       f"backend={vb} / require_neural={bool(meta.get('require_neural'))} "
       f"/ 神经音源就绪={neural_ready}",
       fix="服务不可达时改用逐句音轨目录（--voice-backend segments），"
           "或用 auto 接受本地回退；不要声明真人级" if service_needed and not neural_ready else "",
       verify_id="29,33")
    vn = str(meta.get("voice_id", ""))
    import re
    name_ok = bool(re.match(r"^[a-z]{2}-[A-Z]{2}-[A-Za-z]+Neural$", vn))
    ck("Edge 神经音色声明有效", (vb not in ("edge", "neural")) or name_ok,
       f"音色={vn} / 合法={name_ok} / 内置表 {len(EDGE_ZH_VOICES)} 项",
       fix="用 --voice-list 挑合法中文音色名" if vb in ("edge", "neural") and not name_ok else "",
       verify_id=30)

    failed = [c for c in checks if not c["pass"]]
    errors = [c for c in failed if c["severity"] == "error"]
    verdict = "FAIL" if errors else ("WARN" if failed else "PASS")
    return {
        "format": "code2video.preflight/1",
        "verdict": verdict,
        "passed": len(checks) - len(failed),
        "total": len(checks),
        "checks": checks,
        "summary": {
            "title": meta.get("title", ""),
            "resolution": f"{w}x{h}",
            "fps": fps,
            "scenes": n_scene,
            "total_frames": sb.total_frames,
            "duration_sec": round(total_sec, 2),
            "narration_segments": len(rows),
            "estimated_speech_sec": round(speech_total, 2),
            "estimated_coverage_pct": round(coverage, 1),
            "voice_backend": vb,
            "declared_neural": declared,
            "neural_ready": neural_ready,
            "prosody": pm,
        },
        "speech_estimates": estimates,
        "predicted_verify_failures": sorted({str(c["verify_id"]) for c in errors}),
        "fixes": [c["fix"] for c in failed if c["fix"]],
        "scenes": storyboard_summary(sb),
        "note": ("预检只覆盖可从 spec 推算的验收项；编码、响度、确定性、"
                 "Remotion 导出、成片反推等仍须出片后验收。"),
    }


def write_preflight(result: dict, path: str) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    return os.path.abspath(path)
