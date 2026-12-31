"""逐句生成真人级旁白音频目录（供 --voice-segments-dir 使用）。

用途：在能联网 / 有本地神经 TTS 模型的机器上，把 spec 里每句旁白
用真人级音色合成为 `<镜头 id>.wav`，之后引擎按镜头铺轨、混音、做词级字幕。

```bash
# 联网环境：微软 Edge 神经音色（最像真人，无需模型）
python tools/make_neural_track.py --spec examples/spec_ai_trends_2026.json \
  --backend edge --out-dir ./voice_zh --voice zh-CN-YunxiNeural

# 离线环境：sherpa-onnx 中文 VITS 模型（CPU 可跑）
SHERPA_TTS_MODEL_DIR=/path/vits-melo-tts-zh_en \
python tools/make_neural_track.py --spec ... --backend sherpa --out-dir ./voice_zh

# 离线环境：Piper 中文模型
PIPER_MODEL=/path/zh_CN-huayan-medium.onnx \
python tools/make_neural_track.py --spec ... --backend piper --out-dir ./voice_zh

# 然后出片
python -m code2video --spec examples/spec_ai_trends_2026.json \
  --voice-backend segments --voice-segments-dir ./voice_zh \
  --require-natural-voice --out output/ai_trends_2026.mp4
```

也可以完全不用本脚本：自己录或用任意 TTS 逐句导出，按 `cover.wav`、
`thesis.wav` … 命名放进目录即可（manifest.json 可选）。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import wave

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from code2video.audio import SR  # noqa: E402
from code2video.spec import load_spec  # noqa: E402
from code2video.voice import (EdgeTTSBackend, PiperBackend,  # noqa: E402
                              SegmentsDirBackend, SherpaOnnxBackend,
                              VoiceConfig, NeuralVoiceUnavailable)

BACKENDS = {"edge": EdgeTTSBackend, "sherpa": SherpaOnnxBackend,
            "piper": PiperBackend}


def write_wav(path: str, x: np.ndarray) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    p = (np.clip(x, -1, 1) * 32767).astype("<i2")
    with wave.open(path, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(SR)
        f.writeframes(p.tobytes())


def main() -> int:
    ap = argparse.ArgumentParser(description="逐句生成真人级旁白音频目录")
    ap.add_argument("--spec", required=True)
    ap.add_argument("--backend", choices=list(BACKENDS), default="edge")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--voice", default="zh-CN-XiaoxiaoNeural",
                    help="edge-tts 音色；中文推荐 zh-CN-XiaoxiaoNeural（女）/ "
                         "zh-CN-YunxiNeural（男）/ zh-CN-YunjianNeural")
    ap.add_argument("--style", default=None,
                    help="Edge express-as 风格，如 narration-relaxed / newscast / "
                         "documentary / calm；留空用默认朗读")
    ap.add_argument("--voice-role", default=None,
                    help="Edge express-as role（可选）")
    ap.add_argument("--rate", type=float, default=1.0)
    ap.add_argument("--spec-style", action="store_true",
                    help="忽略 --style，改用 spec meta 里的 voice_style / voice_role")
    ap.add_argument("--skip-existing", action="store_true",
                    help="跳过已有音频，只补缺失段；网络抖动后重跑不必全量重合成")
    ap.add_argument("--roles", action="store_true",
                    help="按 spec meta 的 voice_roles 给每个 speaker 用不同音色/风格")
    ap.add_argument("--dry-run", action="store_true",
                    help="只列出将生成的句子，不调用 TTS，便于离线检查")
    args = ap.parse_args()

    spec = load_spec(args.spec)
    backend = BACKENDS[args.backend]()
    if not backend.available() and not args.dry_run:
        raise NeuralVoiceUnavailable(
            f"{backend.name} 不可用。检查依赖、模型路径或服务连通性；"
            f"用 --dry-run 可先查看句子清单。")
    voice = spec["meta"].get("voice_id", args.voice) if args.spec_style else args.voice
    style = (spec["meta"].get("voice_style", "narration") if args.spec_style
             else args.style)
    role = (spec["meta"].get("voice_role", "") if args.spec_style
            else (args.voice_role or ""))
    cfg = VoiceConfig(backend=args.backend, voice=voice, rate=args.rate,
                      style=style or "narration", voice_role=role)
    roles = spec["meta"].get("voice_roles", {}) or {}
    if args.roles and roles:
        from code2video.voice import auto_assign_edge_voices
        roles, info = auto_assign_edge_voices(roles, voice)

    jobs = [s for s in spec["scenes"] if str(s.get("narration", "")).strip()]
    manifest = {"format": "code2video.voice-segments/1", "backend": backend.name,
                "voice": voice, "style": style, "voice_role": role,
                "roles": roles if args.roles else {},
                "rate": args.rate, "sample_rate": SR, "segments": []}
    done = 0
    for s in jobs:
        text = s["narration"].strip()
        cfg.scene_id = s["id"]
        rel = s["id"] + ".wav"
        r = roles.get(s.get("speaker", ""), {}) if args.roles else {}
        cur_voice = r.get("voice", voice)
        cur_style = r.get("style", style)
        cur_role = r.get("voice_role", role)
        cfg.voice, cfg.style, cfg.voice_role = cur_voice, cur_style or "narration", cur_role
        manifest["segments"].append({"scene_id": s["id"], "text": text, "file": rel,
                                     "speaker": s.get("speaker", ""),
                                     "voice": cur_voice, "style": cur_style})
        if args.dry_run:
            print(f"  {s['id']:<20} {len(text):>3} 字  -> {rel}  [{cur_voice}]")
            continue
        if args.skip_existing and os.path.isfile(os.path.join(args.out_dir, rel)):
            print(f"[skip] {rel} 已存在")
            continue
        wav, meta = backend.synth_with_meta(text, cfg)
        write_wav(os.path.join(args.out_dir, rel), wav)
        if meta.get("word_boundary"):
            manifest["segments"][-1]["boundary_count"] = len(meta["word_boundary"])
            with open(os.path.join(args.out_dir, s["id"] + ".words.json"),
                      "w", encoding="utf-8") as f:
                json.dump({"word_boundary": meta["word_boundary"],
                           "voice": cur_voice, "style": cur_style,
                           "backend": backend.name}, f, ensure_ascii=False)
        done += 1
        print(f"[ok] {rel}  {len(wav)/SR:.2f}s  "
              f"词边界 {len(meta.get('word_boundary', []))}  "
              f"[{cur_voice}] {text[:32]}")

    if not args.dry_run:
        with open(os.path.join(args.out_dir, "manifest.json"), "w",
                  encoding="utf-8") as f:
            json.dump(manifest, f, ensure_ascii=False, indent=2)
        check = SegmentsDirBackend(args.out_dir)
        print(f"[ok] 新生成 {done} 段 / 共 {len(jobs)} 段 -> "
              f"{os.path.abspath(args.out_dir)} "
              f"(backend={backend.name}, available={check.available()})")
    else:
        print(f"[dry-run] {len(jobs)} 段，未调用 TTS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
