from __future__ import annotations

import copy
import os
import subprocess
import sys
from dataclasses import dataclass, field

from .highlighter import highlight_lines
from .spec import resolve_asset, scene_frames
from .themes import Theme


@dataclass
class Scene:
    id: str
    type: str
    start: int
    frames: int
    props: dict = field(default_factory=dict)
    transition_in: str = "fade"
    transition_frames: int = 12
    caption: str = ""
    narration: str = ""
    speaker: str = ""

    @property
    def end(self) -> int:
        return self.start + self.frames


@dataclass
class Storyboard:
    """确定性的分镜描述：渲染器只依赖 (frame_index, storyboard)。"""

    meta: dict
    scenes: list
    sources: dict
    theme: Theme
    width: int
    height: int
    fps: int
    bpm: float
    audio_enabled: bool
    audio_style: str
    burn_captions: bool
    safe_margin: float
    transition_frames: int
    line_height: int
    font_size: int
    frames_per_line: int
    fade_frames: int
    typo_unit: int = 720
    caption_reserve: float = 0.095
    # 出片输入 spec 的深拷贝，仅供报告快照/无损反推；不参与逐帧渲染
    source_spec: dict | None = None

    @property
    def total_frames(self) -> int:
        return self.scenes[-1].end if self.scenes else 0

    def fs(self, ratio: float) -> int:
        """画幅无关的排版尺度：字号与短边成比例，横屏时与旧版 height*ratio 完全一致。

        竖屏若不这样处理，height 变长会让字号按长边放大、横向却更窄，
        标题与字幕会立刻挤爆。
        """
        return max(8, int(self.typo_unit * ratio))

    @property
    def is_portrait(self) -> bool:
        return self.height > self.width

    @property
    def caption_y(self) -> float:
        """字幕基线：按画幅预留底部安全区，避开短视频平台的 UI 遮挡。"""
        return self.height * (1.0 - max(0.095, self.caption_reserve))


def run_code(path: str, timeout: float = 6.0) -> tuple[list[str], str]:
    """真实执行被讲解的代码，把 stdout 变成视频里的「运行结果」镜头。"""
    try:
        proc = subprocess.run(
            [sys.executable, os.path.basename(path)],
            cwd=os.path.dirname(os.path.abspath(path)) or ".",
            capture_output=True, text=True, timeout=timeout,
        )
        text = proc.stdout or ""
        if not text.strip() and proc.stderr.strip():
            text = "[stderr] " + proc.stderr.strip().splitlines()[0]
        lines = [ln.rstrip()[:72] for ln in text.strip().splitlines()]
        return lines[:14], "ok" if proc.returncode == 0 else f"exit={proc.returncode}"
    except subprocess.TimeoutExpired:
        return ["(执行超时，已跳过运行镜头)"], "timeout"
    except Exception as exc:  # noqa: BLE001
        return [f"(执行失败: {type(exc).__name__})"], "error"


def auto_points(code: str, output_lines: list[str]) -> list[str]:
    src_lines = code.splitlines()
    defs = [ln.strip().split("(")[0].replace("def ", "")
            for ln in src_lines if ln.strip().startswith("def ")]
    imports = [ln.strip() for ln in src_lines if ln.strip().startswith(("import ", "from "))]
    points = [f"共 {len(src_lines)} 行源码，{len(defs)} 个函数定义"]
    if defs:
        points.append("核心函数：" + "、".join(defs[:3]))
    if imports:
        points.append("依赖：" + imports[0][:52])
    points.append("代码已在本地真实执行，输出见上一镜头" if output_lines else "逐行聚焦 + 打字机式呈现")
    return points[:4]


def build_sources(spec: dict, theme: Theme) -> dict:
    base = spec.get("_base_dir", os.getcwd())
    out = {}
    for key, cfg in spec.get("sources", {}).items():
        path = resolve_asset(base, cfg.get("path", ""))
        inline = cfg.get("inline_raw")
        if isinstance(inline, list) and inline:
            # 出片输入快照自包含：源码正文随报告带走，不依赖原素材文件仍在原处
            code = "\n".join(str(x) for x in inline)
            lines, lang = highlight_lines(code, os.path.basename(path), theme,
                                          cfg.get("language"))
            out[key] = {
                "lines": lines, "raw": code.splitlines(),
                "filename": cfg.get("filename") or os.path.basename(path),
                "language": cfg.get("language") or lang,
                "output_lines": list(cfg.get("inline_output") or []),
                "status": "inline", "path": path, "code": code,
            }
            continue
        if not os.path.isfile(path):
            out[key] = {"lines": [], "raw": [], "filename": os.path.basename(path),
                        "language": "unknown", "output_lines": [], "status": "missing", "path": path}
            continue
        with open(path, encoding="utf-8") as f:
            code = f.read()
        lines, lang = highlight_lines(code, path, theme, cfg.get("language"))
        output, status = run_code(path) if cfg.get("execute", True) else ([], "skipped")
        out[key] = {
            "lines": lines, "raw": code.splitlines(),
            "filename": os.path.basename(path), "language": lang,
            "output_lines": output, "status": status, "path": path,
            "code": code,
        }
    return out


def build_storyboard(spec: dict, theme: Theme) -> Storyboard:
    meta = spec["meta"]
    fps = int(meta["fps"])
    width, height = int(meta["width"]), int(meta["height"])
    sources = build_sources(spec, theme)
    typo_unit = min(width, height)
    scale = typo_unit / 540.0
    trans_frames = max(1, int(float(meta["transition_sec"]) * fps))

    scenes, cursor = [], 0
    for s in spec["scenes"]:
        frames = scene_frames(s, fps)
        props = dict(s["props"])
        if props.get("path"):
            props["path"] = resolve_asset(spec.get("_base_dir", os.getcwd()), props["path"])
        if s["type"] == "code" and props.get("auto_frames"):
            src = sources.get(props.get("source", "main"), {})
            fpl = max(3, int(props.get("frames_per_line", 14)))
            frames = max(48, len(src.get("lines", [])) * fpl + 30)
        if s["type"] == "recap" and not props.get("points"):
            src = sources.get("main", {})
            props["points"] = auto_points(src.get("code", ""), src.get("output_lines", []))
        scenes.append(Scene(
            id=s["id"], type=s["type"], start=cursor, frames=frames,
            props=props, transition_in=s["transition_in"],
            transition_frames=0 if cursor == 0 else min(trans_frames, frames // 2),
            caption=s.get("caption", ""),
            narration=s.get("narration", ""),
            speaker=s.get("speaker", ""),
        ))
        cursor += frames

    return Storyboard(
        meta=meta, scenes=scenes, sources=sources, theme=theme,
        width=width, height=height, fps=fps,
        bpm=float(meta["bpm"]), audio_enabled=bool(meta["audio"]),
        audio_style=meta["audio_style"], burn_captions=bool(meta["burn_captions"]),
        safe_margin=float(meta["safe_margin"]), transition_frames=trans_frames,
        line_height=max(16, int(22 * scale)), font_size=max(11, int(15 * scale)),
        frames_per_line=14, fade_frames=max(4, int(fps * 0.28)),
        typo_unit=typo_unit, caption_reserve=float(meta.get("caption_reserve", 0.095)),
        source_spec=copy.deepcopy({k: v for k, v in spec.items()
                                   if not k.startswith("_")}),
    )


def storyboard_summary(sb: Storyboard) -> list[dict]:
    return [
        {
            "id": s.id, "type": s.type,
            "start_frame": s.start, "end_frame": s.end,
            "start_sec": round(s.start / sb.fps, 2),
            "end_sec": round(s.end / sb.fps, 2),
            "transition_in": s.transition_in,
            "transition_frames": s.transition_frames,
            "caption": s.caption,
            "speaker": s.speaker,
        }
        for s in sb.scenes
    ]
