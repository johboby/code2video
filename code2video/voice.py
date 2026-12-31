"""语音子系统：可插拔 TTS 后端 + 本地韵律共振峰合成器。

自然度的关键不是"把字念出来"，而是韵律：
声调曲线、语句 declination、焦点重音、边界调、分级停顿、
协同发音（共振峰轨迹平滑过渡）、jitter/shimmer 微扰与气声。
"""

from __future__ import annotations

import hashlib
import math
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass, field

import numpy as np
from scipy.signal import lfilter

from .audio import SR

# ---------------------------------------------------------------- 拼音前端

INITIALS = (
    "zh", "ch", "sh", "b", "p", "m", "f", "d", "t", "n", "l",
    "g", "k", "h", "j", "q", "x", "r", "z", "c", "s", "y", "w",
)

# 韵母 -> (F1, F2, F3) 大致共振峰目标（Hz），覆盖普通话常用韵母
FINALS = {
    "a": (800, 1250, 2800), "o": (500, 900, 2600), "e": (530, 1200, 2600),
    "i": (300, 2300, 3000), "u": (330, 700, 2600), "v": (300, 2100, 2900),
    "ai": (700, 1600, 2800), "ei": (480, 1900, 2700), "ui": (380, 1700, 2700),
    "ao": (650, 1050, 2700), "ou": (500, 900, 2600), "iu": (350, 2000, 2800),
    "ie": (400, 2100, 3000), "ue": (380, 1900, 2900), "er": (500, 1500, 2700),
    "an": (700, 1400, 2700), "en": (550, 1600, 2700), "in": (320, 2100, 3000),
    "un": (380, 1300, 2600), "vn": (320, 2000, 2900),
    "ang": (750, 1150, 2600), "eng": (550, 1400, 2600), "ing": (330, 2100, 2900),
    "ong": (400, 850, 2500), "ia": (700, 1900, 2900), "iao": (600, 1800, 2800),
    "ian": (500, 2000, 2900), "iang": (650, 1750, 2800), "iong": (350, 1900, 2800),
    "ua": (700, 1150, 2700), "uo": (480, 900, 2600), "uai": (650, 1400, 2700),
    "uan": (600, 1200, 2600), "uang": (650, 1100, 2600), "ueng": (500, 1100, 2600),
    "ian": (500, 2000, 2900), "uang": (650, 1100, 2600),
}

# 声母 -> (噪声能量, 爆破/摩擦时长 ms, 是否浊音)
INITIAL_SHAPE = {
    "": (0.0, 0, True), "b": (0.02, 12, False), "p": (0.10, 22, False),
    "m": (0.0, 28, True), "f": (0.16, 55, False), "d": (0.02, 12, False),
    "t": (0.11, 24, False), "n": (0.0, 30, True), "l": (0.0, 28, True),
    "g": (0.02, 14, False), "k": (0.11, 26, False), "h": (0.15, 55, False),
    "j": (0.09, 40, False), "q": (0.16, 55, False), "x": (0.19, 65, False),
    "zh": (0.10, 45, False), "ch": (0.16, 60, False), "sh": (0.18, 70, False),
    "r": (0.05, 40, True), "z": (0.10, 42, False), "c": (0.16, 55, False),
    "s": (0.20, 70, False), "y": (0.0, 14, True), "w": (0.0, 16, True),
}

TONE_CURVE = {
    1: (1.12, 1.12),          # 阴平：高平
    2: (0.88, 1.12),          # 阳平：中升
    3: (0.86, 0.70, 0.96),    # 上声：降升
    4: (1.20, 0.76),          # 去声：高降
    5: (0.86, 0.78),          # 轻声：短弱
}

PUNCT_PAUSE = {"，": 0.22, ",": 0.22, "、": 0.15, "；": 0.30, ";": 0.30,
               "：": 0.22, ":": 0.18, "。": 0.42, ".": 0.36, "！": 0.42,
               "!": 0.42, "？": 0.45, "?": 0.45, "—": 0.18, "…": 0.35}

_BW = (70, 100, 150)

# 离线单字拼音表（CJK 基本区，随工程分发，无需安装 pypinyin）
_OFFLINE_DICT: dict | None = None
# 多音字词组修正：降级路径下按最长匹配替换
PHRASE_FIX = {
    "重点": "zhong4 dian3", "转场": "zhuan3 chang3", "场景": "chang3 jing3",
    "并行": "bing4 xing2", "进程": "jin4 cheng2", "重构": "chong2 gou4",
    "前后": "qian2 hou4", "输出": "shu1 chu1", "真实": "zhen1 shi2",
    "代码": "dai4 ma3", "视频": "shi4 pin2", "函数": "han2 shu4",
    "时间": "shi2 jian1", "确定": "que4 ding4", "分镜": "fen1 jing4",
    "一帧": "yi1 zhen1", "六个": "liu4 ge4", "一共": "yi1 gong4",
    "可复现": "ke3 fu4 xian4", "批量": "pi1 liang4", "阶段": "jie1 duan4",
    "素材": "su4 cai2", "动起来": "dong4 qi3 lai2", "版本": "ban3 ben3",
    "控制": "kong4 zhi4", "跑过": "pao3 guo4", "看清": "kan4 qing1",
    "更快": "geng4 kuai4", "成片": "cheng2 pian4", "高亮": "gao1 liang4",
    "念出来": "nian4 chu1 lai2", "地方": "di4 fang1", "这段": "zhe4 duan4",
}


def _offline_pinyin() -> dict:
    global _OFFLINE_DICT
    if _OFFLINE_DICT is None:
        import json
        path = os.path.join(os.path.dirname(os.path.dirname(__file__)),
                            "assets", "pinyin_tone3.json")
        try:
            with open(path, encoding="utf-8") as f:
                _OFFLINE_DICT = json.load(f)
        except Exception:  # noqa: BLE001
            _OFFLINE_DICT = {}
    return _OFFLINE_DICT


def _syllable_items(text: str) -> list[tuple[str, str]]:
    """中文 -> [(带调拼音或标点, 对应的朗读文本字符)]。

    词级时间码要把音节映射回文字，因此不能只返回拼音串：必须保留
    「这个音节属于哪个字」的对应关系。两条前端（pypinyin / 离线词典）
    共用同一套展开规则，保证规划与对外时间码口径一致。
    """
    try:
        from pypinyin import pinyin, Style
        py = [x[0] for x in pinyin(text, style=Style.TONE3, heteronym=False)]
        if len(py) == len(text):
            return list(zip(py, text))
        return [(p, text[min(i, len(text) - 1)]) for i, p in enumerate(py)]
    except ImportError:
        pass
    d = _offline_pinyin()
    marked: list[str | None] = [None] * len(text)
    phrase_at: dict[int, str] = {}
    for phrase, syl in sorted(PHRASE_FIX.items(), key=lambda kv: -len(kv[0])):
        start = 0
        while True:
            i = text.find(phrase, start)
            if i < 0:
                break
            if all(marked[j] is None for j in range(i, i + len(phrase))):
                marked[i] = syl
                phrase_at[i] = phrase
                for j in range(i + 1, i + len(phrase)):
                    marked[j] = ""
            start = i + 1
    out: list[tuple[str, str]] = []
    for idx, (ch, mk) in enumerate(zip(text, marked)):
        if mk == "":
            continue
        if mk:
            phrase = phrase_at.get(idx, ch)
            parts = mk.split()
            for k, p in enumerate(parts):
                out.append((p, phrase[min(k, len(phrase) - 1)]))
        elif ch in d:
            out.append((d[ch], ch))
        else:
            out.append((ch, ch))
    return out


def _to_syllable_strings(text: str) -> list[str]:
    """中文 -> 带调拼音串列表；优先完整前端，缺依赖时用随工程分发的离线词典。"""
    return [p for p, _ in _syllable_items(text)]


def _split_pinyin(syl: str):
    m = re.match(r"^([a-z]*?)([0-5]?)$", syl)
    if not m:
        return "", "a", 5
    body, tone = m.group(1), int(m.group(2) or 5)
    for ini in INITIALS:
        if body.startswith(ini):
            fin = body[len(ini):]
            if fin in FINALS:
                return ini, fin, tone
            # 介音补全
            if fin and fin[0] in "iu" and fin in ("i", "u", "v"):
                return ini, fin, tone
    if body in FINALS:
        return "", body, tone
    # 容错：取最长可匹配韵母
    for k in sorted(FINALS, key=len, reverse=True):
        if body.endswith(k):
            return body[: -len(k)], k, tone
    return "", "a", tone


@dataclass
class Syllable:
    text: str
    initial: str
    final: str
    tone: int
    dur: float = 0.22
    f0_scale: float = 1.0
    stress: float = 1.0
    pause_after: float = 0.0
    boundary: str = ""
    char: str = ""            # 对应的朗读文本字符，用于词级时间码


class NeuralVoiceUnavailable(RuntimeError):
    """要求真人级语音，但环境里没有任何神经 TTS 后端可用。"""


# 真人级（神经声码器或真人录音）后端；local-prosody 是共振峰合成，不算
NEURAL_BACKENDS = frozenset({"edge-tts", "piper-onnx", "sherpa-onnx",
                             "external-track", "segments-dir"})


@dataclass
class VoiceConfig:
    backend: str = "auto"          # auto | local | edge | piper | sherpa | neural | external | segments | none
    voice: str = "zh-CN-YunxiNeural"
    f0: float = 132.0              # 基频（Hz），男声 ~125，女声 ~210
    rate: float = 1.0              # 语速倍率
    pitch: float = 0.0             # 半音偏移
    style: str = "narration"       # narration | calm | bright | Edge express-as 风格名
    voice_role: str = ""           # Edge express-as role（可选，如 YoungAdultFemale）
    auto_voice_roles: bool = True  # 神经后端下自动给多说话人分配不同音色
    volume: float = 1.0
    external_track: str | None = None
    segments_dir: str | None = None
    require_neural: bool = False   # True 时绝不静默降级到共振峰合成
    scene_id: str = ""             # 逐句后端用来定位该镜头的音频
    seed: int = 20261225


def _text_to_syllables_from_items(items: list[tuple[str, str]]) -> list[Syllable]:
    out: list[Syllable] = []
    for raw, ch in items:
        if raw in PUNCT_PAUSE or (raw and not re.match(r"[a-z0-9]", raw)):
            if out:
                out[-1].pause_after += PUNCT_PAUSE.get(raw, 0.10)
                out[-1].boundary = raw
            continue
        if re.match(r"^[a-z]+[0-5]?$", raw):
            ini, fin, tone = _split_pinyin(raw)
            out.append(Syllable(raw, ini, fin, tone, char=ch))
        elif re.match(r"^[A-Za-z]+$", raw):
            # 英文词：按字母粗略切成音节，避免整段跳过
            for c in raw.lower()[:8]:
                ini, fin, tone = _split_pinyin(c if c in FINALS else "a")
                out.append(Syllable(c, ini, fin, tone, char=c))
    return out


def _text_to_syllables(text: str) -> list[Syllable]:
    return _text_to_syllables_from_items(_syllable_items(text))


def plan_prosody(text: str, cfg: VoiceConfig) -> list[Syllable]:
    """语句级韵律规划：文本正规化、declination、焦点、边界调、分级停顿、时长模型。"""
    from .textnorm import normalize_for_speech
    items = _syllable_items(normalize_for_speech(text))
    syls = _text_to_syllables_from_items(items)
    if not syls:
        return syls
    n = len(syls)
    # 风格系数：(基频增益, 时长增益, 下倾幅度, 停顿增益)
    # narration 全为 1.0，保证默认行为逐样本不变
    st = {
        "narration": (1.0, 1.0, 1.0, 1.0),
        "calm": (0.94, 1.10, 0.72, 1.25),
        "bright": (1.12, 0.92, 1.38, 0.85),
    }.get(cfg.style, (1.0, 1.0, 1.0, 1.0))
    f0_gain, dur_gain, decl_gain, pause_gain = st
    base = 0.195 / max(0.6, cfg.rate) * dur_gain
    for s in syls:
        if s.pause_after > 0:
            s.pause_after *= pause_gain
    # 按较长停顿切短语；每个短语起点做 F0 重置，避免长句一路降到底
    phrase_start, phrase_len, phrase_pos = [], [], []
    start = 0
    for i, s in enumerate(syls):
        if s.pause_after >= 0.15 or i == n - 1:
            L = i - start + 1
            for j in range(start, i + 1):
                phrase_start.append(start)
                phrase_len.append(L)
            start = i + 1
    for i, s in enumerate(syls):
        pos = i / max(1, n - 1)
        ppos = (i - phrase_start[i]) / max(1, phrase_len[i] - 1)
        # 固有时长：韵母、声调、声母
        fin_factor = 1.10 if s.final in ("ang", "eng", "ing", "ong", "ian", "iang", "uang") else \
                     0.86 if s.final in ("i", "u", "v", "e", "o") else 1.0
        tone_factor = {1: 1.04, 2: 1.06, 3: 1.10, 4: 0.92, 5: 0.62}[s.tone]
        ini, shape = s.initial, INITIAL_SHAPE.get(s.initial, (0, 0, True))
        s.dur = base * fin_factor * tone_factor * (1.0 + shape[1] / 600.0)

        # 短语内基线下降 + 全局轻微缓降 + 焦点重音 + 边界调
        decl = (1.0 - 0.11 * decl_gain * ppos) * (1.0 - 0.035 * pos)
        focus = 1.06 if (0.08 < pos < 0.34 and i % 3 == 1) else 1.0
        if s.boundary in ("？", "?"):
            decl *= 1.10
        elif s.boundary in ("。", "！", "!", ".", "…"):
            decl *= 0.90
        elif s.boundary in ("，", ",", "、", "；", ":", "："):
            decl *= 0.97
        s.f0_scale = decl * focus * f0_gain
        s.stress = focus * (0.84 if s.tone == 5 else 1.0)
        # 弧型语速：句首句尾略慢、句中略快（自然语音的典型节奏）
        arc = 1.0 + 0.10 * (abs(2 * pos - 1) - 0.35)
        s.dur *= arc
        # 短语末轻微延长（pre-boundary lengthening）
        if s.pause_after > 0:
            s.dur *= 1.0 + min(0.18, s.pause_after * 0.35)
        # 逐音节基频微扰，避免声调曲线像模板复制
        jitter = hashlib.blake2b(f"{cfg.seed}:{i}:{s.text}".encode(), digest_size=4).digest()
        s.f0_scale *= 1.0 + (int.from_bytes(jitter, "big") / 2**32 - 0.5) * 0.030
    return syls


# ---------------------------------------------------------------- 声源与共振峰

def _rng(seed: int, tag: str) -> np.random.Generator:
    h = hashlib.blake2b(f"{seed}:{tag}".encode(), digest_size=8).digest()
    return np.random.default_rng(int.from_bytes(h, "big"))


def _resonator(x: np.ndarray, f: float, bw: float, sr: int = SR) -> np.ndarray:
    """二阶共振峰谐振器；幅度归一，避免级联/叠加时音色被整体压暗。"""
    r = math.exp(-math.pi * bw / sr)
    theta = 2 * math.pi * f / sr
    b = [1 - r, 0, -(1 - r) * r]
    a = [1, -2 * r * math.cos(theta), r * r]
    y = lfilter(b, a, x)
    return y / (1e-6 + np.max(np.abs(y)) + 1e-9) * (np.max(np.abs(x)) + 1e-9) * 0.9 + y * 0.1


def _glottal(n: int, f0_track: np.ndarray, rng: np.random.Generator,
             breath: float = 0.12) -> np.ndarray:
    """声门流导数脉冲串：带确定性 jitter / shimmer / 气声，避免蜂鸣感。"""
    out = np.zeros(n)
    i = 0
    k = 0
    while i < n - 4:
        f0 = f0_track[min(i, len(f0_track) - 1)]
        period = SR / max(60.0, f0)
        # jitter：周期长度确定性微扰（±0.6%）
        period *= 1.0 + (rng.random() - 0.5) * 0.012
        L = max(8, int(period))
        if i + L + 4 > n:
            L = n - i - 4
        if L < 8:
            break
        tt = np.arange(L, dtype=np.float64) / L
        # Rosenberg 型声门脉冲导数（上升缓、关闭陡）
        pulse = np.where(tt < 0.62,
                         3 * (tt / 0.62) ** 2 - 2 * (tt / 0.62) ** 3,
                         -np.cos(np.pi * (tt - 0.62) / 0.38))
        shimmer = 1.0 + (rng.random() - 0.5) * 0.055
        out[i:i + L] += pulse * shimmer
        i += L
        k += 1
    # 气声：随脉冲幅度调制的低幅噪声
    noise = rng.standard_normal(n)
    env = np.abs(out)
    if env.max() > 0:
        env = env / env.max()
    out += breath * noise * (0.25 + 0.75 * env) * 0.10
    return out


def _formant_track(final: str, nxt: str | None, n: int) -> tuple:
    """协同发音：韵母目标 -> 下一韵母目标，在后 35% 平滑过渡。"""
    f = np.array(FINALS.get(final, FINALS["a"]), dtype=np.float64)
    g = np.array(FINALS.get(nxt, f), dtype=np.float64) if nxt else f.copy()
    t = np.linspace(0, 1, max(2, n))
    blend = np.clip((t - 0.65) / 0.35, 0, 1) ** 1.5
    blend = blend[:, None]
    return f * (1 - blend) + g * blend


def _synth_syllable(s: Syllable, cfg: VoiceConfig, next_final: str | None,
                    f0_base: float, rng: np.random.Generator) -> np.ndarray:
    n = max(64, int(s.dur * SR))
    ini_shape = INITIAL_SHAPE.get(s.initial, (0.0, 0, True))
    ini_n = min(int(ini_shape[1] / 1000 * SR), n // 3)

    # --- F0 轨迹：声调曲线 × 语句韵律 ---
    curve = np.array(TONE_CURVE[s.tone], dtype=np.float64)
    t = np.linspace(0, 1, n)
    knots = np.linspace(0, 1, len(curve))
    rel = np.interp(t, knots, curve)
    f0 = f0_base * s.f0_scale * rel * (2 ** (cfg.pitch / 12))
    # 轻微 vibrato（~5Hz，深度 1.2%），长音节才有，避免颤音过度
    if s.dur > 0.19:
        phase = int.from_bytes(hashlib.blake2b(s.text.encode(), digest_size=4).digest(), "big") % 7
        f0 *= 1 + 0.012 * np.sin(2 * np.pi * 5.2 * t + phase)

    src = _glottal(n, f0, rng, breath=0.10 if ini_shape[0] else 0.06)

    # --- 声母：爆破/摩擦噪声 ---
    if ini_n > 0:
        if ini_shape[0] > 0:
            noise = rng.standard_normal(ini_n)
            # 摩擦噪声做高频加权，听感更接近 s/sh/x/f
            noise = np.diff(np.concatenate([[0], noise]))
            env = np.sin(np.pi * np.linspace(0, 1, ini_n)) ** 1.4
            src[:ini_n] += ini_shape[0] * noise * env / (np.abs(noise).max() + 1e-9)
        elif not ini_shape[2]:
            src[:ini_n] *= np.linspace(0.05, 1.0, ini_n)

    # --- 并联共振峰：各共振峰独立成形再加权叠加，保留辅音高频清晰度 ---
    track = _formant_track(s.final, next_final, n)
    blocks = 5
    out = np.zeros(n)
    for b in range(blocks):
        a, z = int(b * n / blocks), int((b + 1) * n / blocks)
        seg = src[a:z]
        if len(seg) < 8:
            continue
        f1, f2, f3 = track[min(int((a + z) / 2), n - 1)]
        y = np.zeros_like(seg)
        for freq, bw, gain in ((f1, _BW[0], 1.0), (f2, _BW[1], 0.58), (f3, _BW[2], 0.22)):
            y += gain * _resonator(seg, float(freq), bw)
        # 块间交叉淡化，消除拼接台阶
        fade = min(220, len(seg) // 3)
        w = np.ones(len(seg))
        if fade > 0:
            w[:fade] = np.linspace(0, 1, fade)
            w[-fade:] = np.linspace(1, 0, fade)
        out[a:z] += y * w
    # 补偿交叉淡化造成的能量凹陷
    out *= 1.12

    # --- 音节幅度包络（避免硬起硬收） ---
    atk = int(0.018 * SR)
    rel_n = int(0.045 * SR)
    env = np.ones(n)
    if atk: env[:atk] = np.linspace(0, 1, atk) ** 1.2
    if rel_n: env[-rel_n:] = np.linspace(1, 0, rel_n) ** 1.6
    out *= env * s.stress * cfg.volume

    peak = np.max(np.abs(out))
    if peak > 0:
        out = out / peak * 0.72
    return out.astype(np.float64)


def local_synth(text: str, cfg: VoiceConfig) -> np.ndarray:
    """文本 -> 波形（float64, [-1,1]，采样率 SR）。无网络、无模型、确定性。"""
    syls = plan_prosody(text, cfg)
    if not syls:
        return np.zeros(int(0.15 * SR))
    rng = _rng(cfg.seed, text)
    chunks: list[np.ndarray] = []
    for i, s in enumerate(syls):
        nxt = syls[i + 1].final if i + 1 < len(syls) else None
        chunks.append(_synth_syllable(s, cfg, nxt, cfg.f0, rng))
        if s.pause_after > 0:
            chunks.append(np.zeros(int(s.pause_after * SR / max(0.7, cfg.rate))))
    # 句首/句尾轻留白
    chunks.insert(0, np.zeros(int(0.06 * SR)))
    chunks.append(np.zeros(int(0.12 * SR)))
    return np.concatenate(chunks)


# ---------------------------------------------------------------- 可插拔后端

class VoiceBackend:
    name = "base"

    def available(self) -> bool:
        return False

    def synth(self, text: str, cfg: VoiceConfig) -> np.ndarray:
        raise NotImplementedError

    def synth_with_meta(self, text: str, cfg: VoiceConfig) -> tuple:
        """默认无额外元信息；支持词边界的后端覆盖此方法。"""
        return self.synth(text, cfg), {}


class LocalProsodyBackend(VoiceBackend):
    name = "local-prosody"

    def available(self): return True

    def synth(self, text, cfg): return local_synth(text, cfg)


def _decode(path: str) -> np.ndarray:
    """用 FFmpeg 解码任意音频为 SR 单声道 float。"""
    proc = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", path, "-f", "f32le",
         "-acodec", "pcm_f32le", "-ac", "1", "-ar", str(SR), "-"],
        capture_output=True, check=True,
    )
    return np.frombuffer(proc.stdout, dtype="<f4").astype(np.float64).copy()


# Edge 神经音色支持的表达风格（mstts:express-as）。narration = 不注入，保持默认朗读。
EDGE_STYLE_MAP = {
    "narration": None,
    "calm": "calm",
    "bright": "cheerful",
    "narration-relaxed": "narration-relaxed",
    "newscast": "newscast",
    "newscast-casual": "newscast-casual",
    "documentary": "documentary-narration",
    "gentle": "gentle",
    "serious": "serious",
    "sad": "sad",
    "angry": "angry",
    "cheerful": "cheerful",
    "affectionate": "affectionate",
}


# 常用中文 Edge 神经音色（离线内置清单；服务可达时可用 --voice-list 在线核对）
# 顺序即「多角色自动分配」的优先级：先默认音色，再按性别/风格错开。
EDGE_ZH_VOICES = {
    "zh-CN-XiaoxiaoNeural": {"gender": "女", "label": "晓晓", "styles": "最全（含 narration-relaxed / newscast / cheerful 等）"},
    "zh-CN-YunxiNeural": {"gender": "男", "label": "云希", "styles": "叙述、轻松"},
    "zh-CN-YunjianNeural": {"gender": "男", "label": "云健", "styles": "解说、激情"},
    "zh-CN-XiaoyiNeural": {"gender": "女", "label": "晓伊", "styles": "柔和"},
    "zh-CN-YunyangNeural": {"gender": "男", "label": "云扬", "styles": "新闻播报"},
    "zh-CN-YunxiaNeural": {"gender": "男", "label": "云夏", "styles": "少年感"},
    "zh-CN-liaoning-XiaobeiNeural": {"gender": "女", "label": "晓北（东北）", "styles": "方言"},
    "zh-CN-shaanxi-XiaoniNeural": {"gender": "女", "label": "晓妮（陕西）", "styles": "方言"},
}


def auto_assign_edge_voices(roles: dict, base_voice: str) -> tuple[dict, dict]:
    """神经音色下的多说话人：给未指定 voice 的角色自动分配互不相同的中文音色。

    本地共振峰合成靠 f0 区分角色，但 Edge 后端根本不读 f0——不补 voice 的话，
    「主持」和「嘉宾」会由同一个人念完。这里按角色顺序从内置清单轮转分配，
    并保留用户显式写的 voice / style / voice_role。

    返回 (补齐后的 roles, 分配说明)；分配说明写进报告供验收审计。
    """
    out = {k: dict(v) for k, v in (roles or {}).items()}
    used: list[str] = []
    # 已显式指定的先占位，自动分配不能撞车
    for r in out.values():
        if r.get("voice"):
            used.append(r["voice"])
    pool = [base_voice] + [v for v in EDGE_ZH_VOICES if v != base_voice]
    info = {}
    for name, r in out.items():
        if r.get("voice"):
            info[name] = {"voice": r["voice"], "source": "explicit"}
            continue
        pick = next((v for v in pool if v not in used), None)
        if pick is None:  # 角色比音色还多，才允许复用
            pick = pool[(len(used)) % len(pool)]
        r["voice"] = pick
        used.append(pick)
        info[name] = {"voice": pick, "source": "auto",
                      "gender": EDGE_ZH_VOICES.get(pick, {}).get("gender", "")}
    return out, info


def edge_ssml(base: str, style: str | None, role: str = "") -> tuple[str, str | None]:
    """在 edge-tts 生成的 SSML 上注入 mstts:express-as（微软神经音色的风格控制）。

    返回 (ssml, 实际生效的 style)；未指定或不支持的风格原样返回。
    """
    want = EDGE_STYLE_MAP.get(style or "narration", style or None)
    if not want:
        return base, None
    s = base.replace("xml:lang='en-US'>",
                     "xml:lang='en-US' xmlns:mstts='https://www.w3.org/2001/mstts'>", 1)
    attrs = f"style='{want}'" + (f" role='{role}'" if role else "")
    s = s.replace("<prosody", f"<mstts:express-as {attrs}><prosody", 1)
    s = s.replace("</prosody>", "</prosody></mstts:express-as>", 1)
    return s, want


class EdgeTTSBackend(VoiceBackend):
    """edge-tts 神经音色：微软 Edge 朗读同源的神经声码器，中文自然度接近真人。"""

    name = "edge-tts"

    def available(self):
        try:
            import edge_tts  # noqa: F401
            return True
        except Exception:  # noqa: BLE001
            return False

    def synth(self, text, cfg):
        return self.synth_with_meta(text, cfg)[0]

    def synth_with_meta(self, text, cfg):
        """返回 (音频, {"word_boundary": [...]}）；Edge 直接给出词级时间码。

        offset/duration 单位是 100ns，与 WhisperX 强制对齐的估计值不同，
        这是服务端合成时自己吐出的精确边界。
        """
        import asyncio
        import ssl
        import edge_tts
        import edge_tts.communicate as comm

        rate = f"{int((cfg.rate - 1) * 100):+d}%"
        pitch = f"{int(cfg.pitch):+d}Hz"
        volume = f"{int((getattr(cfg, 'volume', 1.0) - 1) * 100):+d}%"
        style = getattr(cfg, "style", "narration")
        role = getattr(cfg, "voice_role", "")
        proxy = os.environ.get("EDGE_TTS_PROXY") or None
        self.edge_style_used = None
        self.edge_style_fallback = False

        async def run(use_style: bool):
            ca = os.environ.get("SSL_CERT_FILE")
            if ca and os.path.isfile(ca):
                comm.SSL_CTX = ssl.create_default_context(cafile=ca)
            # edge-tts 的 mkssml 只支持 rate/volume/pitch；包一层注入 express-as
            orig = comm.mkssml

            def patched(tc, escaped_text):
                s, used = edge_ssml(orig(tc, escaped_text),
                                    style if use_style else "narration", role)
                if used:
                    self.edge_style_used = used
                return s

            comm.mkssml = patched
            try:
                c = edge_tts.Communicate(
                    text, cfg.voice, rate=rate, pitch=pitch, volume=volume,
                    boundary="WordBoundary",
                    proxy=proxy, connect_timeout=12, receive_timeout=90,
                    max_retries=3, retry_delay=0.8)
                buf = bytearray()
                words = []
                async for msg in c.stream():
                    if msg["type"] == "audio":
                        buf += msg["data"]
                    elif msg["type"] == "WordBoundary":
                        words.append({"text": msg.get("text", ""),
                                      "offset": msg.get("offset", 0),
                                      "duration": msg.get("duration", 0)})
                return bytes(buf), words
            finally:
                comm.mkssml = orig

        data, words = asyncio.run(run(True))
        if not data and style != "narration":
            # 该音色不接受此 express-as 风格：退回默认神经朗读，绝不换机械音。
            # 记进元信息与报告，让「风格没生效」可见而不是静默吞掉。
            self.edge_style_used = None
            self.edge_style_fallback = True
            data, words = asyncio.run(run(False))
        if not data:
            raise RuntimeError("edge-tts 返回空音频（服务不可达或音色/风格不被接受）")
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as f:
            f.write(data)
            tmp = f.name
        try:
            return _decode(tmp), {"word_boundary": words,
                                  "edge_style": self.edge_style_used,
                                  "edge_style_fallback": self.edge_style_fallback,
                                  "voice": cfg.voice}
        finally:
            os.unlink(tmp)


class PiperBackend(VoiceBackend):
    name = "piper-onnx"

    def __init__(self):
        self.model = os.environ.get("PIPER_MODEL", "")
        self.config = self.model + ".json" if self.model else ""

    def available(self):
        return bool(self.model and os.path.isfile(self.model) and os.path.isfile(self.config))

    def synth(self, text, cfg):
        from piper import PiperVoice
        v = PiperVoice.load(self.model, config_path=self.config)
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
            tmp = f.name
        try:
            v.synthesize(text, tmp, length_scale=1.0 / max(0.5, cfg.rate))
            return _decode(tmp)
        finally:
            os.unlink(tmp)


class ExternalTrackBackend(VoiceBackend):
    """把用户已用 CosyVoice/ChatTTS 等生成的整条旁白音轨作为语音输入。"""

    name = "external-track"

    def __init__(self, path: str | None):
        self.path = path

    def available(self):
        return bool(self.path and os.path.isfile(self.path))

    def synth(self, text, cfg):
        return _decode(self.path)


class SegmentsDirBackend(VoiceBackend):
    """每个镜头一段真实音频（神经 TTS 或真人录音），按 scene_id 取文件。

    目录结构：`<dir>/<scene_id>.wav`（或 .mp3/.flac 等 FFmpeg 能解码的格式），
    外加可选 `manifest.json` 记录文本与后端信息。这是接入真人朗读最直接的方式：
    用户用任何工具逐句生成音频，引擎负责铺轨、混音、字幕与验收。
    """

    name = "segments-dir"

    def __init__(self, path: str | None):
        self.path = path

    def available(self):
        return bool(self.path and os.path.isdir(self.path))

    def synth(self, text, cfg):
        return self.synth_with_meta(text, cfg)[0]

    def synth_with_meta(self, text, cfg):
        import json as _json
        if not self.path or not cfg.scene_id:
            raise RuntimeError("segments-dir 后端需要目录与 scene_id")
        for ext in (".wav", ".mp3", ".flac", ".m4a", ".ogg"):
            p = os.path.join(self.path, cfg.scene_id + ext)
            if os.path.isfile(p):
                meta = {}
                wp = os.path.join(self.path, cfg.scene_id + ".words.json")
                if os.path.isfile(wp):
                    with open(wp, encoding="utf-8") as f:
                        meta = _json.load(f)
                elif os.path.isfile(os.path.join(self.path, "manifest.json")):
                    with open(os.path.join(self.path, "manifest.json"),
                              encoding="utf-8") as f:
                        man = _json.load(f)
                    for seg in man.get("segments", []):
                        if seg.get("scene_id") == cfg.scene_id and seg.get("word_boundary"):
                            meta = {"word_boundary": seg["word_boundary"]}
                            break
                return _decode(p), meta
        raise FileNotFoundError(f"找不到镜头 {cfg.scene_id} 的音频文件于 {self.path}")


class SherpaOnnxBackend(VoiceBackend):
    """sherpa-onnx 离线神经 TTS（VITS / Matcha），CPU 可跑，音质接近真人。"""

    name = "sherpa-onnx"

    def __init__(self, model_dir: str | None = None):
        self.model_dir = model_dir or os.environ.get("SHERPA_TTS_MODEL_DIR", "")

    def available(self):
        try:
            import sherpa_onnx  # noqa: F401
        except Exception:  # noqa: BLE001
            return False
        return bool(self.model_dir and os.path.isfile(
            os.path.join(self.model_dir, "model.onnx")))

    def synth(self, text, cfg):
        import sherpa_onnx
        d = self.model_dir
        kw = dict(vits_model=os.path.join(d, "model.onnx"),
                  tokens=os.path.join(d, "tokens.txt"),
                  lexicon=os.path.join(d, "lexicon.txt"))
        fsts = [os.path.join(d, f) for f in ("date.fst", "number.fst", "phone.fst")
                if os.path.isfile(os.path.join(d, f))]
        if fsts:
            kw["tts_rule_fsts"] = ",".join(fsts)
        tts = sherpa_onnx.OfflineTts(**kw)
        audio = tts.generate(text, sid=0, speed=float(cfg.rate))
        x = np.asarray(audio.samples, dtype=np.float64)
        if audio.sample_rate != SR:
            from scipy.signal import resample_poly
            from math import gcd
            g = gcd(int(audio.sample_rate), SR)
            x = resample_poly(x, SR // g, int(audio.sample_rate) // g)
        return x


_EDGE_RUNTIME_OK: bool | None = None
BACKEND_NOTE: str = ""


def _edge_runtime_ok(cfg: VoiceConfig) -> bool:
    """包存在不等于服务可达：用极短文本做一次真实合成探测。"""
    global _EDGE_RUNTIME_OK, BACKEND_NOTE
    if _EDGE_RUNTIME_OK is None:
        try:
            # 探测只验证连通性，不带 express-as 风格，避免风格不被接受时误判「服务不可达」
            probe_cfg = VoiceConfig(**{**cfg.__dict__, "style": "narration",
                                       "voice_role": "", "rate": 1.0})
            EdgeTTSBackend().synth("测试。", probe_cfg)
            _EDGE_RUNTIME_OK = True
            BACKEND_NOTE = "edge-tts 神经音色可用"
        except Exception as exc:  # noqa: BLE001
            _EDGE_RUNTIME_OK = False
            BACKEND_NOTE = f"edge-tts 服务不可达（{type(exc).__name__}），已回退本地韵律合成"
    return _EDGE_RUNTIME_OK


def select_backend(cfg: VoiceConfig):
    global BACKEND_NOTE
    if cfg.backend == "none":
        if cfg.require_neural:
            raise NeuralVoiceUnavailable("已要求真人级语音，但语音被显式关闭（backend=none）")
        return None
    candidates = []
    if cfg.backend == "external":
        candidates = [ExternalTrackBackend(cfg.external_track)]
    elif cfg.backend == "segments":
        candidates = [SegmentsDirBackend(cfg.segments_dir)]
    elif cfg.backend == "local":
        candidates = [LocalProsodyBackend()]
    elif cfg.backend == "edge":
        candidates = [EdgeTTSBackend()] if _edge_runtime_ok(cfg) else []
    elif cfg.backend == "piper":
        candidates = [PiperBackend()]
    elif cfg.backend == "sherpa":
        candidates = [SherpaOnnxBackend()]
    elif cfg.backend == "neural":
        # 严格真人级：只接受神经声码器或真人录音，绝不退化到共振峰合成
        candidates = ([EdgeTTSBackend()] if _edge_runtime_ok(cfg) else []) + [
            SherpaOnnxBackend(), PiperBackend(),
            SegmentsDirBackend(cfg.segments_dir), ExternalTrackBackend(cfg.external_track)]
    else:  # auto：优先神经音色，服务不可达时静默回退（旧行为，由 require_neural 收紧）
        candidates = ([EdgeTTSBackend()] if _edge_runtime_ok(cfg) else []) + [
            SherpaOnnxBackend(), PiperBackend(),
            SegmentsDirBackend(cfg.segments_dir),
            ExternalTrackBackend(cfg.external_track), LocalProsodyBackend()]
    chosen = next((b for b in candidates if b.available()), None)
    if chosen is None:
        if cfg.backend != "auto":
            raise NeuralVoiceUnavailable(
                f"已显式指定语音后端 {cfg.backend}，但它当前不可用。"
                f"检查：网络/代理（edge）、模型路径（sherpa / piper）、"
                f"音轨文件或目录（external / segments）。"
                f"为避免再出现「机械音冒充真人朗读」，这里不再静默降级；"
                f"想接受自动回退请改用 --voice-backend auto。")
        chosen = LocalProsodyBackend()
    if cfg.require_neural and chosen.name not in NEURAL_BACKENDS:
        raise NeuralVoiceUnavailable(
            "要求真人级朗读，但当前环境没有可用的神经语音后端。"
            "可选：① 联网环境设 --voice-backend edge；② 设 SHERPA_TTS_MODEL_DIR 指向 "
            "sherpa-onnx 中文 VITS 模型目录并 --voice-backend sherpa；③ "
            "PIPER_MODEL 指向 .onnx 并 --voice-backend piper；④ "
            "把逐句真人/神经音频放到目录并 --voice-segments-dir DIR；⑤ "
            "--voice-track 直接给整条音轨。共振峰合成不是真人朗读，已拒绝静默降级。")
    BACKEND_NOTE = f"选用 {chosen.name}"
    return chosen


def voice_backends_ready(cfg: VoiceConfig | None = None) -> dict:
    """给编排/编程式 API 用的后端可用性摘要。"""
    return probe_backends(cfg or VoiceConfig())


def probe_backends(cfg: VoiceConfig) -> dict:
    return {
        "edge-tts": EdgeTTSBackend().available(),
        "sherpa-onnx": SherpaOnnxBackend().available(),
        "piper-onnx": PiperBackend().available(),
        "segments-dir": SegmentsDirBackend(cfg.segments_dir).available(),
        "external-track": ExternalTrackBackend(cfg.external_track).available(),
        "local-prosody": True,
        "neural_ready": any((EdgeTTSBackend().available() and _edge_runtime_ok(cfg),
                            SherpaOnnxBackend().available(), PiperBackend().available(),
                            SegmentsDirBackend(cfg.segments_dir).available(),
                            ExternalTrackBackend(cfg.external_track).available())),
    }
