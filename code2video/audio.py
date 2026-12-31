from __future__ import annotations

import math
import os
import wave

import numpy as np

SR = 44100
CHORDS = [
    (220.00, 261.63, 329.63),  # Am
    (174.61, 220.00, 261.63),  # F
    (196.00, 246.94, 293.66),  # G
    (164.81, 196.00, 246.94),  # Em
]


def _adsr(tt, attack, release, length):
    return np.clip(tt / max(1e-6, attack), 0, 1) * np.clip((length - tt) / max(1e-6, release), 0, 1)


def synthesize(duration: float, bpm: float, style: str = "lofi") -> np.ndarray:
    """纯代码合成配乐：固定种子、无外部素材、与 BPM 严格对齐。"""
    n = int(duration * SR)
    t = np.arange(n, dtype=np.float64) / SR
    out = np.zeros(n, dtype=np.float64)
    beat = 60.0 / bpm
    rng = np.random.default_rng(20261224)  # 固定种子 => 确定性音频

    # --- 铺底和弦 pad：每 4 拍换一次 ---
    bars = int(math.ceil(duration / (beat * 4))) + 1
    for bar in range(bars):
        start = bar * beat * 4
        end = min(duration, start + beat * 4)
        if start >= duration:
            break
        i0, i1 = int(start * SR), int(end * SR)
        tt = t[i0:i1] - start
        chord = CHORDS[bar % len(CHORDS)]
        env = _adsr(tt, 0.25, 0.5, end - start)
        lfo = 0.82 + 0.18 * np.sin(2 * np.pi * 0.35 * tt)
        pad = np.zeros_like(tt)
        for k, f in enumerate(chord):
            pad += np.sin(2 * np.pi * f * tt + k * 0.7) / len(chord)
            pad += 0.35 * np.sin(2 * np.pi * (f * 1.004) * tt) / len(chord)
        out[i0:i1] += 0.16 * pad * env * lfo

    if style == "ambient":
        return _finalize(out, duration)

    nbeats = int(math.ceil(duration / beat))
    for b in range(nbeats):
        start = b * beat
        if start >= duration:
            break
        # --- kick ---
        i0 = int(start * SR)
        ln = min(int(0.26 * SR), n - i0)
        if ln > 0:
            tt = np.arange(ln) / SR
            freq = 78 - 42 * np.clip(tt / 0.12, 0, 1)
            kick = np.sin(2 * np.pi * freq * tt) * np.exp(-tt * 16)
            out[i0:i0 + ln] += 0.42 * kick

        # --- bass：跟随和弦根音 ---
        i0 = int(start * SR)
        ln = min(int(beat * 0.85 * SR), n - i0)
        if ln > 0:
            tt = np.arange(ln) / SR
            root = CHORDS[(b // 4) % len(CHORDS)][0] / 2
            env = _adsr(tt, 0.01, 0.12, ln / SR)
            bass = np.sin(2 * np.pi * root * tt) + 0.25 * np.sin(2 * np.pi * root * 2 * tt)
            out[i0:i0 + ln] += (0.13 if style == "lofi" else 0.18) * bass * env

        # --- hat：每半拍 ---
        for sub in (0.0, 0.5):
            hs = start + sub * beat
            hi = int(hs * SR)
            ln = min(int(0.075 * SR), n - hi)
            if ln <= 0:
                continue
            tt = np.arange(ln) / SR
            h = rng.standard_normal(ln) * np.exp(-tt * 55)
            out[hi:hi + ln] += (0.055 if style == "lofi" else 0.085) * h

        # --- pulse 专属琶音 ---
        if style == "pulse":
            for j, mult in enumerate((2, 2.5, 3, 2.5)):
                hs = start + j * beat / 4
                hi = int(hs * SR)
                ln = min(int(beat * 0.22 * SR), n - hi)
                if ln <= 0:
                    continue
                tt = np.arange(ln) / SR
                f = CHORDS[(b // 4) % len(CHORDS)][0] * mult
                env = np.exp(-tt * 14)
                out[hi:hi + ln] += 0.085 * np.sin(2 * np.pi * f * tt) * env

    return _finalize(out, duration)


def _finalize(x: np.ndarray, duration: float) -> np.ndarray:
    peak = float(np.max(np.abs(x))) or 1.0
    x = x / peak * 0.78
    fade = int(min(0.4, duration * 0.1) * SR)
    if fade > 0:
        x[:fade] *= np.linspace(0, 1, fade)
        x[-fade:] *= np.linspace(1, 0, fade)
    return np.clip(x, -1, 1)


def write_wav(path: str, duration: float, bpm: float, style: str) -> dict:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    pcm = synthesize(duration, bpm, style)
    data = (pcm * 32767).astype("<i2").tobytes()
    with wave.open(path, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(SR)
        f.writeframes(data)
    return {
        "path": os.path.abspath(path),
        "style": style,
        "bpm": bpm,
        "sample_rate": SR,
        "duration_sec": round(duration, 2),
        "bytes": len(data),
        "beat_sec": round(60 / bpm, 4),
        "beat_frames_factor": round((60 / bpm), 4),
    }
