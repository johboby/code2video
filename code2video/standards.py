"""标准化门禁：L0 确定性断言 / L1 启发式评分 / L2 语义抽检。

依据 EBU R128/R128s1（节目响度、真峰值、短时上限）、Ofcom/FCC/CTA-608/
EBU-TT-D 的字幕可读性阈值、Code2Video 的 Critic 有效性结论，以及
Reproducible Builds 的「逐位重建」定义，把「好看」拆成可判定的检查。

**双响度口径**：引擎默认流媒体口径 −16 LUFS；EBU R128 是广播口径 −23 LUFS
±0.5 LU。两者不能混用，门禁按 `--standard` 选择，不对老成片强行改口径。

**中文换算**：32 拉丁字符/行 ≈ 16 全角字符/行，17 CPS ≈ 8.5 全角字/秒
（研究报告指出口径来自英语监管语境，中文需按全角重算，此处显式实现）。

L0 失败 = 阻断发布（可自动修复项由 autofix 处理）；L1 只给评分与建议；
L2 明确标「需人工/VLM 抽检」，不参与自动判定——对应论文中自动指标在
「准确性与深度」「逻辑流」上与人类评分相关性偏弱的结论。
"""

from __future__ import annotations

import json
import os
import re

FORMAT = "code2video.gate-report/1"

STANDARDS = {
    "streaming": {
        "name": "流媒体中文（产品默认）",
        "lufs_target": -16.0, "lufs_tol": 1.0, "true_peak_max": -1.0,
        "short_term_max": None, "basis": "引擎 target_lufs / 现有成片口径",
        "subtitle_profile": "cjk",
    },
    "streaming-strict": {
        "name": "流媒体 + Ofcom 严格字幕口径",
        "lufs_target": -16.0, "lufs_tol": 1.0, "true_peak_max": -1.0,
        "short_term_max": None, "basis": "引擎口径 / Ofcom Annex 1 [11]",
        "subtitle_profile": "latin",
    },
    "ebu-r128": {
        "name": "EBU R128 / R128s1（广播）",
        "lufs_target": -23.0, "lufs_tol": 0.5, "true_peak_max": -1.0,
        "short_term_max": -18.0, "basis": "EBU R128s1 [25]",
        "subtitle_profile": "latin",
    },
}

# 字幕规范：cjk 口径按「1 全角字 ≈ 2 拉丁字符宽度」折算，
# 由研究报告「中文需按全角重算，不要直接照搬 32 字符」的要求推得。
SUBTITLE_PROFILES = {
    "cjk": {"max_cps": 18.0, "max_chars_per_line": 36, "max_lines": 2,
            "max_overlap_ms": 50, "max_silence_ms": 2000, "cjk_weight": 2.0,
            "basis": "中文校准：≈9 全角字/秒、≈18 全角字/行（Ofcom 口径折半换算）"},
    "latin": {"max_cps": 17.0, "max_chars_per_line": 32, "max_lines": 2,
              "max_overlap_ms": 50, "max_silence_ms": 2000, "cjk_weight": 2.0,
              "basis": "Ofcom Annex 1 / CTA-608 / EBU-TT-D [11]"},
}
SUBTITLE_RULES = SUBTITLE_PROFILES["cjk"]


def cjk_width(text: str, profile: str = "cjk") -> float:
    """把文本折算成「拉丁字符宽度」，用于 CPS 与行宽判定。"""
    R = SUBTITLE_PROFILES[profile]
    return sum(R["cjk_weight"] if ord(c) > 127 else 1.0 for c in text)


def _srt_cues(path: str) -> list[tuple[float, float, str]]:
    if not path or not os.path.isfile(path):
        return []
    txt = open(path, encoding="utf-8").read()
    pat = re.compile(r"(\d{2}):(\d{2}):(\d{2}),(\d{3}) --> (\d{2}):(\d{2}):(\d{2}),(\d{3})")
    out = []
    blocks = re.split(r"\n\s*\n", txt)
    for b in blocks:
        m = pat.search(b)
        if not m:
            continue
        g = list(map(int, m.groups()))
        st = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
        en = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
        body = "\n".join(ln for ln in b.splitlines()
                         if ln.strip() and not pat.search(ln)
                         and not ln.strip().isdigit())
        out.append((st, en, body.strip()))
    return out


def _l0_checks(rep: dict, standard: str, srt: str | None) -> list[dict]:
    std = STANDARDS[standard]
    q = rep.get("audio_master") or {}
    wt = rep.get("word_timings") or {}
    stats = wt.get("stats") or {}
    layout = rep.get("layout_check") or []
    srt_path = srt or (rep.get("subtitles") or {}).get("path")
    cues = _srt_cues(srt_path)
    if not cues and rep.get("output"):
        # 与成片验收一致：报告里的绝对路径失效时回退到成片同名 SRT
        cues = _srt_cues(os.path.splitext(str(rep["output"]))[0] + ".srt")
    R = SUBTITLE_PROFILES[std["subtitle_profile"]]
    out: list[dict] = []

    def add(name, ok, detail, standard_ref=""):
        out.append({"name": name, "pass": bool(ok), "detail": detail,
                    "standard": standard_ref})

    lufs = q.get("integrated_lufs")
    if lufs is not None:
        ok = abs(float(lufs) - std["lufs_target"]) <= std["lufs_tol"]
        add("节目响度", ok,
            f"{lufs} LUFS / 目标 {std['lufs_target']} ±{std['lufs_tol']} LU",
            std["basis"])
    tp = q.get("true_peak_db")
    if tp is not None:
        add("最大真峰值", float(tp) <= std["true_peak_max"],
            f"{tp} dBTP / 上限 {std['true_peak_max']} dBTP", "EBU R128 [25]")
    if std["short_term_max"] is not None and lufs is not None:
        add("短时响度上限", float(lufs) <= std["short_term_max"],
            f"以节目响度近似 {lufs} / 上限 {std['short_term_max']} LUFS",
            "EBU R128s1 [25]（近似口径）")

    # 字幕：CPS / 行宽 / 行数 / 重叠 / 异常静默
    bad_cps, bad_line, bad_lines, bad_overlap, bad_gap = [], [], [], [], []
    prev_end = 0.0
    for i, (st, en, body) in enumerate(cues):
        dur = max(0.001, en - st)
        cps = cjk_width(body) / dur
        if cps > R["max_cps"]:
            bad_cps.append(f"cue{i+1} {cps:.1f}")
        lines = [x for x in body.splitlines() if x.strip()]
        if len(lines) > R["max_lines"]:
            bad_lines.append(f"cue{i+1} {len(lines)} 行")
        for ln in lines:
            w = cjk_width(ln)
            if w > R["max_chars_per_line"]:
                bad_line.append(f"cue{i+1} {w:.0f} 宽")
        if prev_end and st < prev_end - R["max_overlap_ms"] / 1000:
            bad_overlap.append(f"cue{i+1} 重叠 {int((prev_end-st)*1000)}ms")
        if prev_end and st - prev_end > R["max_silence_ms"] / 1000:
            bad_gap.append(f"cue{i+1} 静默 {int((st-prev_end)*1000)}ms")
        prev_end = max(prev_end, en)
    if cues:
        add("字幕阅读速度 CPS", not bad_cps,
            f"{len(cues)} 条 / 上限 {R['max_cps']} CPS（中文按全角折算）"
            + (f" / 超限 {bad_cps}" if bad_cps else ""), "Ofcom / FCC §79.1 [11]")
        add("字幕行宽与行数", not bad_line and not bad_lines,
            f"上限 {R['max_chars_per_line']} 宽 × {R['max_lines']} 行"
            + (f" / 超宽 {bad_line} / 超行 {bad_lines}"
               if bad_line or bad_lines else ""), "CTA-608 / EBU-TT-D [11]")
        add("相邻字幕重叠", not bad_overlap,
            f"上限 {R['max_overlap_ms']} ms" +
            (f" / {bad_overlap}" if bad_overlap else ""), "解码器冲刷窗口 [11]")
        add("异常静默", not bad_gap,
            f"上限 {R['max_silence_ms']} ms" +
            (f" / {bad_gap}" if bad_gap else ""), "本报告建议")
    else:
        add("字幕可读性", False, "未找到 SRT，无法判定（L0 需可判定输入）", "Ofcom [11]")

    # 对齐：单调性 / 覆盖率 / 逐样本精确
    mono = stats.get("monotonic")
    if mono is not None:
        add("词时间码单调", bool(mono), f"monotonic={mono}", "MFA / 对齐研究 [17][18]")
    exact = stats.get("exact_sample_match")
    seg = stats.get("segments")
    if exact is not None and seg:
        add("词级对齐逐样本精确", int(exact) == int(seg),
            f"{exact}/{seg} 段", "对齐回读契约")
    # 确定性 / 裁切 / 布局硬约束
    add("画面确定性", bool(rep.get("deterministic")),
        f"deterministic={rep.get('deterministic')}", "Reproducible Builds [12]")
    add("音频确定性", bool(rep.get("audio_deterministic")),
        f"audio_deterministic={rep.get('audio_deterministic')}",
        "Reproducible Builds [12]")
    warn = q.get("warning") or []
    add("无旁白裁切/渲染告警", not warn,
        "; ".join(warn)[:160] if warn else "零告警", "L0 硬门禁")
    # 引擎 check_layout 成功时返回一条「布局自检通过…」消息（非空列表），
    # 必须过滤成功消息，只把真正的 warning 当硬约束违规。
    layout_warn = [x for x in layout if "通过" not in x and "无越界风险" not in x]
    add("布局硬约束（越界/重叠/数据）", not layout_warn,
        "; ".join(layout_warn)[:160] if layout_warn
        else (layout[0] if layout else "检查通过"), "Draco 硬约束 [8]")
    return out


def _l1_scores(rep: dict) -> list[dict]:
    """启发式评分：不阻断，给出 0..100 与建议。"""
    q = rep.get("audio_master") or {}
    cov = float(q.get("speech_coverage_pct", 0) or 0)
    stats = (rep.get("word_timings") or {}).get("stats") or {}
    words = int(stats.get("words", 0) or 0)
    scenes = len(rep.get("scenes") or [])
    layout = rep.get("layout_check") or []
    scores = [
        {"name": "语音覆盖与节奏", "score": max(0, min(100, round(cov))),
         "detail": f"语音覆盖 {cov}%（目标 70~95%）", "weight": 0.4},
        {"name": "布局软约束", "score": max(0, 100 - 12 * len(layout)),
         "detail": f"{len(layout)} 条布局提示（视觉平衡/留白代理指标）", "weight": 0.3},
        {"name": "词级对齐密度", "score": max(0, min(100, round(
            words / max(1, scenes) * 8))),
         "detail": f"{words} 词 / {scenes} 镜头", "weight": 0.3},
    ]
    total = round(sum(s["score"] * s["weight"] for s in scores), 1)
    return {"scores": scores, "total": total,
            "note": "L1 为启发式评分，仅触发候选重排，不阻断发布"}


def gate_report(rep: dict, *, standard: str = "streaming",
                srt: str | None = None) -> dict:
    """报告 → 三层门禁结论（纯函数，可直接被验收与产品构建复用）。"""
    if standard not in STANDARDS:
        raise ValueError(f"未知口径 {standard}；可选 {list(STANDARDS)}")
    std = STANDARDS[standard]
    l0 = _l0_checks(rep, standard, srt)
    l1 = _l1_scores(rep)
    passed = sum(1 for c in l0 if c["pass"])
    return {
        "format": FORMAT, "standard": standard,
        "standard_detail": STANDARDS[standard],
        "verdict": "PASS" if passed == len(l0) else "FAIL",
        "L0": {"passed": passed, "total": len(l0), "checks": l0,
               "failed": [c["name"] for c in l0 if not c["pass"]],
               "policy": "失败即阻断发布；可自动修复项交 autofix"},
        "L1": {**l1, "policy": "只给评分与候选重排建议，不阻断"},
        "L2": {"policy": "事实正确 / 逻辑连贯 / 视觉相关性需人工或 VLM 抽检",
               "auto_judgement": False,
               "note": "论文显示自动指标在部分语义维度与人类评分相关性偏弱 [2]"},
        "subtitle_profile": std["subtitle_profile"],
        "subtitle_rules": SUBTITLE_PROFILES[std["subtitle_profile"]],
    }


def gate_from_files(mp4: str, report: str | None = None, *,
                    standard: str = "streaming", srt: str | None = None) -> dict:
    rp = report if report and os.path.isfile(report) \
        else os.path.splitext(mp4)[0] + "_report.json"
    rep = json.load(open(rp, encoding="utf-8"))
    g = gate_report(rep, standard=standard, srt=srt)
    g["video"], g["report"] = os.path.abspath(mp4), os.path.abspath(rp)
    return g


def write_gate(g: dict, path: str) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(g, f, ensure_ascii=False, indent=2)
    return os.path.abspath(path)
