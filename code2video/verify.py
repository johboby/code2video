"""成片自动验收：把「质量」变成可重复执行的硬检查，而不是只写在报告里。"""

from __future__ import annotations

import json
import os
import re
import subprocess

import numpy as np

from .audio import SR
from .mix import integrated_lufs, true_peak_db


def _probe(path: str) -> dict:
    out = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries",
        "format=duration,size:stream=index,codec_type,codec_name,width,height,"
        "r_frame_rate,nb_frames,sample_rate,channels",
        "-of", "json", path], text=True)
    return json.loads(out)


def _decode(path: str) -> np.ndarray:
    raw = subprocess.check_output([
        "ffmpeg", "-v", "error", "-i", path, "-f", "f32le",
        "-acodec", "pcm_f32le", "-ac", "1", "-ar", str(SR), "-"])
    return np.frombuffer(raw, dtype="<f4").astype(np.float64)


def _srt_cues(path: str) -> list[tuple]:
    if not os.path.isfile(path):
        return []
    text = open(path, encoding="utf-8").read()
    pat = re.compile(r"(\d{2}):(\d{2}):(\d{2}),(\d{3}) --> (\d{2}):(\d{2}):(\d{2}),(\d{3})")
    cues = []
    for m in pat.finditer(text):
        h, mi, s, ms, h2, m2, s2, ms2 = map(int, m.groups())
        cues.append((h * 3600 + mi * 60 + s + ms / 1000,
                     h2 * 3600 + m2 * 60 + s2 + ms2 / 1000))
    return cues


def verify(mp4: str, report_path: str, srt: str | None = None,
           wav: str | None = None) -> dict:
    rep = json.load(open(report_path, encoding="utf-8"))
    from .theme_tokens import install_from
    install_from(rep)
    pr = _probe(mp4)
    streams = pr.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"), {})
    a = next((s for s in streams if s.get("codec_type") == "audio"), {})
    dur = float(pr.get("format", {}).get("duration", 0))
    checks: list[dict] = []

    def ck(name, ok, detail=""):
        checks.append({"check": name, "pass": bool(ok), "detail": str(detail)})

    # --- 视频轨 ---
    ck("视频编码 H.264", v.get("codec_name") == "h264", v.get("codec_name"))
    ck("分辨率一致", f"{v.get('width')}x{v.get('height')}" == rep.get("resolution"),
       f"{v.get('width')}x{v.get('height')} vs {rep.get('resolution')}")
    ck("帧数一致", int(v.get("nb_frames", -1)) == rep.get("total_frames"),
       f"{v.get('nb_frames')} vs {rep.get('total_frames')}")
    ck("帧率一致", v.get("r_frame_rate") == f"{rep.get('fps')}/1",
       f"{v.get('r_frame_rate')} vs {rep.get('fps')}/1")
    ck("时长一致", abs(dur - rep.get("duration_sec", 0)) <= 0.15,
       f"{dur:.3f}s vs {rep.get('duration_sec')}s")

    # --- 音频轨 ---
    ck("音轨存在", bool(a), a.get("codec_name"))
    ck("音频编码 AAC", a.get("codec_name") == "aac", a.get("codec_name"))
    ck("采样率 44100", int(a.get("sample_rate", 0)) == SR, a.get("sample_rate"))

    wav_path = wav or rep.get("audio", {}).get("path")
    if not wav_path or not os.path.isfile(wav_path):
        wav_path = os.path.splitext(mp4)[0] + ".wav"
    pcm = _decode(wav_path) if os.path.isfile(wav_path) else _decode(mp4)
    lufs, tp = integrated_lufs(pcm), true_peak_db(pcm)
    target = rep.get("audio_master", {}).get("target_lufs", -16.0)
    ck("整合响度达标", abs(lufs - target) <= 1.5, f"{lufs:.2f} LUFS (目标 {target})")
    ck("真峰值不削波", tp <= -1.0, f"{tp:.2f} dBTP")

    # --- 语音 ---
    q = rep.get("audio_master", {})
    segs = q.get("segments", [])
    ck("旁白段数覆盖全片", len(segs) == len(rep.get("scenes", [])),
       f"{len(segs)} 段 / {len(rep.get('scenes', []))} 镜头")
    # 覆盖率不能只信报告声明：用段窗口在真实时长上独立复算。
    # 段窗口同时被镜头时间码、词时间码、段内 RMS 与声学验真交叉约束，
    # 单独改百分比无法通过。口径与 mix.py 的 speech_sec/duration 一致。
    win_sec = sum(max(0.0, min(float(s.get("end_sec", 0)), dur)
                      - float(s.get("start_sec", 0))) for s in segs)
    recomputed = win_sec / dur * 100 if dur else 0.0
    declared_cov = float(q.get("speech_coverage_pct", 0))
    ck("语音覆盖率 >= 60%",
       declared_cov >= 60 and abs(recomputed - declared_cov) <= 1.0,
       f"声明 {declared_cov:.1f}% / 段窗口复算 {recomputed:.1f}% "
       f"（{win_sec:.2f}s / {dur:.2f}s）")
    ck("无旁白裁切", sum(1 for s in segs if s.get("truncated")) == 0,
       f"{sum(1 for s in segs if s.get('truncated'))} 段被裁切")
    bad = []
    scenes = {s["id"]: s for s in rep.get("scenes", [])}
    for s in segs:
        sc = scenes.get(s["scene_id"])
        if not sc:
            bad.append(s["scene_id"] + "(缺镜头)")
            continue
        lo, hi = sc["start_sec"], sc["end_sec"] + 0.24  # 允许跨镜余量
        if s["start_sec"] < lo - 0.02 or s["end_sec"] > hi + 0.02:
            bad.append(s["scene_id"])
    ck("旁白与镜头时间码对齐", not bad, ",".join(bad) or "全部落位")

    # 语音段的实际能量应高于段间：验证「有声音」不是只写在报告里
    ratios = []
    for s in segs:
        i0, i1 = int(s["start_sec"] * SR), int(min(s["end_sec"], len(pcm) / SR) * SR)
        if i1 - i0 > SR // 4:
            ratios.append(float(np.sqrt(np.mean(pcm[i0:i1] ** 2))))
    ck("音轨中存在可闻语音", ratios and min(ratios) > 0.012,
       f"段内最小 RMS {min(ratios):.4f}" if ratios else "无有效段")

    # 旁白刻意做口语化改写，用词与字幕不同是期望行为；这里只抓「完全说错内容」的错配
    from .textnorm import alignment_score, speech_chars
    cap_map = {s["id"]: s.get("caption", "") for s in rep.get("scenes", [])}
    pairs = [(s["scene_id"], cap_map.get(s["scene_id"], ""), s.get("text", "")) for s in segs]
    scored = [(sid, alignment_score(cap, nar)) for sid, cap, nar in pairs if cap]
    shared = [(sid, len(speech_chars(cap) & speech_chars(nar))) for sid, cap, nar in pairs if cap]
    worst = min((v for _, v in scored), default=1.0)
    least = min((v for _, v in shared), default=99)
    worst_id = min(scored, key=lambda x: x[1])[0] if scored else "-"
    ck("旁白与字幕无内容错配", not scored or (worst >= 0.15 and least >= 2),
       f"最低覆盖 {worst:.2f}（{worst_id}）/ 最少共享汉字 {least}")

    # 韵律非平坦：F0/时长/停顿确实有变化，而不是一条模板复制出来的机械声
    from .mix import prosody_metrics
    from .voice import VoiceConfig
    from dataclasses import dataclass as _dc
    @_dc
    class _Seg:
        text: str
    pm = q.get("prosody") or prosody_metrics(
        [_Seg(s.get("text", "")) for s in segs],
        VoiceConfig(f0=float(q.get("f0_hz", 132.0)), rate=float(q.get("rate", 1.0))))
    ck("韵律起伏与停顿达标",
       pm["f0_scale_std"] > 0.02 and pm["duration_cv"] > 0.05
       and pm["pauses_per_segment"] >= 0.5 and pm["syllables"] >= 8,
       f"F0σ={pm['f0_scale_std']} 时长CV={pm['duration_cv']} "
       f"停顿/段={pm['pauses_per_segment']}")

    # --- 字幕 ---
    srt_path = srt or rep.get("subtitles", {}).get("path")
    if not srt_path or not os.path.isfile(srt_path):
        srt_path = os.path.splitext(mp4)[0] + ".srt"
    cues = _srt_cues(srt_path)
    expect = sum(1 for s in rep.get("scenes", []) if s.get("caption"))
    ck("字幕条数一致", len(cues) == expect, f"{len(cues)} vs {expect}")
    ck("字幕覆盖到末镜头", bool(cues) and cues[-1][1] >= dur - 0.6,
       f"末条 {cues[-1][1] if cues else 0:.2f}s / 全片 {dur:.2f}s")

    # --- 确定性与自检 ---
    ck("画面确定性", rep.get("deterministic") is True, rep.get("deterministic"))
    ck("音频确定性", rep.get("audio_deterministic") is True, rep.get("audio_deterministic"))
    lc = rep.get("layout_check", [])
    ck("布局自检通过", any("通过" in x for x in lc), "; ".join(lc)[:160])
    # 多说话人：定义了角色就必须真的用不同音色，且段里的 speaker 不能是野值
    vr = q.get("voice_roles") or {}
    speakers = {s.get("speaker", "") for s in segs if s.get("speaker")}
    f0s = [float(v.get("f0", 0)) for v in vr.values() if v.get("f0")]
    if vr:
        gaps = [abs(a - b) for i, a in enumerate(f0s) for b in f0s[i + 1:]]
        distinct = len(set(f0s)) == len(f0s) and (not gaps or min(gaps) >= 20)
        unknown = speakers - set(vr)
        ck("角色音色区分与引用有效", distinct and not unknown and bool(speakers),
           f"{len(vr)} 角色 / 使用 {sorted(speakers)} / "
           f"未知角色 {sorted(unknown)} / f0 差 {min(gaps, default=0):.0f}Hz")
    else:
        ck("角色音色区分与引用有效", True, "未启用多说话人")

    # 画幅安全区：竖屏/方屏要抬升字幕，长字幕要能折行而不被截断
    from .layout import wrap
    from .renderer_compat import load_font
    try:
        w, h = (int(x) for x in str(rep.get("resolution", "0x0")).split("x"))
    except ValueError:
        w, h = 0, 0
    reserve = float(rep.get("caption_reserve", 0.095))
    unit = int(rep.get("typo_unit") or min(w, h))
    f = load_font(max(8, int(unit * 0.033)), mono=False)
    margin = 0.075 if not rep.get("aspect_label") else {
        "9:16": 0.090, "1:1": 0.085, "4:5": 0.085}.get(rep["aspect_label"], 0.075)
    max_w = w * (1 - 2 * margin) - 36
    overflow = [s["id"] for s in rep.get("scenes", [])
                if s.get("caption") and len(wrap(s["caption"], f, max_w)) > 3]
    safe = (w % 2 == 0 and h % 2 == 0 and w >= 320 and h >= 180
            and (h <= w or reserve >= 0.12) and not overflow)
    ck("画幅安全区与字幕折行", safe,
       f"{w}x{h} reserve={reserve:.3f} 超限={overflow} 偶数={w%2==0 and h%2==0}")

    # 词级时间码：由韵律规划反推，必须单调、样本级精确、且落在真实发声处
    wt = rep.get("word_timings", {})
    st = wt.get("stats") or q.get("word_timing_stats", {})
    timings = q.get("word_timings") or []
    words = [x for t in timings for x in t.get("words", [])]
    ass_path = (wt.get("ass") or {}).get("path", "")
    if not ass_path or not os.path.isfile(ass_path):
        ass_path = os.path.splitext(mp4)[0] + ".ass"
    wj = (wt.get("json") or {}).get("path", "")
    if not wj or not os.path.isfile(wj):
        wj = os.path.splitext(mp4)[0] + "_words.json"
    exact = st.get("exact_sample_match", 0)
    wave = st.get("waveform_aligned", 0)
    edge = st.get("edge_boundary_aligned", 0)
    seg_n = st.get("segments", 0)
    # 本地韵律合成：逐样本精确；神经/真人音轨：波形对齐或 Edge 服务端词边界
    aligned_n = wave + edge
    timing_exact = (aligned_n == seg_n) if aligned_n else (exact == seg_n)
    mode = "Edge 词边界" if edge else ("波形对齐" if wave else "逐样本精确")
    word_sec = st.get("word_sec", 0.0)
    speech_sec = float(q.get("speech_sec", 0) or 0)
    cover_ok = speech_sec <= 0 or abs(word_sec - speech_sec) <= max(0.6, speech_sec * 0.06)
    # 抽样核对：词时间窗内的能量应确实高于静音阈值，证明时间码没漂
    rms = []
    for x in words[::max(1, len(words) // 8)][:8]:
        i0, i1 = int(x["start_sec"] * SR), int(x["end_sec"] * SR)
        if i1 - i0 > SR // 8:
            rms.append(float(np.sqrt(np.mean(pcm[i0:i1] ** 2))))
    audible = bool(rms) and min(rms) > 0.004
    ck("词级时间码与音频一致",
       bool(words) and st.get("monotonic") is True and timing_exact
       and cover_ok and audible and os.path.isfile(ass_path) and os.path.isfile(wj),
       f"{st.get('words',0)} 词 / "
       f"{mode} {aligned_n if aligned_n else exact}/{seg_n} 段 "
       f"/ 单调 {st.get('monotonic')} "
       f"/ 覆盖 {word_sec:.2f}s vs {speech_sec:.2f}s / 最小RMS {min(rms, default=0):.4f} "
       f"/ ASS={os.path.isfile(ass_path)} JSON={os.path.isfile(wj)}")

    # 可编辑工程导出：这支片子的分镜必须能被完整导出成 Remotion 工程
    import shutil
    import tempfile
    from .remotion_export import export_remotion, validate_project
    tmp = tempfile.mkdtemp(prefix=".c2v_remotion_")
    try:
        from .timing_export import _mini_storyboard
        mini = _mini_storyboard(rep)
        er = export_remotion(mini, tmp, force=True)
        ev = validate_project(tmp)
        export_ok = (ev["ok"] and er["scenes"] == len(rep.get("scenes", []))
                     and er["duration_in_frames"] == int(rep["total_frames"])
                     and er["fps"] == int(rep["fps"]))
        ck("可编辑工程导出完整", export_ok,
           f"{er['scenes']} 镜头 / {er['duration_in_frames']} 帧 / "
           f"{er['files']} 文件 / {'; '.join(ev['issues'])[:100]}")
    except Exception as e:  # noqa: BLE001
        ck("可编辑工程导出完整", False, f"{type(e).__name__}: {e}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    # 成片可反推：报告里的结构化数据必须能还原成可编辑 spec 与 brief
    from .reverse import spec_from_report, brief_from_report
    try:
        from .spec import validate_spec
        from .planner import build_storyboard
        from .themes import get_theme
        from .brief import expand_brief
        rs = validate_spec(spec_from_report(rep))
        rsb = build_storyboard(rs, get_theme(rs["meta"]["theme"]))
        rb = brief_from_report(rep)
        bspec, _ = expand_brief(dict(rb), base_dir=os.path.dirname(os.path.abspath(mp4)))
        segs2 = {x.get("scene_id", ""): x for x in q.get("segments", [])}
        cap_ok = all(s.caption == next((x.get("caption", "") for x in rep["scenes"]
                                        if x["id"] == s.id), "") for s in rsb.scenes)
        nar_ok = all((s.narration or "") == segs2.get(s.id, {}).get("text", "")
                     for s in rsb.scenes)
        rev_ok = (rsb.total_frames == int(rep["total_frames"])
                  and len(rsb.scenes) == len(rep["scenes"])
                  and f"{rsb.width}x{rsb.height}" == rep["resolution"]
                  and cap_ok and nar_ok and bool(bspec["scenes"]))
        ck("成片可反推为可编辑需求", rev_ok,
           f"{len(rsb.scenes)} 镜头 / {rsb.total_frames} 帧 / "
           f"字幕={cap_ok} 旁白={nar_ok} / brief {len(bspec['scenes'])} 镜头")
    except Exception as e:  # noqa: BLE001
        ck("成片可反推为可编辑需求", False, f"{type(e).__name__}: {e}")

    # 版本对比与设计令牌：改一处不应让全片缓存失效，主题对比度必须达标
    from .reverse import spec_from_report
    try:
        from .diff import diff_specs
        from .theme_tokens import theme_to_tokens, inspect_tokens
        from .themes import get_theme
        import copy
        rs = spec_from_report(rep, known_types=set(
            __import__("code2video.spec", fromlist=["scene_types"]).scene_types()))
        same = diff_specs(rs, rs)
        mod = copy.deepcopy(rs)
        if mod["scenes"]:
            mod["scenes"][0]["caption"] = (mod["scenes"][0].get("caption", "") or "x") + "·改"
        changed = diff_specs(rs, mod)
        s = changed["summary"]
        tok = theme_to_tokens(get_theme(rep.get("theme", "midnight")))
        ci = inspect_tokens(tok)
        ok = (same["verdict"] == "IDENTICAL" and same["summary"]["reuse_ratio"] == 1.0
              and changed["verdict"] == "CHANGED"
              and 0 < s["reuse_ratio"] < 1.0
              and not s["audio_rerender"] and s["subtitle_rerender"]
              and s["frames_delta"] == 0 and ci["ok"])
        ck("版本对比与设计令牌", ok,
           f"自比={same['verdict']} / 改一处={s['reuse_ratio']*100:.1f}% 缓存命中 / "
           f"音频={s['audio_rerender']} 字幕={s['subtitle_rerender']} / "
           f"主题对比度={'OK' if ci['ok'] else ci['issues']}")
    except Exception as e:  # noqa: BLE001
        ck("版本对比与设计令牌", False, f"{type(e).__name__}: {e}")

    # 语音来源等级：声明要真人朗读时，绝不允许机械合成蒙混过关
    from .voice import NEURAL_BACKENDS
    backend = q.get("backend", "")
    declared = bool(q.get("require_neural", False))
    neural = backend in NEURAL_BACKENDS
    wt = q.get("word_timings") or []
    aligned = [t.get("aligned_by") for t in wt if isinstance(t, dict)]
    wave_modes = {"waveform-energy", "edge-word-boundary"}
    timing_ok = (not aligned) or (
        all(a in wave_modes for a in aligned) if neural
        else all(a not in wave_modes for a in aligned))
    voice_ok = (backend in NEURAL_BACKENDS | {"local-prosody", "none"}
                and (not declared or neural) and timing_ok)
    ck("语音来源与时间码口径一致", voice_ok,
       f"后端={backend} / 真人级={neural} / 声明要求={declared} / "
       f"词级口径={','.join(str(a) for a in set(aligned)) or '韵律规划'}")

    # Edge 神经音色：声明了 edge 风格/引擎就必须给出合法音色名，不能拿机械音配置冒充
    import re
    vn = q.get("voice", "")
    ve = q.get("voice_engine", "")
    es = q.get("edge_style")
    decl_edge = neural and (backend == "edge-tts" or bool(es)
                            or ve == "edge-tts / neural")
    name_ok = bool(re.match(r"^[a-z]{2}-[A-Z]{2}-[A-Za-z]+Neural$", str(vn)))
    ck("Edge 神经音色声明有效",
       (not decl_edge) or (name_ok and ve == "edge-tts / neural"),
       f"引擎={ve} / 音色={vn} / 风格={es or '默认'} / 合法音色名={name_ok}")

    # 服务端词边界必须真的对应这句旁白，防止拿错段的时间码来点亮字幕
    edge_segs = [t for t in wt if isinstance(t, dict)
                 and t.get("aligned_by") == "edge-word-boundary"]
    bscores = [(t.get("scene_id", ""),
                alignment_score(t.get("spoken_text", "") or t.get("text", ""),
                                t.get("boundary_text", "")))
               for t in edge_segs if t.get("boundary_text")]
    bmin = min((v for _, v in bscores), default=1.0)
    b_id = min(bscores, key=lambda x: x[1])[0] if bscores else "-"
    ck("Edge 词边界文本与朗读一致",
       (len(bscores) == len(edge_segs)) and bmin >= 0.5,
       f"{len(bscores)}/{len(edge_segs)} 段有边界文本 / 最低覆盖 {bmin:.2f}（{b_id}）"
       + (" / 未启用词边界" if not edge_segs else ""))

    # 神经后端下多说话人必须落到不同音色，不能靠对 Edge 无效的 f0 假装有两人
    vr = q.get("voice_roles") or {}
    eff = q.get("effective_voice_roles") or {}
    need_roles = neural and bool(vr) and ve == "edge-tts / neural"
    su = set(q.get("speakers_used") or [])
    v_ids = [v.get("voice", "") for v in eff.values()] if isinstance(eff, dict) else []
    role_ok = (not need_roles
               or (len(eff) == len(vr) and len(set(v_ids)) == len(v_ids)
                   and all(v_ids) and su <= set(eff)))
    ck("神经后端多说话人音色区分", role_ok,
       (f"角色 {len(vr)} / 生效音色 {sorted(set(v_ids))} / "
        f"说话人 {sorted(su)} / 风格回退 {q.get('edge_style_fallback_scenes', [])}")
       if need_roles else "不适用（非 Edge 神经音色或未启用多说话人）")

    # 声学验真：不信报告声明，直接从波形判断是否本地共振峰合成冒充真人级音源
    from .audio_forensics import voice_forensics, speaker_timbre
    forensics = voice_forensics(pcm, segs, q)
    timbre = speaker_timbre(pcm, segs)
    claimed = declared or neural
    ck("音源声学特征与声明一致",
       (not claimed) or forensics["verdict"] != "formant-like",
       f"声明真人级={claimed} / 声学判定={forensics['verdict']} / "
       f"内容特定增益 {forensics['mean_gain']:.3f}（阈值 {forensics['gain_threshold']}）"
       f" / 抽查 {forensics['segments_checked']} 段"
       + ("（未声明，仅记录）" if not claimed else ""))

    multi = len(timbre["speakers"]) > 1
    ck("多角色声学音色确有区分", (not multi) or timbre["distinct"],
       (f"{len(timbre['speakers'])} 角色 / 谱形心差 {timbre['max_gap_hz']}Hz "
        f"（阈值 {timbre['gap_threshold_hz']}Hz）/ "
        + ", ".join(f"{k}={v['band_centroid_hz']}Hz" for k, v in timbre["speakers"].items()))
       if multi else "未启用多说话人")

    # 反推无损性：报告带出片输入快照时，画面 props 必须逐镜头还原；
    # 老成片没有快照则明确标「不适用」，不假装无损。
    from .snapshot import read_snapshot
    raw_snap = rep.get("spec_snapshot")
    snap = read_snapshot(rep)
    if raw_snap and snap is None:
        ck("反推画面数据无损", False, "报告含 spec_snapshot 但格式/哈希校验失败")
    elif snap:
        rs = spec_from_report(rep)
        by = {x.get("id", ""): x.get("props") or {} for x in snap["scenes"]}
        bad = [s["id"] for s in rs["scenes"]
               if (s.get("props") or {}) != by.get(s["id"])]
        meta_ok = rs["meta"].get("lossless") is True
        ck("反推画面数据无损", not bad and meta_ok and len(by) == len(rs["scenes"]),
           f"快照 {len(by)} 镜头 / 还原 {len(rs['scenes']) - len(bad)} / "
           f"不一致 {bad} / lossless={meta_ok} / sha={str(raw_snap.get('sha256',''))[:12]}")
    else:
        ck("反推画面数据无损", True, "历史成片无输入快照（有损反推），不适用")

    # 剪辑来源可追溯：remix 出的片子必须逐镜头记录来自哪支成片、是否无损，
    # 且与报告的 spec_snapshot 同一份输入；普通成片标「不适用」。
    rm = rep.get("remix")
    if rm:
        from .snapshot import read_snapshot
        origins = rm.get("origins") or []
        ids = [s.get("id", "") for s in rep.get("scenes", [])]
        clips = rm.get("clips") or []
        snap_sha = (rep.get("spec_snapshot") or {}).get("sha256", "")
        # 清单 sha 是「剪辑产出的 spec」，渲染快照 sha 是「命令行覆盖后的最终输入」，
        # 两者本就可能不同；要求的是两份记录都在且来源映射/时间轴严格自洽。
        ok = (rm.get("ok") is True and len(origins) == len(ids)
              and [o.get("scene_id") for o in origins] == ids
              and all(o.get("video") and o.get("origin_scene_id")
                      and isinstance(o.get("clip"), int) and 0 <= o["clip"] < len(clips)
                      for o in origins)
              and rm.get("scenes") == len(ids)
              and rm.get("frames") == int(rep.get("total_frames", -1))
              and abs(float(rm.get("duration_sec", -1))
                      - float(rep.get("duration_sec", -2))) < 0.02
              and len(str(rm.get("spec_sha256", ""))) == 16
              and bool(snap_sha)
              and (not rm.get("lossless") or read_snapshot(rep) is not None))
        ck("剪辑来源可追溯", ok,
           f"{len(origins)} 条来源 / {len(ids)} 镜头 / 素材 {len(clips)} 支 / "
           f"无损={rm.get('lossless')} / 清单sha={str(rm.get('spec_sha256',''))[:12]} / "
           f"渲染快照sha={snap_sha[:12]}")
    else:
        ck("剪辑来源可追溯", True, "非剪辑成片，不适用")

    # 来源谱系：剪辑片必须逐代可追溯，报告/快照/逐镜头 origins 三者一致。
    # 老片与非剪辑成片标「不适用」，不假装可追溯。
    from .provenance import from_report, verify_provenance
    p = from_report(rep)
    if p:
        ok_p, detail_p = verify_provenance(p)
        snap_meta = ((rep.get("spec_snapshot") or {}).get("spec") or {}).get("meta") or {}
        snap_p = snap_meta.get("provenance")
        ids = [s.get("id", "") for s in rep.get("scenes", [])]
        origins = p.get("origins") or []
        rm = rep.get("remix") or {}
        same_snapshot = (isinstance(snap_p, dict)
                         and snap_p.get("lineage_sha256") == p.get("lineage_sha256")
                         and snap_p.get("generation") == p.get("generation"))
        same_origins = [o.get("scene_id") for o in origins] == ids
        anchor_ok = not rm or p.get("spec_sha256") == rm.get("spec_sha256")
        ck("来源谱系完整", ok_p and same_snapshot and same_origins and anchor_ok,
           f"{detail_p} / 快照谱系={same_snapshot} / 逐镜头={same_origins} / "
           f"锚点={anchor_ok} / 叶节点待 --provenance 展开")
    else:
        ck("来源谱系完整", True, "非剪辑成片或历史片，不适用")

    # 产品交付契约：报告带 product 标记时，IR / 约束 / 范式必须与复算结果一致
    prod = rep.get("product")
    if prod:
        from .ir import ir_from_spec, verify_ir
        from .constraints import solve as _solve
        from .paradigm import paradigm_map
        from .snapshot import read_snapshot
        from .planner import build_storyboard
        from .themes import get_theme
        snap = read_snapshot(rep)
        ok_prod = snap is not None
        detail_p = "缺输入快照"
        if ok_prod:
            ir = ir_from_spec(snap)
            ok_ir, d_ir = verify_ir(ir, snap)
            sb = build_storyboard(snap, get_theme(snap["meta"]["theme"]))
            cons = _solve(sb, sb.theme)
            pm = paradigm_map(os.path.abspath(os.path.join(
                os.path.dirname(__file__), "..")) )
            ok_prod = (ok_ir and str(prod.get("ir_sha256")) == ir["content_sha256"]
                       and ir["timeline"]["total_frames"] == int(rep["total_frames"])
                       and prod.get("constraint_verdict") == cons["verdict"]
                       and prod.get("paradigms_implemented") == pm["implemented"]
                       and cons["hard"]["violations"] == 0)
            detail_p = (f"IR {d_ir} / 约束 {cons['verdict']} / "
                        f"范式 {pm['implemented']}/{pm['cards']} / "
                        f"sha={str(prod.get('ir_sha256',''))[:12]}")
        ck("产品交付契约自洽", ok_prod, detail_p)
    else:
        ck("产品交付契约自洽", True, "非产品构建成片，不适用")

    # 标准门禁口径：只核对门禁结构可判定且分层策略正确，不要求历史成片全绿
    from .standards import gate_report, STANDARDS, SUBTITLE_PROFILES
    try:
        std = str(prod.get("standard", "streaming")) if prod else "streaming"
        g = gate_report(rep, standard=std)
        l0 = g["L0"]["checks"]
        ok_gate = (g["standard"] in STANDARDS
                   and g["subtitle_profile"] in SUBTITLE_PROFILES
                   and len(l0) >= 8
                   and all("name" in c and "pass" in c and "standard" in c
                           for c in l0)
                   and g["L1"]["policy"].endswith("不阻断")
                   and g["L2"]["auto_judgement"] is False
                   and g["L0"]["policy"].startswith("失败即阻断"))
        ck("标准门禁口径可判定", ok_gate,
           f"{std} / L0 {g['verdict']} {g['L0']['passed']}/{g['L0']['total']} / "
           f"L1 {g['L1']['total']} / L2 不自动判定 / 字幕口径 {g['subtitle_profile']}")
    except Exception as e:  # noqa: BLE001
        ck("标准门禁口径可判定", False, f"{type(e).__name__}: {e}")

    # 交付媒体齐全：产品构建必须带人可看的镜头墙/音频图与单个成品包。
    # 解压成品包后单独复核时，包文件不在旁边属正常，标「未随包分发」不误报。
    prod = rep.get("product")
    if prod:
        import zipfile
        base = os.path.dirname(os.path.abspath(report_path))
        previews = {"contact.png": "镜头墙", "audio.png": "音频分析图"}
        bad, seen = [], []
        for fn, label in previews.items():
            p = os.path.join(base, fn)
            if os.path.isfile(p) and os.path.getsize(p) > 0:
                seen.append(fn)
            else:
                bad.append(f"缺{label} {fn}")
        pkg_name = str(prod.get("package_name") or "")
        pkg = next((p for p in (os.path.join(os.path.dirname(base), pkg_name),
                                os.path.join(base, pkg_name))
                    if pkg_name and os.path.isfile(p)), "")
        pkg_detail = "成品包未随交付目录分发"
        if pkg:
            try:
                with zipfile.ZipFile(pkg) as z:
                    names = z.namelist()
                has_mp4 = any(n.endswith("video.mp4") for n in names)
                has_png = any(n.endswith("contact.png") for n in names)
                pkg_detail = f"包 {os.path.basename(pkg)} / {len(names)} 文件 / " \
                             f"成片={has_mp4} 预览={has_png}"
                if not (has_mp4 and has_png):
                    bad.append("成品包缺成片或预览图")
            except Exception as e:  # noqa: BLE001
                bad.append(f"成品包不可读 {type(e).__name__}")
        ck("交付媒体与成品包齐全", not bad,
           ("镜头墙+音频图齐全" if not seen else "、".join(seen))
           + f" / {pkg_detail}" + (f" / {'; '.join(bad)}" if bad else ""))
    else:
        ck("交付媒体与成品包齐全", True, "非产品构建成片，不适用")

    # 离线审片台：产品构建必须带自包含、可离线打开、字幕轨同步的 index.html
    if rep.get("product"):
        from .review_deck import verify_review
        base_dir = os.path.dirname(os.path.abspath(report_path))
        ok_r, detail_r = verify_review(base_dir)
        ck("审片台离线自洽", ok_r, detail_r)
    else:
        ck("审片台离线自洽", True, "非产品构建成片，不适用")

    ck("无渲染告警", not q.get("warning"), "; ".join(q.get("warning", []))[:160])

    passed = sum(1 for c in checks if c["pass"])
    return {
        "file": os.path.abspath(mp4),
        "verdict": "PASS" if passed == len(checks) else "FAIL",
        "passed": passed,
        "total": len(checks),
        "duration_sec": round(dur, 2),
        "checks": checks,
        "audio_forensics": forensics,
        "speaker_timbre": timbre,
    }
