from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor

import numpy as np

from .mix import master, write_wav_f32
from .audio import SR
from .critic import check_layout
from .planner import Storyboard, storyboard_summary
from .renderer import render_frame
from .subtitle import write_srt, write_ass, write_words_json
from .voice import VoiceConfig

RENDER_ENGINE_VERSION = "0.4.2"  # 渲染逻辑变更时递增，避免复用旧像素帧

_SB: Storyboard | None = None
_PATHS: dict | None = None


def _init_file_worker(sb: Storyboard, paths: dict):
    global _SB, _PATHS
    _SB, _PATHS = sb, paths


def _render_to_file(index: int) -> None:
    """worker 直接落盘，避免把每帧字节 pickle 回传主进程（IPC 瓶颈）。"""
    assert _SB is not None and _PATHS is not None
    buf = render_frame(index, _SB)
    with open(_PATHS[index], "wb") as f:
        f.write(buf)


class FFmpegPipe:
    """帧缓冲区通过 image2pipe 直接喂给 FFmpeg，支持第二路音频混流。"""

    def __init__(self, out_path: str, fps: int, crf: int = 20,
                 preset: str = "veryfast", audio_path: str | None = None):
        os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
        self.cmd = [
            "ffmpeg", "-y", "-loglevel", "error",
            "-f", "image2pipe", "-vcodec", "mjpeg", "-r", str(fps), "-i", "-",
        ]
        if audio_path:
            self.cmd += ["-i", audio_path]
        self.cmd += [
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", str(crf),
            "-preset", preset, "-movflags", "+faststart",
        ]
        if audio_path:
            self.cmd += ["-c:a", "aac", "-b:a", "160k", "-shortest"]
        self.cmd.append(out_path)
        self.proc = None

    def __enter__(self):
        self.proc = subprocess.Popen(self.cmd, stdin=subprocess.PIPE)
        return self

    def write(self, buf: bytes):
        self.proc.stdin.write(buf)

    def __exit__(self, exc_type, exc, tb):
        if self.proc and self.proc.stdin:
            self.proc.stdin.close()
        code = self.proc.wait() if self.proc else -1
        if code != 0:
            raise RuntimeError(f"ffmpeg exited with {code}")
        return False


def _source_refs(props: dict) -> set:
    """只把场景真正引用的 source 纳入签名，避免改一处源码让全片缓存失效。"""
    refs = set()

    def walk(o):
        if isinstance(o, dict):
            for k, v in o.items():
                if k == "source" and isinstance(v, str):
                    refs.add(v)
                else:
                    walk(v)
        elif isinstance(o, (list, tuple)):
            for v in o:
                walk(v)
    walk(props)
    return refs


def scene_signature(sb: Storyboard, scene) -> str:
    refs = _source_refs(scene.props)
    payload = {
        "engine": RENDER_ENGINE_VERSION,
        "type": scene.type, "props": scene.props, "frames": scene.frames,
        "transition_in": scene.transition_in, "caption": scene.caption,
        "theme": sb.theme.name, "w": sb.width, "h": sb.height, "fps": sb.fps,
        "bpm": sb.bpm, "burn": sb.burn_captions, "margin": sb.safe_margin,
        "sources": {k: {"lines": v.get("lines"), "raw": v.get("raw"),
                        "filename": v.get("filename"), "language": v.get("language"),
                        "output_lines": v.get("output_lines"), "status": v.get("status")}
                    for k, v in sb.sources.items() if k in refs},
    }
    if sb.meta.get("theme_tokens_hash"):
        # 同名主题改了配色也必须让帧缓存失效；内置主题不加此项，旧缓存不受影响
        payload["theme_tokens_hash"] = sb.meta["theme_tokens_hash"]
    if sb.meta.get("karaoke"):
        # 词级时间码会改变画面，启用时必须进缓存键；未启用时 payload 保持原样
        payload["karaoke"] = sb.meta.get("_word_timings_hash", "")
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.md5(blob.encode()).hexdigest()[:16]


def cache_paths(sb: Storyboard, cache_dir: str) -> dict:
    """场景级缓存：未改动的分镜直接复用上一轮的帧字节。"""
    out = {}
    for i, s in enumerate(sb.scenes):
        sig = scene_signature(sb, s)
        prev_sig = scene_signature(sb, sb.scenes[i - 1])[:8] if i > 0 else ""
        for local in range(s.frames):
            # 只有转场帧依赖上一镜头末帧；其余帧用本场景签名，避免过度失效
            key = sig + "_" + prev_sig if (local < s.transition_frames and prev_sig) else sig
            out[s.start + local] = os.path.join(cache_dir, f"{key}_{local:05d}.jpg")
    return out


def render_video(sb: Storyboard, out_path: str, workers: int = 4, crf: int = 20,
                 *, cache_dir: str | None = None, srt_path: str | None = None,
                 audio_path: str | None = None, preset: str = "veryfast",
                 voice_cfg: VoiceConfig | None = None,
                 karaoke: bool | None = None) -> dict:
    """两阶段渲染：先并行落帧，再按帧序喂 FFmpeg，解耦渲染与编码的反压。"""
    t0 = time.time()
    total = sb.total_frames
    duration = total / sb.fps

    srt_info = write_srt(sb, srt_path or (os.path.splitext(out_path)[0] + ".srt"))
    m = sb.meta
    cfg = voice_cfg or VoiceConfig(
        backend=m.get("voice_backend", "auto") if m.get("voice", True) else "none",
        voice=m.get("voice_id", "zh-CN-YunxiNeural"),
        f0=float(m.get("voice_f0", 132.0)),
        rate=float(m.get("voice_rate", 1.0)),
        style=m.get("voice_style", "narration"),
    )
    voice_cache = os.path.join(cache_dir, "voice") if cache_dir else None
    pcm, quality = master(sb, cfg, cache_dir=voice_cache,
                          duck_db=float(m.get("duck_db", -9.0)),
                          target_lufs=float(m.get("target_lufs", -16.0)))
    # 音频确定性：同输入重做一次母带，逐样本比对（含语音微扰与配乐随机源）
    pcm2, _ = master(sb, cfg, cache_dir=voice_cache,
                     duck_db=float(m.get("duck_db", -9.0)),
                     target_lufs=float(m.get("target_lufs", -16.0)))
    audio_deterministic = bool(pcm.shape == pcm2.shape and np.array_equal(pcm, pcm2))
    audio_hash = hashlib.md5((np.clip(pcm, -1, 1) * 32767).astype("<i2").tobytes()).hexdigest()
    wav = audio_path or (os.path.splitext(out_path)[0] + ".wav")
    wav_path = write_wav_f32(wav, pcm)
    audio_info = {"path": wav_path, "duration_sec": round(len(pcm) / SR, 2),
                  "sample_rate": SR, "lufs": quality["integrated_lufs"],
                  "true_peak_db": quality["true_peak_db"],
                  "md5_pcm16": audio_hash, "deterministic": audio_deterministic}

    # 词级时间码：由韵律规划反推，与波形逐样本一致，不需要 ASR 对齐
    timings = quality.get("word_timings", [])
    stem = os.path.splitext(out_path)[0]
    words_info = write_words_json(stem + "_words.json", timings,
                                  fps=sb.fps, resolution=f"{sb.width}x{sb.height}")
    ass_info = write_ass(sb, stem + ".ass", timings)
    do_karaoke = bool(m.get("karaoke")) if karaoke is None else bool(karaoke)
    if do_karaoke:
        m["karaoke"] = True
        m["_word_timings"] = timings
        m["_word_timings_hash"] = hashlib.md5(
            json.dumps(timings, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]

    keep = bool(cache_dir)
    frame_dir = cache_dir or tempfile.mkdtemp(
        prefix=".c2v_frames_", dir=os.path.dirname(os.path.abspath(out_path)) or ".")
    os.makedirs(frame_dir, exist_ok=True)
    paths = cache_paths(sb, frame_dir)
    missing = [i for i in range(total) if not os.path.isfile(paths[i])]
    cache_hits = total - len(missing)

    # --- Phase 1: 并行逐帧渲染，直接落盘 ---
    if missing:
        with ProcessPoolExecutor(max_workers=max(1, workers),
                                 initializer=_init_file_worker,
                                 initargs=(sb, paths)) as pool:
            list(pool.map(_render_to_file, missing, chunksize=8))

    # --- Phase 2: 严格按帧序编码 ---
    hashes: dict[int, str] = {}
    dedup_hits = 0
    last_buf: bytes | None = None
    with FFmpegPipe(out_path, sb.fps, crf, preset=preset,
                    audio_path=audio_info["path"] if audio_info else None) as pipe:
        for idx in range(total):
            with open(paths[idx], "rb") as f:
                buf = f.read()
            if buf == last_buf:
                dedup_hits += 1
            else:
                last_buf = buf
            pipe.write(last_buf)
            if idx % max(1, total // 16) == 0:
                hashes[idx] = hashlib.md5(last_buf).hexdigest()

    deterministic = True
    for idx, expected in list(hashes.items())[:8]:
        with open(paths[idx], "rb") as f:
            cached = f.read()
        if hashlib.md5(render_frame(idx, sb)).hexdigest() != hashlib.md5(cached).hexdigest():
            deterministic = False
            break

    if not keep:
        shutil.rmtree(frame_dir, ignore_errors=True)

    elapsed = time.time() - t0
    report = {
        "output": os.path.abspath(out_path),
        "size_bytes": os.path.getsize(out_path),
        "resolution": f"{sb.width}x{sb.height}",
        "aspect_label": m.get("aspect_label", ""),
        "caption_reserve": sb.caption_reserve,
        "typo_unit": sb.typo_unit,
        "fps": sb.fps,
        "total_frames": total,
        "duration_sec": round(duration, 2),
        "theme": sb.theme.name,
        "theme_tokens": m.get("theme_tokens_norm"),
        "scenes": storyboard_summary(sb),
        "scene_type_count": {k: sum(1 for s in sb.scenes if s.type == k)
                             for k in sorted({s.type for s in sb.scenes})},
        "transitions_used": sorted({s.transition_in for s in sb.scenes if s.transition_frames}),
        "audio": audio_info,
        "audio_master": quality,
        "subtitles": srt_info,
        "word_timings": {"json": words_info, "ass": ass_info,
                         "stats": quality.get("word_timing_stats", {}),
                         "karaoke_burned": do_karaoke},
        "bpm": sb.bpm,
        "render_sec": round(elapsed, 2),
        "render_fps": round(total / elapsed, 1) if elapsed else 0,
        "workers": workers,
        "pipeline": "two-phase (parallel frames -> ordered ffmpeg pipe)",
        "cache_dir": os.path.abspath(cache_dir) if cache_dir else None,
        "cache_hits": cache_hits,
        "static_frame_reuse": dedup_hits,
        "deterministic": deterministic,
        "deterministic_hash_samples": len(hashes),
        "audio_deterministic": audio_deterministic,
        "audio_pcm16_md5": audio_hash,
        "layout_check": check_layout(sb),
        "exec_output_lines": {k: v.get("output_lines", []) for k, v in sb.sources.items()},
    }
    # 输入溯源下沉到渲染层：CLI / batch / 编程式 API 三条出片路径统一带快照，
    # 调用方无需各自记得注入，反推才真正处处无损。
    if getattr(sb, "source_spec", None):
        from .snapshot import enrich_snapshot, make_snapshot
        report["spec_snapshot"] = enrich_snapshot(
            make_snapshot(sb.source_spec), sb.sources)
    return report


def save_report(report: dict, path: str):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
