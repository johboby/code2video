"""音源声学验真：从成片波形判断旁白是否由本地共振峰合成器产生。

与「看报告声明」不同，这里只信波形。把报告里每段旁白文本用本地合成器现场重建，
经过同一条语音处理链，再比较两者的**对数频带包络序列**；关键是「内容特定匹配增益」：

    own  = match(成片段_i, 重建句_i)
    cross = mean_j≠i match(成片段_i, 重建句_j)
    gain = own - cross

同款合成器念不同句子也有约 0.5 的固有包络相似度，扣掉这个基线后，
同源段落会明显更高（实测 0.09~0.24）；换成别的音源念同一句文本时，
「念这句」并不比「念别的句子」更匹配（实测 -0.03~0.07）。配乐 duck、
响度归一化与 AAC 编码都在实测样本内，判据对它们稳健。

完全离线、确定性、不依赖模型权重；结论只说「检出 / 未检出本地合成痕迹」，
不把「未检出」包装成「确认真人」。
"""

from __future__ import annotations

import hashlib

import numpy as np
from scipy.signal import get_window

from .audio import SR

_N_FFT = 1024
_HOP = 256
_BANDS = 24
_F_LO, _F_HI = 80.0, 8000.0
_SLIDE = 12
# 内容特定匹配增益阈值；同源 >=0.09，异源 <=0.065（见 selftest 标定契约）
FORMANT_GAIN_THRESHOLD = 0.09
FORMANT_MATCH_MIN = 0.64

_env_cache: dict[str, np.ndarray] = {}


def spectral_envelope(pcm: np.ndarray, sr: int = SR) -> np.ndarray:
    """(frames, bands) 对数频带能量包络，逐帧去均值并 L2 归一。"""
    x = np.asarray(pcm, dtype=np.float64)
    if x.size < _N_FFT:
        x = np.pad(x, (0, _N_FFT - x.size))
    win = get_window("hann", _N_FFT, fftbins=True)
    n_frames = 1 + (x.size - _N_FFT) // _HOP
    idx = np.arange(_N_FFT)[None, :] + _HOP * np.arange(n_frames)[:, None]
    spec = np.abs(np.fft.rfft(x[idx] * win, axis=1)) ** 2
    freqs = np.fft.rfftfreq(_N_FFT, 1 / sr)
    edges = np.geomspace(_F_LO, _F_HI, _BANDS + 1)
    out = np.zeros((n_frames, _BANDS))
    for b in range(_BANDS):
        m = (freqs >= edges[b]) & (freqs < edges[b + 1])
        if m.any():
            out[:, b] = spec[:, m].sum(axis=1)
    out = np.log1p(out * 64.0)
    out -= out.mean(axis=1, keepdims=True)
    return out / np.maximum(np.linalg.norm(out, axis=1, keepdims=True), 1e-8)


def _resample_env(env: np.ndarray, n: int) -> np.ndarray:
    if env.shape[0] == n:
        return env
    src = np.linspace(0, 1, env.shape[0])
    dst = np.linspace(0, 1, n)
    return np.stack([np.interp(dst, src, env[:, b]) for b in range(env.shape[1])], axis=1)


def envelope_match(a_pcm: np.ndarray, b_pcm: np.ndarray, sr: int = SR) -> float:
    """两段音频的谱包络轮廓相似度 0..1（允许 ±12 帧平移后取最佳）。"""
    ea, eb = spectral_envelope(a_pcm, sr), spectral_envelope(b_pcm, sr)
    n = min(ea.shape[0], eb.shape[0], 600)
    if n < 8:
        return 0.0
    return _env_similarity(_resample_env(ea, n), _resample_env(eb, n))


def _env_similarity(ea: np.ndarray, eb: np.ndarray) -> float:
    n = len(ea)
    best = 0.0
    for d in range(-_SLIDE, _SLIDE + 1, 3):
        x, y = (ea[d:], eb[: n - d]) if d >= 0 else (ea[: n + d], eb[-d:])
        if len(x) < 16:
            continue
        c = np.sum(x * y, axis=1) / np.maximum(
            np.linalg.norm(x, axis=1) * np.linalg.norm(y, axis=1), 1e-8)
        best = max(best, float(np.mean(c)))
    return float(np.clip(best, 0.0, 1.0))


def rebuild_formant(text: str, f0: float = 132.0, rate: float = 1.0,
                    style: str = "narration") -> tuple[np.ndarray, np.ndarray]:
    """按报告配置现场重建同款本地合成音，并过同一条语音处理链。"""
    from .mix import _compress, _highpass, _presence
    from .voice import VoiceConfig, local_synth

    key = hashlib.md5(f"{text}|{f0}|{rate}|{style}".encode()).hexdigest()[:20]
    if key in _env_cache:
        return _env_cache[key]
    cfg = VoiceConfig(f0=float(f0), rate=float(rate), style=style or "narration")
    wav = _compress(_presence(_highpass(local_synth(text, cfg))))
    env = spectral_envelope(wav)
    _env_cache[key] = (wav, env)
    return wav, env


def voice_forensics(pcm: np.ndarray, segs: list[dict], quality: dict,
                    *, sr: int = SR, max_segments: int = 5) -> dict:
    """对成片旁白段做音源验真，返回可审计的诊断。"""
    f0 = float(quality.get("f0_hz", 132.0))
    rate = float(quality.get("rate", 1.0))
    style = quality.get("style", "narration") or "narration"
    if style not in ("narration", "calm", "bright"):
        style = "narration"  # express-as 风格名在本地合成器里不存在

    cands = []
    for s in segs:
        text = str(s.get("text", "")).strip()
        if not text:
            continue
        i0 = int(max(0, float(s.get("start_sec", 0))) * sr)
        i1 = int(min(float(s.get("end_sec", 0)), pcm.size / sr) * sr)
        if i1 - i0 < sr // 3:
            continue
        cands.append((s, text, pcm[i0:i1]))
    step = max(1, len(cands) // max_segments)
    picked = cands[::step][:max_segments]
    envs = []
    for _, text, _ in picked:
        try:
            envs.append(rebuild_formant(text, f0, rate, style)[1])
        except Exception:  # noqa: BLE001
            envs.append(None)

    scores = []
    for i, (s, text, clip) in enumerate(picked):
        try:
            ec = spectral_envelope(clip, sr)
            own = _env_similarity(_resample_env(envs[i], min(envs[i].shape[0], ec.shape[0], 600)),
                                  _resample_env(ec, min(envs[i].shape[0], ec.shape[0], 600))) \
                if envs[i] is not None else 0.0
            cross = []
            for j, e in enumerate(envs):
                if j == i or e is None:
                    continue
                n = min(e.shape[0], ec.shape[0], 600)
                cross.append(_env_similarity(_resample_env(e, n), _resample_env(ec, n)))
            cb = float(np.mean(cross)) if cross else 0.0
            scores.append({"scene_id": s.get("scene_id", ""), "text": text[:40],
                           "own_match": round(own, 4), "cross_match": round(cb, 4),
                           "gain": round(own - cb, 4)})
        except Exception:  # noqa: BLE001 - 单段失败不影响整体诊断
            continue

    gains = [x["gain"] for x in scores]
    best = max((x["own_match"] for x in scores), default=0.0)
    mean_gain = float(np.mean(gains)) if gains else 0.0
    verdict = ("formant-like" if scores and mean_gain >= FORMANT_GAIN_THRESHOLD
               and best >= FORMANT_MATCH_MIN
               else "non-formant" if scores else "insufficient-data")
    return {
        "method": "content-specific-log-band-envelope-gain-vs-local-formant-resynthesis",
        "gain_threshold": FORMANT_GAIN_THRESHOLD,
        "match_min": FORMANT_MATCH_MIN,
        "segments_checked": len(scores),
        "mean_gain": round(mean_gain, 4),
        "best_own_match": round(best, 4),
        "verdict": verdict,
        "scores": scores,
        "note": "verdict=non-formant 表示未检出本地共振峰合成痕迹，不等同于确认真人录音",
    }


def speaker_timbre(pcm: np.ndarray, segs: list[dict], *, sr: int = SR) -> dict:
    """按 speaker 统计语音段的谱形心，用于客观核对多角色音色确实不同。"""
    centers = np.sqrt(np.geomspace(_F_LO, _F_HI, _BANDS + 1)[:-1]
                      * np.geomspace(_F_LO, _F_HI, _BANDS + 1)[1:])
    by: dict[str, list[float]] = {}
    for s in segs:
        who = str(s.get("speaker", "") or "")
        if not who:
            continue
        i0 = int(max(0, float(s.get("start_sec", 0))) * sr)
        i1 = int(min(float(s.get("end_sec", 0)), pcm.size / sr) * sr)
        clip = pcm[i0:i1]
        if clip.size < sr // 3 or np.sqrt(np.mean(clip ** 2)) < 0.005:
            continue
        shape = np.maximum(np.exp(spectral_envelope(clip, sr)) - 1.0, 0).mean(axis=0)
        if shape.sum() < 1e-8:
            continue
        by.setdefault(who, []).append(float(np.dot(shape, centers) / shape.sum()))
    out = {k: {"segments": len(v), "band_centroid_hz": round(float(np.mean(v)), 1)}
           for k, v in by.items()}
    vals = [x["band_centroid_hz"] for x in out.values() if x["segments"]]
    gap = max(vals) - min(vals) if len(vals) > 1 else 0.0
    return {"speakers": out, "max_gap_hz": round(gap, 1),
            "distinct": len(vals) > 1 and gap >= 60.0,
            "gap_threshold_hz": 60.0}


def preview_text(text: str) -> str:
    """试听用短句：优先取传入文本，过长裁到首个句读。"""
    t = str(text or "").strip() or "人工智能技术趋势，重心正在变化。"
    for p in "。！？，；":
        if p in t and len(t) > 12:
            t = t[: t.index(p) + 1]
            break
    return t[:40]
