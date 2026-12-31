"""配音工作台：从 spec 导出逐句配音清单，并体检已有音轨目录。

出片前用户真正需要的是两件事：
1. 到底要配哪些句、每句有多长余量、用哪个音色与风格 —— `voice_plan`；
2. 录/合成完的音轨目录能不能直接出片、会不会被裁切、词边界有没有配错 —— `doctor_track`。

两者完全离线，不依赖神经服务；`doctor_track` 会在出片前把问题拦下来，
而不是等渲染完再靠成片验收返工。
"""

from __future__ import annotations

import csv
import json
import os
import wave

import numpy as np

from .audio import SR
from .textnorm import alignment_score, normalize_for_speech
from .voice import EDGE_ZH_VOICES, auto_assign_edge_voices

AUDIO_EXTS = (".wav", ".mp3", ".flac", ".m4a", ".ogg")
LEAD = 0.14          # 与 mix.build_narration 一致
TAIL_ALLOW = 0.22    # 允许人声跨过镜头切点一点点
MAX_ATEMPO = 1.60    # 与 mix.time_stretch 上限一致


def _scene_rows(spec: dict) -> list[dict]:
    """按 spec 场景顺序给出配音任务；时长口径与 build_narration 同源。"""
    meta = spec["meta"]
    fps = float(meta["fps"])
    roles, role_info = ({}, {})
    if meta.get("voice_roles") and meta.get("auto_voice_roles", True):
        roles, role_info = auto_assign_edge_voices(
            meta["voice_roles"], meta.get("voice_id", "zh-CN-XiaoxiaoNeural"))
    else:
        roles = dict(meta.get("voice_roles", {}) or {})
    rows = []
    acc_frames = 0
    for sc in spec["scenes"]:
        frames = int(sc.get("frames", 0)) or (int(sc.get("end_frame", 0))
                                              - int(sc.get("start_frame", 0)))
        dur = frames / fps if frames else float(sc.get("duration", 3.0))
        start = float(sc["start_sec"]) if "start_sec" in sc else acc_frames / fps
        end = start + dur
        acc_frames += frames or int(round(dur * fps))
        text = str(sc.get("narration") or sc.get("caption") or "").strip()
        pos = start + LEAD
        avail = end - pos + TAIL_ALLOW
        speaker = str(sc.get("speaker", "") or "")
        r = roles.get(speaker, {}) if roles else {}
        voice = r.get("voice") or meta.get("voice_id", "zh-CN-XiaoxiaoNeural")
        style = r.get("style") or meta.get("voice_style", "narration")
        rows.append({
            "scene_id": sc["id"],
            "scene_type": sc.get("type", ""),
            "speaker": speaker,
            "caption": str(sc.get("caption", "")),
            "narration": text,
            "spoken_text": normalize_for_speech(text),
            "voice": voice,
            "style": style,
            "voice_role": r.get("voice_role", meta.get("voice_role", "")),
            "rate": float(r.get("rate", meta.get("voice_rate", 1.0))),
            "voice_source": (role_info.get(speaker, {}).get("source")
                             or ("explicit" if r.get("voice") else "meta")),
            "start_sec": round(start, 3),
            "end_sec": round(end, 3),
            "scene_sec": round(dur, 3),
            "available_sec": round(avail, 3),
            "target_speech_sec": round(avail * 0.94, 3),
            "audio_file": sc["id"] + ".wav",
            "words_file": sc["id"] + ".words.json",
        })
    return rows


def voice_plan(spec: dict) -> dict:
    m = spec["meta"]
    rows = _scene_rows(spec)
    return {
        "format": "code2video.voice-plan/1",
        "title": m.get("title", ""),
        "voice_backend": m.get("voice_backend", "auto"),
        "voice_id": m.get("voice_id", ""),
        "voice_style": m.get("voice_style", "narration"),
        "require_neural": bool(m.get("require_neural")),
        "sample_rate": SR,
        "segment_count": len(rows),
        "total_target_speech_sec": round(sum(r["target_speech_sec"] for r in rows), 2),
        "available_voices": EDGE_ZH_VOICES,
        "segments": rows,
        "usage": ("按 audio_file 命名逐句生成/录音，可选写 words.json 词边界；"
                  "出片用 --voice-backend segments --voice-segments-dir DIR；"
                  "出片前用 --voice-doctor DIR --spec <spec> 体检"),
    }


def write_voice_plan(plan: dict, path: str, fmt: str = "json") -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    if fmt == "json":
        with open(path, "w", encoding="utf-8") as f:
            json.dump(plan, f, ensure_ascii=False, indent=2)
    elif fmt == "csv":
        cols = ["scene_id", "speaker", "voice", "style", "rate", "start_sec",
                "end_sec", "available_sec", "target_speech_sec", "audio_file",
                "words_file", "spoken_text", "narration", "caption"]
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
            w.writeheader()
            for r in plan["segments"]:
                w.writerow(r)
    elif fmt in ("md", "markdown"):
        lines = [f"# 配音清单：{plan['title']}", "",
                 f"- 后端 `{plan['voice_backend']}` / 音色 `{plan['voice_id']}` / "
                 f"风格 `{plan['voice_style']}`",
                 f"- 共 {plan['segment_count']} 句，累计可用朗读 "
                 f"{plan['total_target_speech_sec']}s，采样率 {plan['sample_rate']}",
                 "", "| # | 镜头 | 说话人 | 音色 / 风格 | 可用(s) | 音频文件 | 朗读文本 |",
                 "|---|---|---|---|---|---|---|"]
        for i, r in enumerate(plan["segments"], 1):
            who = r["speaker"] or "-"
            lines.append(f"| {i} | `{r['scene_id']}` | {who} | "
                         f"`{r['voice']}` / `{r['style']}` | "
                         f"{r['target_speech_sec']:.2f} | `{r['audio_file']}` | "
                         f"{r['spoken_text'].replace('|', '/')} |")
        lines += ["", "> 出片前体检：`python -m code2video --voice-doctor DIR --spec <spec>`", ""]
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
    else:
        raise ValueError(f"不支持的配音清单格式 {fmt!r}（json / csv / md）")
    return os.path.abspath(path)


def _audio_duration(path: str) -> tuple[float, np.ndarray | None]:
    """返回 (秒, 解码音频)；wav 走 wave 快速路径，其余交给 FFmpeg。"""
    if path.lower().endswith(".wav"):
        try:
            with wave.open(path, "rb") as f:
                n, rate = f.getnframes(), f.getframerate()
                raw = f.readframes(n)
            pcm = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
            return n / rate, pcm
        except (wave.Error, EOFError):
            pass
    from .voice import _decode
    pcm = _decode(path)
    return len(pcm) / SR, pcm


def _find_audio(d: str, sid: str) -> str | None:
    for ext in AUDIO_EXTS:
        p = os.path.join(d, sid + ext)
        if os.path.isfile(p):
            return p
    return None


def doctor_track(d: str, spec: dict) -> dict:
    """体检逐句音轨目录，出片前把缺失/裁切/词边界错配拦下来。"""
    rows = _scene_rows(spec)
    checks: list[dict] = []

    def ck(name: str, ok: bool, detail: str = ""):
        checks.append({"check": name, "pass": bool(ok), "detail": str(detail)})

    ck("音轨目录存在", os.path.isdir(d), d)
    if not os.path.isdir(d):
        return _doctor_result(checks, rows)
    man_path = os.path.join(d, "manifest.json")
    man = {}
    if os.path.isfile(man_path):
        try:
            man = json.load(open(man_path, encoding="utf-8"))
        except (OSError, ValueError):
            man = {}
    man_segs = {s.get("scene_id", ""): s for s in man.get("segments", [])}

    missing, silent, risky, slow, decoded = [], [], [], [], []
    boundary_missing, boundary_bad, boundary_time = [], [], []
    voice_bad = []
    total_sec = (rows[-1]["end_sec"] + 1.0) if rows else 1.0
    mix_pcm = np.zeros(int(total_sec * SR))
    seg_meta = []
    for r in rows:
        sid = r["scene_id"]
        p = _find_audio(d, sid)
        if not p:
            missing.append(sid)
            continue
        try:
            dur, pcm = _audio_duration(p)
        except Exception as e:  # noqa: BLE001
            slow.append(f"{sid}({type(e).__name__})")
            continue
        decoded.append(sid)
        if pcm is not None and pcm.size:
            if float(np.sqrt(np.mean(pcm ** 2))) < 0.005:
                silent.append(sid)
            o = int(max(0, r["start_sec"] + LEAD) * SR)
            n = min(len(mix_pcm) - o, len(pcm))
            if n > 0:
                mix_pcm[o:o + n] += pcm[:n]
        seg_meta.append({"scene_id": sid, "text": r["narration"],
                         "spoken_text": r["spoken_text"],
                         "start_sec": r["start_sec"] + LEAD,
                         "end_sec": r["start_sec"] + LEAD + dur,
                         "speaker": r["speaker"]})
        target = r["target_speech_sec"]
        if dur > r["available_sec"] * MAX_ATEMPO:
            risky.append(f"{sid}({dur:.2f}s)")
        elif dur > target:
            slow.append(f"{sid}(建议 rate×{min(MAX_ATEMPO, dur/target):.2f})")
        # 词边界：manifest 声明了就必须有，且有则必须与朗读文本一致
        wp = os.path.join(d, sid + ".words.json")
        if os.path.isfile(wp):
            try:
                w = json.load(open(wp, encoding="utf-8"))
                bd = w.get("word_boundary", [])
                if not bd:
                    boundary_bad.append(f"{sid}(空)")
                else:
                    btext = "".join(str(x.get("text", "")) for x in bd)
                    score = alignment_score(r["spoken_text"], btext)
                    if score < 0.5:
                        boundary_bad.append(f"{sid}(覆盖 {score:.2f})")
                    offs = [float(x.get("offset", 0)) / 1e7 for x in bd]
                    ends = [o + float(x.get("duration", 0)) / 1e7 for o, x in zip(offs, bd)]
                    if (any(ends[i] > offs[i + 1] + 0.02 for i in range(len(bd) - 1))
                            or ends[-1] > dur + 0.25 or offs[0] < -0.01):
                        boundary_time.append(sid)
            except (OSError, ValueError, TypeError, IndexError) as e:
                boundary_bad.append(f"{sid}({type(e).__name__})")
        elif man_segs.get(sid, {}).get("boundary_count"):
            boundary_missing.append(sid)
        if man_segs.get(sid, {}).get("voice") and r["voice"]:
            if man_segs[sid]["voice"] != r["voice"]:
                voice_bad.append(f"{sid}: {man_segs[sid]['voice']} != {r['voice']}")

    ck("必需音频齐全", not missing,
       f"{len(decoded)}/{len(rows)} 段" + (f" / 缺 {missing}" if missing else ""))
    ck("音频可解码且非静音", not silent and len(decoded) == len(rows) - len(missing),
       f"静音 {silent}" if silent else "全部有效")
    ck("无旁白裁切风险", not risky,
       f"超 atempo 上限 {risky}" if risky else
       (f"需保持音高加速 {slow}" if slow else "全部可容纳"))
    ck("词边界文件齐全", not boundary_missing,
       f"manifest 声明但缺文件 {boundary_missing}" if boundary_missing else "齐全或无声明")
    ck("词边界文本与朗读一致", not boundary_bad,
       f"错配 {boundary_bad}" if boundary_bad else "一致或未启用词边界")
    ck("词边界时间码有效", not boundary_time,
       f"越界 {boundary_time}" if boundary_time else "单调且在音频时长内")
    ck("音轨音色与分镜一致", not voice_bad,
       f"不一致 {voice_bad}" if voice_bad else "一致或 manifest 未记录")
    from .voice import SegmentsDirBackend
    ck("后端就绪可出片", SegmentsDirBackend(d).available() and not missing,
       f"segments-dir={SegmentsDirBackend(d).available()} / 缺 {len(missing)} 段")

    # 声学预警（不计入体检通过项）：出片前就告知会不会被验收第 34 项拦下，
    # 避免用户等完整渲染后才发现机械音冒充。
    advisory = {}
    try:
        from .audio_forensics import voice_forensics
        q = {"f0_hz": spec["meta"].get("voice_f0", 132.0),
             "rate": spec["meta"].get("voice_rate", 1.0),
             "style": spec["meta"].get("voice_style", "narration")}
        f = voice_forensics(mix_pcm, seg_meta, q, max_segments=5)
        declared = bool(spec["meta"].get("require_neural")) or \
            spec["meta"].get("voice_backend") in ("edge", "neural", "segments",
                                                  "sherpa", "piper", "external")
        blocked = declared and f["verdict"] == "formant-like"
        advisory = {"forensics": f, "declared_neural": declared,
                    "will_be_blocked_by_check_34": blocked,
                    "warning": ("音轨检出本地共振峰合成痕迹，声明真人级出片会被"
                                "验收第 34 项拦下；请换成神经 TTS / 真人录音"
                                if blocked else "无")}
    except Exception as e:  # noqa: BLE001 - 预警失败不影响体检结论
        advisory = {"error": f"{type(e).__name__}: {e}"}
    return _doctor_result(checks, rows, {
        "decoded_segments": len(decoded), "manifest_segments": len(man_segs),
        "need_atempo": slow, "boundary_bad": boundary_bad,
        "extra_audio": sorted({os.path.splitext(f)[0] for f in os.listdir(d)
                               if f.lower().endswith(AUDIO_EXTS)}
                              - {r["scene_id"] for r in rows}),
    }, advisory)


def _doctor_result(checks: list[dict], rows: list[dict], extra: dict | None = None,
                   advisory: dict | None = None) -> dict:
    passed = sum(1 for c in checks if c["pass"])
    return {
        "verdict": "PASS" if passed == len(checks) else "FAIL",
        "passed": passed, "total": len(checks),
        "expected_segments": len(rows),
        "checks": checks,
        "extra": extra or {},
        "advisory": advisory or {},
        "hint": ("可出片：python -m code2video --spec <spec> --voice-backend segments "
                 "--voice-segments-dir <DIR> --require-natural-voice"
                 if passed == len(checks) else "修复上述失败项后再出片"),
    }
