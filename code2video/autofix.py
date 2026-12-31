"""spec 自动修复（autofix）：把预检的「可执行建议」真正执行掉。

预检已经能准确预测成片验收会失败哪几项，但用户仍要手改 spec 再赌一次渲染。
本模块把修复动作做成**确定性、可审计、幂等**的闭环：

    preflight(spec) -> 针对 error 项施加最小改动 -> 再 preflight -> 输出改动清单

原则：
- 只改 spec，不碰渲染、不调用 TTS 服务；
- 每条改动记 `scene_id / field / before / after / reason / verify_id`；
- 绝不把「声明真人级」偷偷降级为本地机械音（不静默降级是硬约束），
  服务不可达只记为 skipped 并给指引；
- 好 spec 必须是 no-op（0 改动），保证幂等。

不能修的（编码/响度/确定性/生态导出）本来就不在预检 error 集合里。
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re

from .preflight import preflight
from .textnorm import alignment_score, normalize_for_speech, speech_chars
from .voice import VoiceConfig, plan_prosody

MAX_ROUNDS = 3
_BOOKISH = ("关于", "方面", "进行了", "以及相关", "值得注意的是", "可以看出")
_SENT_END = "。！？!?"


def _est(text: str, rate: float = 1.0) -> float:
    """与 critic / brief 同口径的朗读时长估计。"""
    syls = plan_prosody(text, VoiceConfig(rate=rate))
    return sum(s.dur + s.pause_after for s in syls) + 0.18


def _oralize(caption: str) -> str:
    """书面字幕 -> 口语短旁白（与 brief.make_narration 同思路，但不加语气词）。"""
    t = str(caption or "").strip()
    for w in _BOOKISH:
        t = t.replace(w, "")
    t = re.sub(r"[（(].*?[)）]", "", t)
    t = re.sub(r"\s+", "", t)
    if not t:
        return ""
    parts = [x for x in re.split(r"[，,。；;、：:]", t) if x]
    if len(parts) > 1:
        t = parts[0] + "。" + "，".join(parts[1:])
    if not re.search(r"[。！？!?]$", t):
        t += "。"
    return t


def _clauses(text: str) -> list[str]:
    """按句读切成完整分句（保留结尾标点），不产生半截词。"""
    out = []
    for m in re.finditer(r"[^，,。；;、！？!?]*[，,。；;、！？!?]?", str(text or "")):
        s = m.group().strip()
        if s:
            out.append(s)
    # 尾部无标点的残段并入最后一句
    tail = re.split(r"[，,。；;、！？!?]", str(text or ""))[-1].strip()
    if tail and (not out or not out[-1].endswith(tail)):
        out.append(tail + "。")
    return out


def _prefixes(clauses: list[str], max_len: int) -> list[str]:
    """累积完整分句前缀；只以句号/分号/问号收尾，逗号短语结尾会自然接下一分句。"""
    out, buf = [], ""
    for c in clauses:
        buf += c
        s = buf.strip()
        if re.search(r"[。；;！？!?]$", s) and len(s) <= max_len:
            out.append(s)
        elif len(s) > max_len:
            break
    return out


def _candidates(caption: str, narration: str, limit_chars: int) -> list[str]:
    """候选旁白均为**完整语义单元**，绝不硬截断出半截词。"""
    out: list[str] = []

    def add(x: str):
        x = str(x or "").strip()
        if x and x not in out:
            out.append(x)

    add(narration)
    for s in _prefixes(_clauses(narration), limit_chars):
        add(s)
    o = _oralize(caption)
    add(o)
    for s in _prefixes(_clauses(o), limit_chars):
        add(s)
    add(caption)
    return out


def _score(text: str, caption: str, avail: float, hard_limit: float,
           original: str) -> tuple[bool, float]:
    """候选是否合格 + 打分（越大越好）。完整性优先，改动最小次之。"""
    shared = len(speech_chars(caption) & speech_chars(text)) if caption else 99
    align = alignment_score(caption, text) if caption else 1.0
    est = _est(normalize_for_speech(text) or text)
    ok = (shared >= 2 and align >= 0.15 and est <= hard_limit)
    # 完整性：以句末标点收尾、且没有把词切在半截（无「最/效」这类孤立尾字很难自动判，
    # 但硬截断候选已不再生成，这里只奖励标准句末）
    complete = bool(re.search(r"[。！？!?；;]$", text))
    bonus = 2.0 if est <= avail * 0.94 else 0.0
    syl = len(plan_prosody(text, VoiceConfig()))
    val = (3.0 if complete else 0.0) + bonus + min(syl, 30) * 0.02 \
        + shared * 0.01 + align * 0.1
    if text == original:
        val += 2.0
    elif original and text and original.startswith(text.rstrip("。！？!?")):
        val += 1.2  # 完整分句前缀，尽量保留原意
    return ok, val


class _Fixer:
    def __init__(self, spec: dict):
        self.spec = spec
        self.changes: list[dict] = []
        self.skipped: list[dict] = []

    def log(self, scene_id: str, field: str, before, after, reason: str,
            verify_id: str):
        self.changes.append({"scene_id": scene_id, "field": field,
                             "before": before, "after": after,
                             "reason": reason, "verify_id": verify_id})

    def skip(self, check: str, reason: str, verify_id: str):
        self.skipped.append({"check": check, "reason": reason,
                             "verify_id": verify_id})

    def scene_avail(self, sc: dict, meta: dict) -> tuple[float, float]:
        fps = float(meta["fps"])
        if "frames" in sc:
            dur = int(sc["frames"]) / fps
        elif "duration" in sc:
            dur = float(sc["duration"])
        else:
            dur = 3.0
        avail = dur - 0.14 + 0.22
        return avail, avail * 1.15  # critic 的报错阈值

    def set_duration(self, sc: dict, meta: dict, sec: float):
        if "frames" in sc:
            before = sc["frames"]
            sc["frames"] = int(round(sec * float(meta["fps"])))
            self.log(sc["id"], "frames", before, sc["frames"],
                     "加长镜头以容纳旁白", "22,13")
        else:
            before = sc.get("duration", 3.0)
            sc["duration"] = round(sec, 2)
            self.log(sc["id"], "duration", before, sc["duration"],
                     "加长镜头以容纳旁白", "22,13")

    # ---- 各修复器 ----
    def fix_long_narration(self, pf: dict) -> int:
        """布局自检(22) / 裁切(13,35)：精简旁白或加长镜头。"""
        meta = self.spec["meta"]
        n = 0
        for sc in self.spec["scenes"]:
            nar = str(sc.get("narration", "")).strip()
            if not nar:
                continue
            avail, hard = self.scene_avail(sc, meta)
            cur = _est(nar, 1.0)
            # 只处理 critic 会报错（error 级）的场景；WARN 级的「建议加速」不动，
            # 否则原本 PASS 的 spec 也会被改写，破坏幂等性
            if cur <= hard:
                continue
            cap = str(sc.get("caption", ""))
            limit_chars = max(4, int(avail * 4.5))
            cands = _candidates(cap, nar, limit_chars)
            scored = [(s, *_score(s, cap, avail, hard, nar)) for s in cands]
            good = [(s, v) for s, ok, v in scored if ok]
            if good:
                best = max(good, key=lambda x: x[1])[0]
                if best != nar:
                    self.log(sc["id"], "narration", nar, best,
                             f"旁白约 {cur:.2f}s 超出镜头余量 {avail:.2f}s，"
                             "按句读精简并保留与字幕共享汉字", "22,16,13")
                    sc["narration"] = best
                    n += 1
                    continue
            # 没有合格候选：按「连 WARN 都不触发」的目标一次加长到位（上限 8s）
            # limit = dur - 0.14 + 0.22 = dur + 0.08；要求 est <= limit*0.94
            need = cur / 0.94 - 0.08 + 0.10
            sec = min(8.0, max(need, (sc.get("duration", 3.0) or 3.0) + 0.6))
            self.set_duration(sc, meta, sec)
            n += 1
        return n

    def fix_mismatch(self, pf: dict) -> int:
        """旁白与字幕错配(16)：用字幕重建口语旁白，同时不超镜头余量。"""
        meta = self.spec["meta"]
        n = 0
        for sc in self.spec["scenes"]:
            cap, nar = str(sc.get("caption", "")), str(sc.get("narration", "")).strip()
            if not cap:
                continue
            shared = len(speech_chars(cap) & speech_chars(nar))
            align = alignment_score(cap, nar)
            if shared >= 2 and align >= 0.15:
                continue
            avail, hard = self.scene_avail(sc, meta)
            limit_chars = max(4, int(avail * 4.5))
            cands = _candidates(cap, nar, limit_chars)
            good = []
            for s in cands:
                ok, v = _score(s, cap, avail, hard, nar)
                if ok and len(speech_chars(cap) & speech_chars(s)) >= 2:
                    good.append((s, v))
            if good:
                best = max(good, key=lambda x: x[1])[0]
                self.log(sc["id"], "narration", nar, best,
                         f"与字幕共享汉字 {shared}（需≥2），按字幕重建口语旁白", "16")
                sc["narration"] = best
                n += 1
        return n

    def fix_last_caption(self, pf: dict) -> int:
        """末镜头字幕(19)：从旁白或 props 补 caption，且与旁白共享汉字。"""
        sc = self.spec["scenes"][-1]
        if str(sc.get("caption", "")).strip():
            return 0
        nar = str(sc.get("narration", "")).strip()
        p = sc.get("props", {}) or {}
        cand = [nar.rstrip("。！？!?，, "), str(p.get("headline", "")),
                str(p.get("title", "")), "要点回顾"]
        before = sc.get("caption", "")
        for c in cand:
            c = str(c).strip()
            if c and (not nar or len(speech_chars(c) & speech_chars(nar)) >= 2):
                sc["caption"] = c
                self.log(sc["id"], "caption", before, c,
                         "末镜头缺字幕，字幕需覆盖到片尾", "19,18")
                return 1
        return 0

    def fix_missing_narration(self, pf: dict) -> int:
        """段数(11)/覆盖率(12)：给缺旁白的镜头生成短旁白。"""
        meta = self.spec["meta"]
        n = 0
        for sc in self.spec["scenes"]:
            if str(sc.get("narration", "")).strip():
                continue
            cap = str(sc.get("caption", "")).strip()
            if not cap:
                continue
            avail, hard = self.scene_avail(sc, meta)
            limit_chars = max(4, int(avail * 4.5))
            good = []
            for s in _candidates(cap, "", limit_chars):
                ok, v = _score(s, cap, avail, hard, "")
                if ok:
                    good.append((s, v))
            if good:
                best = max(good, key=lambda x: x[1])[0]
                self.log(sc["id"], "narration", "", best,
                         "镜头缺旁白，按字幕补口语短句", "11,12")
                sc["narration"] = best
                n += 1
        return n

    def fix_roles(self, pf: dict) -> int:
        """角色区分(23)：把 voice_roles 的 f0 拉开到至少 20Hz。"""
        roles = self.spec["meta"].get("voice_roles") or {}
        if len(roles) < 2:
            return 0
        f0s = [float(v.get("f0", 0)) for v in roles.values() if v.get("f0")]
        if len(set(f0s)) == len(f0s) and (len(f0s) < 2 or
                                          min(abs(a - b) for i, a in enumerate(f0s)
                                              for b in f0s[i + 1:]) >= 20):
            return 0
        n = 0
        for i, (name, r) in enumerate(roles.items()):
            before = r.get("f0")
            r["f0"] = round(120.0 + i * 36.0, 1)
            self.log("meta.voice_roles." + name, "f0", before, r["f0"],
                     "角色基频需相差至少 20Hz 才能区分", "23")
            n += 1
        return n

    def note_unfixable(self, pf: dict):
        """不静默降级：服务不可达/声明真人级由用户决定，绝不自动改。"""
        for c in pf["checks"]:
            if c["pass"] or c["severity"] != "error":
                continue
            vid = str(c["verify_id"])
            if "29" in vid or "33" in vid:
                self.skip(c["check"],
                          "音源服务不可达属于环境事实；自动降级到机械音会破坏"
                          "『不静默降级』约束。请提供逐句音轨目录或换到服务可达的机器",
                          vid)
            elif "30" in vid:
                self.skip(c["check"], "音色名需用户按 --voice-list 选择", vid)
            elif "17" in vid:
                self.skip(c["check"], "韵律不足需人工补写旁白内容", vid)

    def round(self, pf: dict) -> int:
        """一轮修复：返回改动数。顺序有依赖，故串行。"""
        n = 0
        n += self.fix_long_narration(pf)
        n += self.fix_mismatch(pf)
        n += self.fix_last_caption(pf)
        n += self.fix_missing_narration(pf)
        n += self.fix_roles(pf)
        self.note_unfixable(pf)
        return n


def autofix(spec: dict, *, probe_cfg: VoiceConfig | None = None,
            max_rounds: int = MAX_ROUNDS) -> dict:
    """修复 spec 并返回完整审计：before/after 预检、改动清单、不可修项。"""
    work = copy.deepcopy(spec)
    # 保留 _base_dir：修完直接渲染时仍要解析相对素材路径；写盘时再剔除
    before = preflight(work, probe_cfg=probe_cfg)
    fixer = _Fixer(work)
    rounds = []
    for i in range(max_rounds):
        pf = preflight(work, probe_cfg=probe_cfg) if i else before
        n = fixer.round(pf)
        rounds.append({"round": i + 1, "changes": n,
                       "verdict": pf["verdict"],
                       "predicted_verify_failures": pf["predicted_verify_failures"]})
        if n == 0 or pf["verdict"] != "FAIL":
            break
    after = preflight(work, probe_cfg=probe_cfg)
    errors_left = [c["check"] for c in after["checks"]
                   if not c["pass"] and c["severity"] == "error"]
    payload = json.dumps(work, ensure_ascii=False, sort_keys=True)
    return {
        "format": "code2video.autofix/1",
        "spec": work,
        "before": {"verdict": before["verdict"], "passed": before["passed"],
                   "total": before["total"],
                   "predicted_verify_failures": before["predicted_verify_failures"],
                   "fixes": before["fixes"]},
        "after": {"verdict": after["verdict"], "passed": after["passed"],
                  "total": after["total"],
                  "predicted_verify_failures": after["predicted_verify_failures"],
                  "summary": after["summary"]},
        "changes": fixer.changes,
        "skipped": fixer.skipped,
        "rounds": rounds,
        "errors_left": errors_left,
        "resolved": not errors_left,
        "idempotent": len(fixer.changes) == 0,
        "deterministic": True,
        "spec_sha256": hashlib.sha256(payload.encode()).hexdigest()[:16],
        "note": ("自动修复只处理可从 spec 推算的预检 error 项；环境类"
                 "（音源服务不可达）不做静默降级，列在 skipped 里"),
    }


def write_autofix(result: dict, spec_path: str, report_path: str | None = None) -> dict:
    """落盘修复后的 spec 与审计报告，返回路径。"""
    spec_path = os.path.abspath(spec_path)
    os.makedirs(os.path.dirname(spec_path) or ".", exist_ok=True)
    with open(spec_path, "w", encoding="utf-8") as f:
        clean = {k: v for k, v in result["spec"].items() if not k.startswith("_")}
        json.dump(clean, f, ensure_ascii=False, indent=2)
    rp = os.path.abspath(report_path or os.path.splitext(spec_path)[0] + "_autofix.json")
    audit = {k: v for k, v in result.items() if k != "spec"}
    audit["spec_path"] = spec_path
    with open(rp, "w", encoding="utf-8") as f:
        json.dump(audit, f, ensure_ascii=False, indent=2)
    return {"spec": spec_path, "report": rp}
