"""对齐回读契约与音色 SSML 支持特性表。

依据 W3C SSML 1.1、Montreal Forced Aligner、词边界误差研究，以及
「SSML 支持度在神经 TTS 上参差不齐」的工程事实 [19]：
- 词级时间码必须从**已合成音频回读**，而不是信任 TTS 自带事件；
- 每个音色建立特性表，不支持的 SSML 特性显式降级（不静默）；
- 低置信词退化为整句高亮，而不是错位高亮。

**如实说明**：本模块不内置 MFA/Kaldi 权重。它定义对齐结果的数据结构、
置信度评估、降级策略与 Edge WordBoundary 口径的接入点；外部对齐器通过
`from_external()` 注入。引擎现有的 `edge-word-boundary` 与
`waveform-aligned` 两种口径都纳入同一契约。
"""

from __future__ import annotations

import hashlib
import json
import os

FORMAT = "code2video.alignment/1"

# W3C SSML 1.1 特性；各音色的支持度（依据 [19] 与 Edge 已知限制）
SSML_FEATURES = ("break", "prosody", "emphasis", "say-as", "phoneme", "mark",
                 "contour", "range", "duration", "volume", "express-as")

VOICE_PROFILES = {
    "zh-CN-XiaoxiaoNeural": {"ssml": ["break", "prosody", "emphasis", "say-as",
                                       "mark", "express-as"], "styles": [
        "narration-relaxed", "newscast", "documentary", "calm"],
        "word_boundary": True, "lang": "zh-CN"},
    "zh-CN-YunxiNeural": {"ssml": ["break", "prosody", "emphasis", "say-as",
                                    "mark", "express-as"], "styles": [
        "narration-relaxed", "newscast", "documentary", "calm"],
        "word_boundary": True, "lang": "zh-CN"},
    "zh-CN-YunjianNeural": {"ssml": ["break", "prosody", "emphasis", "say-as",
                                      "mark", "express-as"], "styles": [
        "narration-relaxed", "newscast", "documentary"],
        "word_boundary": True, "lang": "zh-CN"},
    "zh-CN-XiaoyiNeural": {"ssml": ["break", "prosody", "emphasis", "say-as",
                                     "mark", "express-as"], "styles": [
        "narration-relaxed", "calm"], "word_boundary": True, "lang": "zh-CN"},
    "local-prosody": {"ssml": ["break", "prosody"], "styles": [
        "narration", "calm", "bright"], "word_boundary": False,
        "lang": "zh-CN", "note": "本地合成器，非神经 TTS"},
}


def feature_table() -> dict:
    """音色 → 支持/不支持特性，供 `--voice-list` 与 SSML Middle 降级使用。"""
    out = {}
    for voice, p in VOICE_PROFILES.items():
        ok = set(p["ssml"])
        out[voice] = {"supported": sorted(ok),
                      "unsupported": sorted(set(SSML_FEATURES) - ok),
                      "styles": p["styles"], "word_boundary": p["word_boundary"],
                      "lang": p["lang"], "note": p.get("note", "")}
    return out


def degrade_ssml(voice: str, requested: list[str], style: str = "") -> dict:
    """编译 SSML 前的特性协商：不支持的特性显式降级并给出理由。"""
    p = VOICE_PROFILES.get(voice)
    if not p:
        return {"ok": False, "voice": voice, "degraded": requested,
                "reasons": [f"未知音色 {voice}，不猜测支持度"], "style": style}
    req = list(requested or [])
    ok = [x for x in req if x in p["ssml"]]
    bad = [x for x in req if x not in p["ssml"]]
    style_ok = style in p["styles"] if style else True
    return {"ok": True, "voice": voice, "supported": ok, "degraded": bad,
            "style": style if style_ok else "", "style_degraded": bool(style and not style_ok),
            "reasons": [f"{voice} 不支持 {x}，已降级" for x in bad]
                       + ([f"风格 {style} 不被 {voice} 支持，用默认朗读"] if style and not style_ok else [])}


def alignment_result(seg_id: str, words: list[dict], *, source: str,
                     confidence: float = 1.0) -> dict:
    """规范化对齐结果：词时间窗 + 置信度 + 来源口径。"""
    ws = []
    for w in words or []:
        st, en = float(w.get("start", 0)), float(w.get("end", 0))
        ws.append({"text": str(w.get("text", "")), "start": round(st, 4),
                   "end": round(en, 4),
                   "confidence": round(float(w.get("confidence", confidence)), 3)})
    ws.sort(key=lambda x: (x["start"], x["end"]))
    return {"format": FORMAT, "scene_id": seg_id, "source": source,
            "words": ws, "confidence": round(float(confidence), 3)}


def from_external(seg_id: str, payload: dict) -> dict:
    """接入外部对齐器（MFA / WhisperX 等）的输出，统一成契约结构。"""
    words = payload.get("words") or payload.get("alignments") or []
    return alignment_result(seg_id, words,
                            source=str(payload.get("source", "external-aligner")),
                            confidence=float(payload.get("confidence", 0.8)))


def from_edge_boundary(seg_id: str, events: list[dict], text: str = "") -> dict:
    """接 Edge WordBoundary 事件（服务端词边界，非识别估计）。"""
    words = [{"text": e.get("text", ""),
              "start": float(e.get("offset", 0)) / 1e7,
              "end": float(e.get("offset", 0)) / 1e7
                     + float(e.get("duration", 0)) / 1e7,
              "confidence": 0.95} for e in events or []]
    return alignment_result(seg_id, words, source="edge-word-boundary")


def evaluate(r: dict, *, min_confidence: float = 0.6,
             max_gap: float = 0.5) -> dict:
    """评估对齐质量并给出降级策略：低置信词 → 整句高亮。"""
    words = r.get("words") or []
    issues = []
    prev = 0.0
    for i, w in enumerate(words):
        if w["end"] < w["start"]:
            issues.append(f"word{i} 时间窗倒置")
        if w["start"] + 1e-6 < prev:
            issues.append(f"word{i} 非单调")
        if w["confidence"] < min_confidence:
            issues.append(f"word{i} 低置信 {w['confidence']}")
        if prev and w["start"] - prev > max_gap:
            issues.append(f"word{i} 前存在 {w['start']-prev:.2f}s 空隙")
        prev = max(prev, w["end"])
    low = [w["text"] for w in words if w["confidence"] < min_confidence]
    degraded = bool(issues)
    covered = sum(max(0.0, w["end"] - w["start"]) for w in words)
    return {"format": FORMAT, "scene_id": r.get("scene_id"),
            "source": r.get("source"), "ok": not degraded,
            "words": len(words), "covered_sec": round(covered, 3),
            "mean_confidence": round(sum(w["confidence"] for w in words)
                                     / max(1, len(words)), 3),
            "issues": issues, "degrade_to_sentence": degraded,
            "degraded_words": low,
            "policy": "低置信/错位 → 该镜头退化为整句高亮，禁止错位逐词高亮"}


def verify_contract() -> tuple[bool, str]:
    """契约自检：单调、置信度、降级路径可用。"""
    good = from_edge_boundary("s1", [
        {"text": "命中率", "offset": 0, "duration": 5_000_000},
        {"text": "百分之九十", "offset": 5_000_000, "duration": 8_000_000}])
    e1 = evaluate(good)
    bad = alignment_result("s2", [
        {"text": "错", "start": 1.0, "end": 0.5, "confidence": 0.3},
        {"text": "位", "start": 0.4, "end": 0.6, "confidence": 0.9}],
        source="synthetic-fault", confidence=0.3)
    e2 = evaluate(bad)
    ok = (e1["ok"] and not e1["degrade_to_sentence"] and e1["words"] == 2
          and e2["degrade_to_sentence"] and e2["issues"]
          and degrade_ssml("local-prosody", ["contour", "break"])["degraded"]
          == ["contour"])
    return ok, f"正常对齐 {e1['words']} 词 / 异常降级 {len(e2['issues'])} 项 / 音色特性表 {len(feature_table())} 条"
