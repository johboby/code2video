"""编程式编排 API：把视频当成可组合、可复用、可版本控制的 Python 程序。

    from code2video.orchestrate import Composition

    intro = Composition().title("开场", subtitle="...").text("第一件事")
    video = (Composition("季度汇报", theme="midnight", bpm=104)
             .include(intro)
             .chart(labels=["Q1","Q2"], values=[12,28], caption="增长")
             .recap(points=["结论一", "结论二"]))
    video.render("report.mp4")

片段（Composition）可复用到任意视频；`each` 批量展开；
`define_scene` 注册自定义画面类型；`from_brief` 接入需求简写。
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterable

from .brief import _speech_seconds, expand_brief, load_brief, make_narration
from .encoder import render_video, save_report
from .planner import build_storyboard
from .plugins import load_plugins as _load_plugins
from .plugins import register_scene, scene
from .spec import validate_spec
from .themes import get_theme
from .verify import verify as _verify
from .voice import VoiceConfig

define_scene = scene
load_plugins = _load_plugins

DEFAULT_CAPTIONS = {
    "title": "开场", "code": "逐行解读核心实现", "terminal": "本地真实执行结果",
    "chart": "数据对比", "flow": "整体流程", "compare": "前后对比",
    "text": "核心观点", "metric": "关键指标", "image": "素材展示",
    "recap": "要点回顾",
}


class Composition:
    """一串镜头 + 全局配置；本身也是一个可复用的片段。"""

    def __init__(self, title: str = "", subtitle: str = "", *, theme: str = "midnight",
                 fps: int = 30, width: int = 1280, height: int = 720,
                 bpm: float = 104, music: str = "lofi", voice: bool = True,
                 **meta):
        self._title = title
        self._subtitle = subtitle
        self._meta = {
            "title": title, "subtitle": subtitle, "theme": theme, "fps": fps,
            "width": width, "height": height, "bpm": bpm, "audio_style": music,
            "voice": voice, **meta,
        }
        self._sources: dict = {}
        self._scenes: list[dict] = []
        self._seq = 0

    # ------------------------------------------------------------ 编排原语
    def add(self, typ: str, *, caption: str = "", narration: str | None = None,
            duration: float | None = None, transition: str | None = None,
            id: str | None = None, speaker: str = "", **props) -> "Composition":
        cap = caption.strip() or DEFAULT_CAPTIONS.get(typ, "画面")
        nar = make_narration(cap) if narration is None else narration
        # 不显式给时长时，按旁白长度自动定时长，避免「画面很长、话很少」
        if duration is None:
            cfg = VoiceConfig(f0=float(self._meta.get("voice_f0", 132.0)),
                              rate=float(self._meta.get("voice_rate", 1.0)))
            duration = max(1.8, min(8.0, _speech_seconds(nar, cfg) + 0.38)) if nar else 3.0
        elif nar:
            cfg = VoiceConfig(f0=float(self._meta.get("voice_f0", 132.0)),
                              rate=float(self._meta.get("voice_rate", 1.0)))
            duration = max(duration, min(9.0, _speech_seconds(nar, cfg) + 0.32))
        self._seq += 1
        self._scenes.append({
            "id": id or f"s{self._seq:02d}",
            "type": typ,
            "duration": duration,
            "transition_in": transition or self._meta.get("transition", "fade"),
            "caption": cap,
            "narration": nar,
            "speaker": speaker,
            "props": props,
        })
        return self

    def source(self, key: str, path: str, *, language=None, execute=True) -> "Composition":
        self._sources[key] = {"path": os.path.abspath(path), "language": language,
                             "execute": execute}
        return self

    def role(self, name: str, *, f0: float | None = None, rate: float | None = None,
             pitch: float | None = None, style: str | None = None,
             voice: str | None = None, label: str = "") -> "Composition":
        """定义一个可复用的说话人音色；场景用 `speaker=name` 引用。"""
        r = self._meta.setdefault("voice_roles", {})
        d = dict(r.get(name, {}))
        for k, v in (("f0", f0), ("rate", rate), ("pitch", pitch),
                     ("style", style), ("voice", voice), ("label", label)):
            if v is not None and v != "":
                d[k] = v
        r[name] = d
        return self

    def include(self, other: "Composition", *, prefix: str = "") -> "Composition":
        """复用另一个片段的镜头（不改原片段），并合并其源码引用。"""
        for k, v in other._sources.items():
            self._sources.setdefault(k, v)
        for s in other._scenes:
            self._seq += 1
            d = dict(s)
            d["props"] = dict(s["props"])
            d["id"] = f"{prefix}s{self._seq:02d}"
            self._scenes.append(d)
        return self

    def each(self, items: Iterable, factory) -> "Composition":
        """对一组数据批量展开镜头：factory(item, index) -> (type, kwargs) 或 None。"""
        for i, item in enumerate(items):
            r = factory(item, i)
            if r:
                typ, kw = r
                self.add(typ, **kw)
        return self

    def repeat(self, segment: "Composition", times: int, prefix: str = "r") -> "Composition":
        for i in range(times):
            self.include(segment, prefix=f"{prefix}{i}_")
        return self

    # ------------------------------------------------------------ 便捷方法
    def title(self, text: str, *, subtitle: str = "", kicker: str = "VIDEO AS CODE",
              badge: str = "", **kw):
        return self.add("title", caption=text, title=text, subtitle=subtitle,
                        kicker=kicker, badge=badge, **kw)

    def text(self, headline: str, *, sub: str = "", typing: bool = True, **kw):
        return self.add("text", caption=headline, headline=headline, sub=sub,
                        typing=typing, **kw)

    def code(self, source: str = "main", *, mode: str = "typing",
             frames_per_line: int = 10, **kw):
        return self.add("code", source=source, mode=mode,
                        auto_frames=True, frames_per_line=frames_per_line, **kw)

    def terminal(self, source: str = "main", **kw):
        return self.add("terminal", source=source, **kw)

    def chart(self, *, labels, values, kind: str = "bar", **kw):
        return self.add("chart", kind=kind, labels=labels, values=values, **kw)

    def flow(self, *, nodes, edges=None, **kw):
        e = edges if edges is not None else [[i, i + 1] for i in range(len(nodes) - 1)]
        return self.add("flow", nodes=nodes, edges=e, **kw)

    def compare(self, *, left, right, **kw):
        return self.add("compare", left=left, right=right, **kw)

    def metric(self, *, metrics, heading: str = "关键指标", note: str = "", **kw):
        return self.add("metric", metrics=metrics, heading=heading, note=note, **kw)

    def image(self, path: str, *, kenburns: bool = True, label: str = "", **kw):
        return self.add("image", path=os.path.abspath(path), kenburns=kenburns,
                        label=label, **kw)

    def recap(self, *, points, heading: str = "TAKEAWAYS", note: str = "", **kw):
        return self.add("recap", heading=heading, title=self._title,
                        points=list(points), note=note, **kw)

    # ------------------------------------------------------------ 输出
    def spec(self) -> dict:
        return validate_spec({
            "meta": dict(self._meta),
            "sources": {k: dict(v) for k, v in self._sources.items()},
            "scenes": [dict(s, props=dict(s["props"])) for s in self._scenes],
        })

    def save(self, path: str) -> str:
        os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.spec(), f, ensure_ascii=False, indent=2)
        return os.path.abspath(path)

    def storyboard(self):
        s = self.spec()
        return build_storyboard(s, get_theme(s["meta"]["theme"]))

    def render(self, out: str, *, workers: int = 4, crf: int = 20,
               cache_dir: str | None = None, report: str | None = None,
               preset: str = "veryfast", **kw) -> dict:
        s = self.spec()
        sb = self.storyboard()
        cfg = VoiceConfig(
            backend=s["meta"].get("voice_backend", "auto") if s["meta"].get("voice", True) else "none",
            voice=s["meta"].get("voice_id", "zh-CN-YunxiNeural"),
            f0=float(s["meta"].get("voice_f0", 132.0)),
            rate=float(s["meta"].get("voice_rate", 1.0)),
            style=s["meta"].get("voice_style", "narration"),
        )
        rep = render_video(sb, out, workers=workers, crf=crf,
                           cache_dir=cache_dir, preset=preset, voice_cfg=cfg, **kw)
        if report:
            save_report(rep, report)
        return rep

    def verify(self, mp4: str, report: str | None = None) -> dict:
        return _verify(mp4, report or (os.path.splitext(mp4)[0] + "_report.json"))

    @classmethod
    def from_spec(cls, path: str) -> "Composition":
        s = json.load(open(path, encoding="utf-8"))
        base = os.path.dirname(os.path.abspath(path))
        c = cls()
        c._meta = validate_spec({"meta": dict(s.get("meta", {})),
                                 "scenes": [{"type": "text"}]})["meta"]
        c._title, c._subtitle = c._meta["title"], c._meta["subtitle"]
        for k, v in s.get("sources", {}).items():
            p = v.get("path", "")
            if p and not os.path.isabs(p):
                p = os.path.join(base, p)
            c._sources[k] = dict(v, path=p)
        c._scenes = [dict(x, props=dict(x.get("props", {})))
                     for x in s.get("scenes", [])]
        c._seq = len(c._scenes)
        return c

    @classmethod
    def from_brief(cls, path: str) -> "Composition":
        b = load_brief(path)
        spec, _ = expand_brief(b)
        c = cls()
        c._meta = dict(spec["meta"])
        c._title, c._subtitle = c._meta["title"], c._meta["subtitle"]
        c._sources = spec.get("sources", {})
        c._scenes = []
        for s in spec["scenes"]:
            d = dict(s)
            d["duration"] = d["frames"] / c._meta["fps"]
            d.pop("frames", None)
            c._scenes.append(d)
        c._seq = len(c._scenes)
        return c

    def __len__(self): return len(self._scenes)
    def __repr__(self):
        return f"<Composition {self._title!r} scenes={len(self)} meta={self._meta['theme']}>"
