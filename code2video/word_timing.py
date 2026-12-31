"""词级时间码：从韵律规划直接算出每个字/词在音轨里的精确位置。

常规做法是「语音合成完再拿 WhisperX 之类做强制对齐」，既引入模型依赖，
又只能得到估计值。这里的语音本来就是本地确定性合成的——每个音节的
样本数是我们自己规划的——所以时间码可以**反推出来**，且与波形逐样本一致，
完全离线、可复算、可验收。

产物用于：ASS 卡拉OK 字幕（\\k 标签）、词级 JSON、画面内逐词高亮。
"""

from __future__ import annotations

from .audio import SR
from .textnorm import normalize_for_speech
from .voice import plan_prosody

PUNCT = "，,。！？!?、；;：:…"


def syllable_timings(text: str, cfg, wav_len: int) -> tuple[list[dict], int]:
    """复现 local_synth 的拼接顺序，返回 [(音节时间码)] 与总样本数。"""
    syls = plan_prosody(text, cfg)
    if not syls:
        return [], int(0.15 * SR)
    cursor = int(0.06 * SR)          # 句首留白，与 local_synth 一致
    rate_div = max(0.7, cfg.rate)
    out: list[dict] = []
    for s in syls:
        n = max(64, int(s.dur * SR))
        out.append({
            "char": s.char or "", "pinyin": s.text,
            "start": cursor / SR, "end": (cursor + n) / SR,
            "boundary": s.boundary,
        })
        cursor += n
        if s.pause_after > 0:
            cursor += int(s.pause_after * SR / rate_div)
    cursor += int(0.12 * SR)         # 句尾留白
    total = cursor
    # 母带可能在句间静音处裁切过（_trim_to_sentence），超出部分不计
    limit = wav_len / SR
    return [x for x in out if x["start"] < limit], total


# 常见中文词，用于把连续音节切成可读的「朗读词」而不是机械三字一断
_LEXICON = {
    "今天", "我们", "你们", "聊聊", "缓存", "命中", "命中率", "渲染", "分镜",
    "镜头", "画面", "字幕", "语音", "旁白", "配乐", "节奏", "停顿", "声调",
    "代码", "视频", "函数", "时间", "确定", "并行", "进程", "重构", "前后",
    "输出", "真实", "批量", "素材", "版本", "控制", "看清", "更快", "成片",
    "高亮", "地方", "这段", "一帧", "一共", "可复现", "阶段", "动起来",
    "实测", "加速", "百分之", "不用", "重新", "只需", "一个", "同一",
    "输入", "逐像素", "一致", "要点", "回顾", "下一", "接下来", "先看",
    "其实", "就是", "所以", "但是", "而且", "还有", "已经", "可以", "能够",
    "支持", "自动", "本地", "离线", "工程", "复用", "验收", "质量", "报告",
}


def _cut_words(text: str) -> list[str]:
    """词典最长匹配，未命中时双字兜底；纯规则、确定性、无分词依赖。"""
    out: list[str] = []
    i = 0
    while i < len(text):
        best = ""
        for w in _LEXICON:
            if len(w) > len(best) and text.startswith(w, i):
                best = w
        if not best:
            best = text[i:i + 2]
        out.append(best)
        i += len(best)
    if len(out) >= 2 and len(out[-1]) == 1:
        tail = out.pop()       # 单字尾块并入前词，高亮不碎
        out[-1] += tail
    return out


def _group_words(syls: list[dict], limit: float) -> list[dict]:
    """按标点切短语，短语内按词典切词；词间时间码连续无空隙。"""
    phrases: list[list[dict]] = []
    cur: list[dict] = []
    for s in syls:
        cur.append(s)
        if s["boundary"] and any(c in PUNCT for c in s["boundary"]):
            phrases.append(cur)
            cur = []
    if cur:
        phrases.append(cur)

    groups: list[list[dict]] = []
    for ph in phrases:
        cuts = _cut_words("".join(x["char"] for x in ph))
        at = 0
        for c in cuts:
            groups.append(ph[at:at + len(c)])
            at += len(c)
        if at < len(ph):
            groups.append(ph[at:])
    words = []
    for i, g in enumerate(groups):
        if not g:
            continue
        start = g[0]["start"]
        end = (groups[i + 1][0]["start"] if i + 1 < len(groups) and groups[i + 1]
               else limit)
        words.append({
            "text": "".join(x["char"] for x in g),
            "start_sec": round(start, 3),
            "end_sec": round(max(start + 0.01, end), 3),
            "syl_count": len(g),
        })
    return words


def segment_timing(text: str, cfg, wav_len: int, start_sec: float,
                   scene_id: str = "", speaker: str = "") -> dict:
    """一段旁白 -> 全局时间码的词级记录。"""
    syls, total = syllable_timings(text, cfg, wav_len)
    limit = wav_len / SR
    words = _group_words(syls, limit)
    for w in words:
        w["start_sec"] = round(w["start_sec"] + start_sec, 3)
        w["end_sec"] = round(min(w["end_sec"] + start_sec, start_sec + limit), 3)
    if words:
        words[0]["start_sec"] = round(start_sec, 3)  # 句首留白也计入首词，覆盖无缺口
    return {
        "scene_id": scene_id,
        "speaker": speaker,
        "text": text,
        "spoken_text": normalize_for_speech(text),
        "start_sec": round(start_sec, 3),
        "end_sec": round(start_sec + limit, 3),
        "syllables": len(syls),
        "planned_samples": total,
        "actual_samples": wav_len,
        "words": words,
    }


def align_words_to_audio(text: str, cfg, wav, start_sec: float,
                         scene_id: str = "", speaker: str = "") -> dict:
    """神经/真人音轨专用：按真实波形的能量谷把音节时间码对齐到实际发声区间。

    `segment_timing` 依赖本地共振峰合成器的韵律规划，对外部神经 TTS 或真人
    录音完全不成立（每个音节的实际时长与计划值无关）。这里不引入识别模型，
    只用 20ms 帧能量找有声区间，再在区间内按能量谷切成与文本音节数相同的段，
    从而让词级高亮跟着真实声音走，而不是跟着假设计时表走。
    """
    import numpy as np
    planned, _ = syllable_timings(text, cfg, len(wav))
    n_syl = max(1, len(planned))
    limit = len(wav) / SR
    win = max(64, int(0.020 * SR))
    frames = len(wav) // win
    energy = np.array([float(np.mean(wav[i * win:(i + 1) * win] ** 2))
                       for i in range(frames)]) if frames else np.zeros(1)
    # 平滑，减少清辅音造成的假谷
    if len(energy) > 3:
        k = np.ones(3) / 3
        energy = np.convolve(energy, k, mode="same")
    peak = float(energy.max()) if len(energy) else 0.0
    thr = max(peak * 0.018, 1e-9)
    voiced = energy > thr
    idx = np.flatnonzero(voiced)
    if len(idx) == 0:
        v0, v1 = 0, frames
    else:
        v0, v1 = int(idx[0]), int(idx[-1]) + 1
    # 合并 <80ms 的短静音，避免把一个音节劈成两段
    gap = max(1, int(0.08 * SR / win))
    span = voiced[v0:v1].copy()
    run = 0
    for i in range(len(span)):
        if not span[i]:
            run += 1
        else:
            if run and run <= gap:
                span[i - run:i] = True
            run = 0
    voiced[v0:v1] = span

    # 在有声区间内找 n_syl-1 个能量最低的切点（带最小间距，分布尽量均匀）
    cuts = []
    if n_syl > 1 and v1 > v0:
        min_gap = max(1, (v1 - v0) // (n_syl * 2))
        e = energy[v0:v1].copy()
        # 对每个目标位置，在邻近窗口内取局部能量最低点，避免全挤在停顿处
        for j in range(1, n_syl):
            target = v0 + round((v1 - v0) * j / n_syl)
            lo, hi = max(v0, target - min_gap), min(v1 - 1, target + min_gap)
            if hi <= lo:
                continue
            c = lo + int(np.argmin(e[lo - v0:hi - v0]))
            if not cuts or c > cuts[-1] + 1:
                cuts.append(c)
    bounds = [v0] + cuts + [v1]
    # 段数不足/过多时退化为均分，保证音节数匹配
    if len(bounds) - 1 != n_syl:
        bounds = [v0 + round((v1 - v0) * i / n_syl) for i in range(n_syl + 1)]

    syls = []
    for i, p in enumerate(planned[:n_syl]):
        a, b = bounds[i] * win / SR, bounds[i + 1] * win / SR
        syls.append({"char": p["char"], "pinyin": p["pinyin"],
                     "start": a, "end": max(a + 0.01, b),
                     "boundary": p["boundary"]})
    if len(syls) < n_syl:  # 规划音节比文本短时补齐字符
        chars = [c for c in text if "\u4e00" <= c <= "\u9fff"]
        for i in range(len(syls), n_syl):
            a, b = bounds[i] * win / SR, bounds[i + 1] * win / SR
            syls.append({"char": chars[i] if i < len(chars) else "",
                         "pinyin": "", "start": a, "end": max(a + 0.01, b),
                         "boundary": ""})
    words = _group_words(syls, limit)
    for w in words:
        w["start_sec"] = round(w["start_sec"] + start_sec, 3)
        w["end_sec"] = round(min(w["end_sec"] + start_sec, start_sec + limit), 3)
    if words:
        words[0]["start_sec"] = round(start_sec, 3)
    return {
        "scene_id": scene_id, "speaker": speaker, "text": text,
        "spoken_text": normalize_for_speech(text),
        "start_sec": round(start_sec, 3),
        "end_sec": round(start_sec + limit, 3),
        "syllables": len(syls),
        "planned_samples": 0, "actual_samples": len(wav),
        "words": words,
        "aligned_by": "waveform-energy",
    }


def timing_from_edge_boundary(text: str, cfg, wav, boundary: list,
                              start_sec: float, scene_id: str = "",
                              speaker: str = "") -> dict:
    """edge-tts WordBoundary -> 全局词级时间码（服务端精确值，非估计）。

    offset/duration 单位为 100ns。相邻词以中点划界，窗口连续无缺口，
    首词从句首留白开始、末词延到音频结尾，ASS 卡拉OK 不会闪断。
    边界为空时退回波形能量对齐。
    """
    if not boundary:
        return align_words_to_audio(text, cfg, wav, start_sec, scene_id, speaker)
    limit = len(wav) / SR
    items = []
    for b in boundary:
        a = float(b.get("offset", 0)) / 1e7
        d = float(b.get("duration", 0)) / 1e7
        items.append({"text": str(b.get("text", "")), "start": a,
                      "end": max(a + 0.01, a + d)})
    items.sort(key=lambda x: x["start"])
    bounds = [0.0]
    for i in range(1, len(items)):
        mid = (items[i - 1]["end"] + items[i]["start"]) / 2
        bounds.append(max(bounds[-1] + 0.01, min(mid, limit - 0.01 * (len(items) - i))))
    bounds.append(max(bounds[-1] + 0.01, limit))
    words = []
    for i, it in enumerate(items):
        a, b = bounds[i], bounds[i + 1] if i + 1 < len(bounds) else limit
        words.append({"text": it["text"], "start_sec": round(start_sec + a, 3),
                      "end_sec": round(start_sec + max(a + 0.01, b), 3),
                      "syl_count": max(1, len(it["text"]))})
    if words:
        words[0]["start_sec"] = round(start_sec, 3)
        words[-1]["end_sec"] = round(start_sec + limit, 3)
    return {
        "scene_id": scene_id, "speaker": speaker, "text": text,
        "spoken_text": normalize_for_speech(text),
        "start_sec": round(start_sec, 3),
        "end_sec": round(start_sec + limit, 3),
        "syllables": sum(w["syl_count"] for w in words),
        "planned_samples": 0, "actual_samples": len(wav),
        "words": words,
        "aligned_by": "edge-word-boundary",
        "boundary_count": len(boundary),
        "boundary_text": "".join(it["text"] for it in items),
    }


def segment_at(timings: list[dict], sec: float) -> dict | None:
    """给定时间码返回正在朗读的段（画面内字幕切换用）。"""
    for t in timings:
        if t["start_sec"] <= sec < t["end_sec"]:
            return t
    return None


def highlight_at(timings: list[dict], sec: float) -> str:
    """给定时间码返回正在朗读的词（画面内逐词高亮用）。"""
    for t in timings:
        if sec < t["start_sec"] or sec > t["end_sec"]:
            continue
        for w in t["words"]:
            if w["start_sec"] <= sec < w["end_sec"]:
                return w["text"]
    return ""


def all_words(timings: list[dict]) -> list[dict]:
    return [w for t in timings for w in t["words"]]


def timing_stats(timings: list[dict]) -> dict:
    words = all_words(timings)
    syls = sum(t["syllables"] for t in timings)
    exact = sum(1 for t in timings if t["planned_samples"] == t["actual_samples"])
    wave = sum(1 for t in timings if t.get("aligned_by") == "waveform-energy")
    edge = sum(1 for t in timings if t.get("aligned_by") == "edge-word-boundary")
    ordered = all(words[i]["end_sec"] <= words[i + 1]["start_sec"] + 0.001
                  for i in range(len(words) - 1))
    return {
        "segments": len(timings),
        "syllables": syls,
        "words": len(words),
        "exact_sample_match": exact,
        "waveform_aligned": wave,
        "edge_boundary_aligned": edge,
        "monotonic": ordered,
        "word_sec": round(sum(w["end_sec"] - w["start_sec"] for w in words), 2),
    }
