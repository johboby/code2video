"""音频母带：EQ、压缩、旁白躲避（ducking）、EBU R128 响度归一化、限幅与质量度量。

纯 NumPy/Scipy 实现，固定输入 -> 固定输出，可逐样本复现。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from scipy.signal import lfilter

from .audio import SR, synthesize
from .voice import VoiceConfig, select_backend, probe_backends
from . import voice as _voice


# ---------------------------------------------------------------- 基础处理

def _highpass(x: np.ndarray, fc: float = 80.0) -> np.ndarray:
    r = math.exp(-2 * math.pi * fc / SR)
    return lfilter([1, -1], [1, -r], x)


def _presence(x: np.ndarray, gain_db: float = 2.4) -> np.ndarray:
    """3.2kHz 附近轻微提升，改善辅音清晰度。"""
    f0, q = 3200.0, 0.9
    w0 = 2 * math.pi * f0 / SR
    alpha = math.sin(w0) / (2 * q)
    A = 10 ** (gain_db / 40)
    b = [1 + alpha * A, -2 * math.cos(w0), 1 - alpha * A]
    a = [1 + alpha / A, -2 * math.cos(w0), 1 - alpha / A]
    return lfilter(np.array(b) / a[0], np.array(a) / a[0], x)


def _compress(x: np.ndarray, threshold: float = 0.22, ratio: float = 2.6,
              attack: float = 0.006, release: float = 0.16) -> np.ndarray:
    """软拐点包络压缩，让旁白音量更稳、不像朗读机。"""
    env = np.abs(x)
    a, r = math.exp(-1 / (attack * SR)), math.exp(-1 / (release * SR))
    smooth = np.empty_like(env)
    acc = 0.0
    for i, v in enumerate(env):
        acc = a * acc + (1 - a) * v if v < acc else r * acc + (1 - r) * v
        smooth[i] = acc
    over = np.maximum(smooth - threshold, 0)
    gain = np.where(smooth > 1e-7, (threshold + over / ratio) / np.maximum(smooth, 1e-7), 1.0)
    return x * np.clip(gain, 0.15, 1.0)


def _envelope(x: np.ndarray, attack: float = 0.025, release: float = 0.30) -> np.ndarray:
    a, r = math.exp(-1 / (attack * SR)), math.exp(-1 / (release * SR))
    out = np.empty_like(x)
    acc = 0.0
    e = np.abs(x)
    for i, v in enumerate(e):
        acc = a * acc + (1 - a) * v if v < acc else r * acc + (1 - r) * v
        out[i] = acc
    return out


def duck(music: np.ndarray, voice: np.ndarray, depth_db: float = -9.0) -> np.ndarray:
    """旁白出现时自动压低配乐（sidechain ducking 的确定性实现）。"""
    n = min(len(music), len(voice))
    env = _envelope(voice[:n])
    peak = env.max() or 1.0
    activity = np.clip(env / (peak * 0.32), 0, 1)
    # 平滑攻击/释放，避免抽吸感
    a, r = math.exp(-1 / (0.030 * SR)), math.exp(-1 / (0.34 * SR))
    g = np.empty(n)
    acc = 0.0
    for i, v in enumerate(activity):
        acc = a * acc + (1 - a) * v if v < acc else r * acc + (1 - r) * v
        g[i] = acc
    factor = 10 ** (depth_db / 20)
    m = music.copy()
    m[:n] *= (1 - (1 - factor) * g)
    return m


# ---------------------------------------------------------------- 响度度量

def _k_weight(x: np.ndarray) -> np.ndarray:
    """EBU R128 K-weighting 近似（high-shelf + high-pass）。"""
    # RLB high-pass @ 38Hz
    fc, q = 38.0, 0.5
    w = 2 * math.pi * fc / SR
    alpha = math.sin(w) / (2 * q)
    b = [1, -2, 1]
    a = [1 + alpha, -2 * math.cos(w), 1 - alpha]
    y = lfilter(np.array(b) / a[0], np.array(a) / a[0], x)
    # high-shelf +4dB @ 1681Hz
    f0, G = 1681.97, 4.0
    A = 10 ** (G / 40)
    w0 = 2 * math.pi * f0 / SR
    alpha = math.sin(w0) / 2 * math.sqrt((A + 1 / A) * (1 / 0.707 - 1) + 2)
    c = math.cos(w0)
    bs = [A * ((A + 1) + (A - 1) * c + 2 * math.sqrt(A) * alpha),
          -2 * A * ((A - 1) + (A + 1) * c),
          A * ((A + 1) + (A - 1) * c - 2 * math.sqrt(A) * alpha)]
    as_ = [(A + 1) - (A - 1) * c + 2 * math.sqrt(A) * alpha,
           2 * ((A - 1) - (A + 1) * c),
           (A + 1) - (A - 1) * c - 2 * math.sqrt(A) * alpha]
    return lfilter(np.array(bs) / as_[0], np.array(as_) / as_[0], y)


def integrated_lufs(x: np.ndarray) -> float:
    """400ms 块 + 绝对/相对门限的整合响度（LUFS）。"""
    if len(x) < SR // 2:
        return -70.0
    y = _k_weight(x)
    step, hop = int(0.4 * SR), int(0.1 * SR)  # 75% 重叠
    powers = []
    for i in range(0, max(1, len(y) - step), hop):
        block = y[i:i + step]
        if len(block) < step:
            break
        powers.append(float(np.mean(block ** 2)))
    if not powers:
        return -70.0
    p = np.array(powers)
    abs_gate = 10 ** ((-70 + 0.691) / 10)
    p = p[p > abs_gate]
    if len(p) == 0:
        return -70.0
    rel = np.mean(p) * 10 ** (-10 / 10)
    gated = p[p > rel]
    if len(gated) == 0:
        return -70.0
    return -0.691 + 10 * math.log10(float(np.mean(gated)))


def true_peak_db(x: np.ndarray) -> float:
    peak = float(np.max(np.abs(x))) or 1e-9
    return 20 * math.log10(peak)


def _soft_limit(x: np.ndarray, ceiling: float) -> np.ndarray:
    """只压缩超阈部分，保留整体动态，避免整体降增益导致响度偏离目标。"""
    a = 10 ** (ceiling / 20)
    ax = np.abs(x)
    knee = a * 0.86
    over = np.maximum(ax - knee, 0)
    shaped = knee + (a - knee) * np.tanh(over / (a - knee))
    return np.sign(x) * np.where(ax > knee, np.minimum(ax, shaped), ax)


def normalize_loudness(x: np.ndarray, target: float = -16.0,
                       tp_ceiling: float = -1.5) -> np.ndarray:
    cur = integrated_lufs(x)
    if cur < -69:
        return x
    y = x * 10 ** ((target - cur) / 20)
    if true_peak_db(y) > tp_ceiling:
        y = _soft_limit(y, tp_ceiling)
        # 软限幅会略降响度，做一次温和补偿后再次限幅
        cur2 = integrated_lufs(y)
        y = _soft_limit(y * 10 ** (min(0.8, target - cur2) / 20), tp_ceiling)
    return np.clip(y, -1.0, 1.0)


# ---------------------------------------------------------------- 旁白时间线

@dataclass
class NarrationSegment:
    scene_id: str
    text: str
    start_sec: float
    end_sec: float
    duration: float
    scene_start: float
    scene_end: float
    rate_used: float
    speaker: str = ""
    timing: dict | None = None
    truncated: bool = False


def synth_cached(text: str, cfg: VoiceConfig, backend, cache_dir: str | None) -> tuple:
    """返回 (音频, 元信息)；元信息与音频一起缓存，保证缓存命中时词级时间码不丢。"""
    import hashlib, os, json
    if not cache_dir:
        return backend.synth_with_meta(text, cfg)
    os.makedirs(cache_dir, exist_ok=True)
    key = hashlib.md5(
        f"{backend.name}|{cfg.voice}|{cfg.f0}|{cfg.rate}|{cfg.pitch}|{cfg.style}"
        f"|{getattr(cfg, 'voice_role', '')}|{getattr(cfg, 'volume', 1.0)}"
        f"|{getattr(cfg, 'scene_id', '')}|{text}"
        .encode()).hexdigest()[:20]
    path = os.path.join(cache_dir, key + ".npy")
    meta_path = os.path.join(cache_dir, key + ".meta.json")
    if os.path.isfile(path):
        meta = {}
        if os.path.isfile(meta_path):
            with open(meta_path, encoding="utf-8") as f:
                meta = json.load(f)
        return np.load(path), meta
    wav, meta = backend.synth_with_meta(text, cfg)
    np.save(path, wav)
    if meta:
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False)
    return wav, meta


def time_stretch(wav: np.ndarray, speed: float) -> np.ndarray:
    """对真人/神经录音做保持音高的时间伸缩（FFmpeg atempo，支持链式突破 2.0 上限）。"""
    import subprocess
    if abs(speed - 1.0) < 0.005:
        return wav
    speed = max(0.5, min(3.0, float(speed)))
    parts, left = [], speed
    while left > 2.0:
        parts.append("atempo=2.0")
        left /= 2.0
    parts.append(f"atempo={left:.4f}")
    p = subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "f32le", "-ar", str(SR), "-ac", "1",
         "-i", "-", "-filter:a", ",".join(parts),
         "-f", "f32le", "-acodec", "pcm_f32le", "-ar", str(SR), "-ac", "1", "-"],
        input=np.asarray(wav, dtype="<f4").tobytes(), capture_output=True)
    if p.returncode != 0:
        return wav
    return np.frombuffer(p.stdout, dtype="<f4").astype(np.float64).copy()


def _trim_to_sentence(wav: np.ndarray, limit: int) -> np.ndarray:
    """确实放不下时，在句间静音处裁切并淡出，避免把字切断。"""
    if len(wav) <= limit:
        return wav
    win = wav[:limit]
    # 在尾部 40% 内找能量最低的 20ms 窗口作为切点
    lo = int(limit * 0.6)
    block = max(1, int(0.020 * SR))
    best, best_e = limit, float("inf")
    for i in range(lo, limit - block, block):
        e = float(np.mean(wav[i:i + block] ** 2))
        if e < best_e:
            best_e, best = e, i
    win = wav[:max(best, block)]
    fade = min(int(0.035 * SR), len(win) // 2)
    if fade > 0:
        win = win.copy()
        win[-fade:] *= np.linspace(1, 0, fade)
    return win


def build_narration(sb, cfg: VoiceConfig, *, cache_dir: str | None = None) -> tuple:
    """把每个场景的 narration 合成并按时间码铺成一条旁白轨。"""
    backend = select_backend(cfg)
    duration = sb.total_frames / sb.fps
    n = int(math.ceil((duration + 0.4) * SR))
    track = np.zeros(n)
    segments: list[NarrationSegment] = []
    warnings: list[str] = []
    if backend is None:
        return track, segments, warnings, None, {}, {}

    lead = 0.14
    roles = sb.meta.get("voice_roles", {}) or {}
    role_info: dict = {}
    style_fallbacks: list[str] = []
    if (backend.name == "edge-tts" and roles
            and getattr(cfg, "auto_voice_roles", True)):
        # Edge 不读 f0，多说话人必须落到不同 voice 上，否则是同一个人念完全片
        roles, role_info = _voice.auto_assign_edge_voices(roles, cfg.voice)
    for s in sb.scenes:
        text = (s.narration or s.caption or "").strip()
        if not text:
            continue
        ss, se = s.start / sb.fps, s.end / sb.fps
        pos = ss + lead
        # 保证不与上一段旁白重叠
        if segments:
            pos = max(pos, segments[-1].end_sec + 0.10)
        # 允许人声跨过镜头切点一点点，比被硬切自然
        avail = se - pos + 0.22
        if avail <= 0.3:
            warnings.append(f"{s.id} 镜头过短，旁白已跳过")
            continue

        c0 = VoiceConfig(**cfg.__dict__)
        c0.scene_id = s.id
        role = roles.get(getattr(s, "speaker", ""), {})
        for k in ("f0", "rate", "pitch", "style", "voice", "voice_role", "volume"):
            if k in role:
                setattr(c0, k, role[k])
        wav, meta = synth_cached(text, c0, backend, cache_dir)
        if isinstance(meta, dict) and meta.get("edge_style_fallback"):
            style_fallbacks.append(s.id)
        wav = _compress(_presence(_highpass(wav)))
        dur = len(wav) / SR
        truncated = False
        used_cfg = c0

        # 自适应语速：一次求解，避免"超了再试"的来回抖动
        target = avail * 0.94
        if dur > target:
            need = min(1.60, dur / max(0.1, target))
            meta2 = meta
            if need > 1.005:
                if backend.name in ("segments-dir", "external-track"):
                    # 真人录音无法「调语速重合成」，只能保持音高地轻微加速
                    wav2 = time_stretch(wav, need)
                    used_cfg = VoiceConfig(**{**used_cfg.__dict__,
                                              "rate": used_cfg.rate * need})
                else:
                    cf = VoiceConfig(**{**used_cfg.__dict__, "rate": used_cfg.rate * need})
                    wav2, meta2 = synth_cached(text, cf, backend, cache_dir)
                    wav2 = _compress(_presence(_highpass(wav2)))
                    used_cfg = cf
                if len(wav2) < len(wav):
                    wav, dur, meta = wav2, len(wav2) / SR, meta2
        if dur > avail:
            wav = _trim_to_sentence(wav, int(avail * SR))
            dur = len(wav) / SR
            truncated = True
            warnings.append(f"{s.id} 文案偏长，已在句间静音处收尾（{dur:.2f}s）")

        i0 = int(pos * SR)
        i1 = min(n, i0 + len(wav))
        track[i0:i1] += wav[: i1 - i0]
        from .word_timing import (segment_timing, align_words_to_audio,
                                 timing_from_edge_boundary)
        if isinstance(meta, dict) and "word_boundary" in meta:
            # edge-tts 服务端词边界：精确、无需识别模型、与波形同源
            timing = timing_from_edge_boundary(
                text, used_cfg, wav, meta["word_boundary"], pos, s.id,
                getattr(s, "speaker", ""))
        elif backend.name in ("local-prosody",):
            # 本地合成器：音节样本数由自己规划，时间码可逐样本反推
            timing = segment_timing(text, used_cfg, len(wav), pos, s.id,
                                    getattr(s, "speaker", ""))
        else:
            # 神经 TTS / 真人录音：必须按真实波形能量谷对齐，不能沿用假设计时表
            timing = align_words_to_audio(text, used_cfg, wav, pos, s.id,
                                          getattr(s, "speaker", ""))
        segments.append(NarrationSegment(
            scene_id=s.id, text=text, start_sec=round(pos, 3),
            end_sec=round(pos + min(dur, (i1 - i0) / SR), 3),
            duration=round(min(dur, (i1 - i0) / SR), 3),
            scene_start=round(ss, 3), scene_end=round(se, 3),
            rate_used=round(used_cfg.rate, 3),
            speaker=getattr(s, "speaker", ""), timing=timing, truncated=truncated,
        ))
    return (track, segments, warnings, backend, probe_backends(cfg),
            {"roles": role_info, "style_fallback": style_fallbacks})


def prosody_metrics(segments, cfg: VoiceConfig) -> dict:
    """韵律规划的客观代理指标：F0 起伏、时长变化、停顿分布。

    韵律若被压成一条平坦模板，听感就会机械；这里把「是否有起伏」量化进报告，
    验收再用同一口径做硬检查。纯计算，不触碰音频、不引入随机性。
    """
    f0s, durs, pauses, syl_count = [], [], 0, 0
    for seg in segments:
        syls = _voice.plan_prosody(seg.text, cfg)
        syl_count += len(syls)
        for s in syls:
            f0s.append(s.f0_scale)
            durs.append(s.dur)
            if s.pause_after > 0:
                pauses += 1
    f0 = np.array(f0s, dtype=np.float64)
    du = np.array(durs, dtype=np.float64)
    return {
        "syllables": syl_count,
        "segments": len(segments),
        "f0_scale_std": round(float(f0.std()), 4) if f0.size else 0.0,
        "f0_scale_range": round(float(f0.max() - f0.min()), 4) if f0.size else 0.0,
        "duration_cv": round(float(du.std() / du.mean()), 4) if du.size else 0.0,
        "pause_count": pauses,
        "pauses_per_segment": round(pauses / len(segments), 2) if segments else 0.0,
    }


# ---------------------------------------------------------------- 主混音

def master(sb, cfg: VoiceConfig, *, cache_dir: str | None = None,
           duck_db: float = -9.0, target_lufs: float = -16.0) -> tuple:
    """配乐 + 旁白 -> 母带 WAV，并返回质量报告。"""
    duration = sb.total_frames / sb.fps
    n = int(math.ceil((duration + 0.35) * SR))
    music = synthesize(duration + 0.35, sb.bpm, sb.audio_style) if sb.audio_enabled and sb.audio_style != "none" \
        else np.zeros(n)
    music = music[:n] if len(music) >= n else np.pad(music, (0, n - len(music)))

    voice, segments, warnings, backend, probes, voice_meta = build_narration(
        sb, cfg, cache_dir=cache_dir)
    voice = voice[:n] if len(voice) >= n else np.pad(voice, (0, n - len(voice)))

    music_lufs = integrated_lufs(music)
    music_ducked = duck(music, voice, duck_db) if np.any(voice) else music
    voice_lufs = integrated_lufs(voice) if np.any(voice) else -70.0
    # 旁白相对配乐抬 2dB，保证听得清但不压耳
    voice_gain = 10 ** (2.0 / 20) if np.any(voice) else 1.0
    mixed = music_ducked * 0.92 + voice * voice_gain
    out = normalize_loudness(mixed, target_lufs)

    speech_sec = sum(x.duration for x in segments)
    coverage = speech_sec / duration * 100 if duration else 0
    active = np.abs(voice) > 0.008
    duck_mean = 20 * math.log10(
        float(np.mean(np.abs(music_ducked[active])) / (np.mean(np.abs(music[active])) + 1e-9))
    ) if np.any(active) and np.mean(np.abs(music[active])) > 1e-9 else 0.0

    from .word_timing import timing_stats
    timings = [x.timing for x in segments if x.timing]
    neural = bool(backend and backend.name in _voice.NEURAL_BACKENDS)
    edge_style = None
    if neural:
        edge_style = (getattr(backend, "edge_style_used", None)
                      or _voice.EDGE_STYLE_MAP.get(cfg.style))
    voice_engine = ("edge-tts / neural" if neural and
                    (backend.name == "edge-tts" or edge_style)
                    else backend.name if neural else "formant")
    quality = {
        "backend": backend.name if backend else "none",
        "neural_voice": bool(backend and backend.name in _voice.NEURAL_BACKENDS),
        "require_neural": bool(cfg.require_neural),
        "backend_note": _voice.BACKEND_NOTE or "按配置固定后端",
        "available_backends": probes,
        "voice": cfg.voice if neural else "prosody-synth",
        "voice_engine": voice_engine,
        "edge_style": edge_style,
        "voice_role": cfg.voice_role if neural else "",
        "f0_hz": cfg.f0,
        "rate": cfg.rate,
        "style": cfg.style,
        "segments": [
            {"scene_id": x.scene_id, "text": x.text,
             "start_sec": x.start_sec, "end_sec": x.end_sec,
             "duration": x.duration, "rate_used": x.rate_used,
             "speaker": x.speaker, "truncated": x.truncated}
            for x in segments
        ],
        "voice_roles": dict(sb.meta.get("voice_roles", {}) or {}),
        "effective_voice_roles": voice_meta.get("roles", {}),
        "edge_style_fallback_scenes": voice_meta.get("style_fallback", []),
        "speakers_used": sorted({x.speaker for x in segments if x.speaker}),
        "speech_sec": round(speech_sec, 2),
        "speech_coverage_pct": round(coverage, 1),
        "integrated_lufs": round(integrated_lufs(out), 2),
        "target_lufs": target_lufs,
        "true_peak_db": round(true_peak_db(out), 2),
        "music_lufs_before_duck": round(music_lufs, 2),
        "voice_lufs": round(voice_lufs, 2),
        "duck_depth_db": duck_db,
        "measured_duck_db": round(duck_mean, 2),
        "prosody": prosody_metrics(segments, cfg),
        "word_timings": timings,
        "word_timing_stats": timing_stats(timings),
        "sample_rate": SR,
        "duration_sec": round(len(out) / SR, 2),
        "warning": warnings,
    }
    return out, quality


def write_wav_f32(path: str, x: np.ndarray) -> str:
    import os
    import wave
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    pcm = np.clip(x, -1, 1)
    data = (pcm * 32767).astype("<i2").tobytes()
    with wave.open(path, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(SR)
        f.writeframes(data)
    return os.path.abspath(path)
