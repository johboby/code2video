from __future__ import annotations

import json
import os

SCENE_TYPES = (
    "title", "code", "terminal", "chart", "flow",
    "compare", "text", "recap", "image", "metric",
)
TRANSITIONS = ("none", "fade", "slide_left", "slide_up", "wipe", "dissolve", "zoom")
AUDIO_STYLES = ("lofi", "pulse", "ambient", "none")

# 画幅预设：(宽, 高, 字幕基线距底部比例, 额外横向安全边距)
# 16:9 的 0.095 对应旧版字幕 y=height*0.905，保证横屏逐像素不变
ASPECT_PRESETS = {
    "16:9": (1280, 720, 0.095, 0.075),
    "9:16": (720, 1280, 0.135, 0.090),
    "1:1": (1080, 1080, 0.115, 0.085),
    "4:5": (864, 1080, 0.125, 0.085),
    "4:3": (960, 720, 0.095, 0.075),
}


def aspect_meta(name: str) -> dict:
    """画幅预设 -> meta 覆盖项（仅填未显式给出的画幅/安全区字段）。"""
    if name not in ASPECT_PRESETS:
        raise ValueError(f"未知画幅 {name!r}，可用: {list(ASPECT_PRESETS)}")
    w, h, reserve, margin = ASPECT_PRESETS[name]
    return {"aspect": name, "width": w, "height": h,
            "caption_reserve": reserve, "safe_margin": margin}


def scene_types() -> tuple:
    from .plugins import scene_types as _st
    return _st(SCENE_TYPES)


def load_spec(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        spec = json.load(f)
    spec["_base_dir"] = os.path.dirname(os.path.abspath(path))
    return validate_spec(spec)


def _EDGE_STYLE_KEYS() -> set:
    """神经音色可用风格；延迟导入避免与 voice 模块的静态依赖。"""
    from .voice import EDGE_STYLE_MAP
    return set(EDGE_STYLE_MAP)


def validate_spec(spec: dict) -> dict:
    meta = spec.setdefault("meta", {})
    meta.setdefault("title", "Video as Code")
    meta.setdefault("subtitle", "本地确定性渲染")
    meta.setdefault("theme", "midnight")
    meta.setdefault("width", 1280)
    meta.setdefault("height", 720)
    meta.setdefault("fps", 30)
    meta.setdefault("bpm", 100)
    meta.setdefault("audio", True)
    meta.setdefault("audio_style", "lofi")
    meta.setdefault("voice", True)
    meta.setdefault("voice_backend", "auto")
    meta.setdefault("voice_id", "zh-CN-YunxiNeural")
    meta.setdefault("voice_f0", 132.0)
    meta.setdefault("voice_rate", 1.0)
    meta.setdefault("voice_style", "narration")
    meta.setdefault("voice_role", "")
    meta.setdefault("voice_volume", 1.0)
    meta.setdefault("auto_voice_roles", True)
    meta.setdefault("require_neural", False)
    meta.setdefault("voice_roles", {})
    meta.setdefault("duck_db", -9.0)
    meta.setdefault("target_lufs", -16.0)
    meta.setdefault("burn_captions", True)
    meta.setdefault("karaoke", False)
    meta.setdefault("transition", "fade")
    meta.setdefault("transition_sec", 0.45)
    aspect = (meta.pop("aspect", None) or meta.pop("aspect_label", None)
              or spec.pop("aspect", None))
    if aspect:
        am = aspect_meta(aspect)
        # 显式写了 width/height 时以用户为准，只借用预留与安全区
        w_explicit = "width" in meta and meta["width"] != 1280
        h_explicit = "height" in meta and meta["height"] != 720
        if not w_explicit:
            meta["width"] = am["width"]
        if not h_explicit:
            meta["height"] = am["height"]
        meta.setdefault("caption_reserve", am["caption_reserve"])
        meta.setdefault("safe_margin", am["safe_margin"])
        meta["aspect_label"] = aspect
    meta.setdefault("caption_reserve", 0.095)
    meta.setdefault("safe_margin", 0.075)
    meta["width"] = int(meta["width"]) // 2 * 2
    meta["height"] = int(meta["height"]) // 2 * 2
    if not (320 <= meta["width"] <= 4096 and 180 <= meta["height"] <= 4096):
        raise ValueError(f"画幅 {meta['width']}x{meta['height']} 超出 [320..4096]")
    if meta["width"] % 2 or meta["height"] % 2:
        raise ValueError("宽高必须是偶数（H.264 yuv420p 要求）")

    spec.setdefault("sources", {})
    scenes = spec.get("scenes")
    if not isinstance(scenes, list) or not scenes:
        raise ValueError("spec.scenes 必须是非空数组")

    seen = set()
    for i, s in enumerate(scenes):
        s.setdefault("id", f"scene_{i:02d}")
        if s["id"] in seen:
            raise ValueError(f"场景 id 重复: {s['id']}")
        seen.add(s["id"])
        types = scene_types()
        if s.get("type") not in types:
            raise ValueError(f"场景 {s['id']} 的 type={s.get('type')!r} 不在 {types}")
        if "duration" not in s and "frames" not in s:
            s["duration"] = 3.0
        s.setdefault("props", {})
        s.setdefault("transition_in", meta["transition"])
        if s["transition_in"] not in TRANSITIONS:
            raise ValueError(f"场景 {s['id']} 转场 {s['transition_in']} 不支持")
        s.setdefault("caption", "")
        s.setdefault("narration", "")
        s.setdefault("speaker", "")
    roles = meta["voice_roles"]
    if not isinstance(roles, dict):
        raise ValueError("meta.voice_roles 必须是 {角色名: {f0, rate, style, pitch}} 字典")
    neural_mode = meta.get("voice_backend") in ("edge", "neural", "sherpa", "piper", "segments")
    allowed_styles = (set(_EDGE_STYLE_KEYS()) if neural_mode
                      else {"narration", "calm", "bright"})
    for name, r in roles.items():
        if not isinstance(r, dict):
            raise ValueError(f"voice_roles[{name!r}] 必须是字典")
        role_keys = ("f0", "rate", "pitch", "style", "voice", "label", "voice_role", "volume")
        for k in r:
            if k not in role_keys:
                raise ValueError(f"voice_roles[{name!r}] 含不支持的字段 {k!r}")
        if r.get("style") and r["style"] not in allowed_styles:
            raise ValueError(
                f"voice_roles[{name!r}].style 不支持 {r['style']!r}；"
                f"本地合成用 narration/calm/bright，Edge 神经音色还可用 "
                f"{', '.join(sorted(_EDGE_STYLE_KEYS() - {'narration', 'calm', 'bright'}))}")
    if meta["audio_style"] not in AUDIO_STYLES:
        raise ValueError(f"audio_style 必须是 {AUDIO_STYLES}")
    return spec


def template_spec(base_dir: str = ".") -> dict:
    """覆盖全部 10 种场景与 7 种转场的复杂示例分镜。"""
    spec = {
        "_base_dir": os.path.abspath(base_dir),
        "meta": {
            "title": "Video as Code 引擎升级",
            "subtitle": "声明式分镜 · 程序化配乐 · 确定性渲染",
            "theme": "midnight", "width": 1280, "height": 720, "fps": 30,
            "bpm": 104, "audio": True, "audio_style": "lofi",
            "burn_captions": True, "transition": "fade", "transition_sec": 0.45,
        },
        "sources": {
            "main": {"path": "examples/demo.py", "language": "python", "execute": True},
        },
        "scenes": [
            {"id": "cover", "type": "title", "duration": 2.6, "transition_in": "none",
             "caption": "Video as Code：把视频写成可执行程序",
             "props": {"title": "Video as Code", "subtitle": "声明式分镜 · 程序化配乐 · 确定性渲染",
                       "kicker": "ENGINE v0.3  /  CODE -> MP4",
                       "badge": "10 SCENES  ·  7 TRANSITIONS  ·  BPM-SYNCED AUDIO"}},
            {"id": "thesis", "type": "text", "duration": 2.4, "transition_in": "zoom",
             "caption": "画面是时间的确定性函数，而不是录屏",
             "props": {"headline": "每一帧都是纯函数的输出", "typing": True,
                       "sub": "frame = f(index, storyboard)"}},
            {"id": "walk", "type": "code", "transition_in": "dissolve",
             "caption": "逐行聚焦、语法高亮与行级标注",
             "props": {"source": "main", "mode": "typing", "auto_frames": True,
                       "frames_per_line": 10, "highlight_lines": [3, 4],
                       "callouts": [{"line": 3, "text": "循环生成下一项"},
                                    {"line": 10, "text": "把结果打印到终端"}]}},
            {"id": "run", "type": "terminal", "duration": 3.0, "transition_in": "wipe",
             "caption": "代码被真实执行，输出逐行打字机呈现",
             "props": {"source": "main", "heading": "运行结果 · subprocess 捕获"}},
            {"id": "diff", "type": "compare", "duration": 3.4, "transition_in": "slide_left",
             "caption": "前后对比镜头：把变更一眼讲清楚",
             "props": {"heading": "重构前后对比", "note": "红=移除  绿=新增",
                       "left": {"title": "BEFORE", "badge": "手写循环",
                                "lines": ["result = []", "a, b = 0, 1", "for i in range(n):",
                                          "    result.append(a)", "    a, b = b, a+b", "-return result"]},
                       "right": {"title": "AFTER", "badge": "声明式生成",
                                 "lines": ["+def fib(n):", "+    seq = [0, 1]",
                                           "+    while len(seq) < n:",
                                           "+        seq.append(sum(seq[-2:]))",
                                           "+    return seq[:n]", "+print(fib(10))"]}}},
            {"id": "chart", "type": "chart", "duration": 3.4, "transition_in": "fade",
             "caption": "数据镜头：柱状数值按缓动曲线增长",
             "props": {"heading": "渲染吞吐对比", "kind": "bar",
                       "labels": ["串行", "2进程", "4进程", "6进程"],
                       "values": [50.5, 58.0, 63.6, 67.2], "unit": "frames / second",
                       "note": "多进程并行渲染 + 有序重排 + 静态帧复用"}},
            {"id": "flow", "type": "flow", "duration": 3.4, "transition_in": "slide_up",
             "caption": "流水线：从源码到 MP4 的六个阶段",
             "props": {"heading": "渲染流水线", "cols": 3, "note": "节点按节拍依次入场",
                       "nodes": [{"label": "Spec", "tag": "DSL"},
                                 {"label": "Planner", "tag": "分镜"},
                                 {"label": "Highlight", "tag": "Pygments"},
                                 {"label": "Renderer", "tag": "Pillow"},
                                 {"label": "Encoder", "tag": "FFmpeg"},
                                 {"label": "MP4 + SRT", "tag": "交付"}],
                       "edges": [[0, 1], [1, 2], [2, 3], [3, 4], [4, 5]]}},
            {"id": "metrics", "type": "metric", "duration": 3.0, "transition_in": "dissolve",
             "caption": "关键指标：全部由本地渲染实测得出",
             "props": {"heading": "本地实测", "note": "同一输入，逐像素一致",
                       "metrics": [
                           {"label": "场景类型", "value": 10, "suffix": " 种"},
                           {"label": "转场", "value": 7, "suffix": " 种"},
                           {"label": "确定性", "value": 100, "suffix": " %"},
                       ]}},
            {"id": "poster", "type": "image", "duration": 2.6, "transition_in": "zoom",
             "caption": "本地素材也能做 Ken Burns 镜头运动",
             "props": {"path": "assets/cover.png", "label": "本地图片 · 缩放平移 · 无需浏览器",
                       "kenburns": True}},
            {"id": "outro", "type": "recap", "duration": 3.0, "transition_in": "fade",
             "caption": "工程可版本控制、可批量、可复现",
             "props": {"heading": "本次升级", "title": "Video as Code v0.3",
                       "points": ["声明式分镜 DSL，10 种场景自由编排",
                                  "7 种确定性转场，含溶解与缩放",
                                  "BPM 对齐的程序化配乐与节拍动画",
                                  "SRT 字幕、场景级缓存与可审计报告"]}},
        ],
    }
    # 口语化旁白：短句、有停顿、带语气词，避免书面长句造成的机械朗读感
    narrations = {
        "cover": "代码，也能拍出视频。",
        "thesis": "每一帧，都是函数。",
        "walk": "先看这段实现。逐行聚焦，重点的地方会高亮出来。",
        "run": "代码真的跑过，输出就在这里。",
        "diff": "重构前后，变化一眼看清。",
        "chart": "并行更快，四进程约六十四帧。",
        "flow": "从分镜到成片，一共六个阶段。",
        "metrics": "十种场景，七种转场。",
        "poster": "素材也能动起来。",
        "outro": "可版本控制，可批量，可复现。",
    }
    for s in spec["scenes"]:
        s["narration"] = narrations.get(s["id"], s.get("caption", ""))
    return validate_spec(spec)


def scene_frames(s: dict, fps: int) -> int:
    return max(1, int(s.get("frames", round(float(s.get("duration", 3.0)) * fps))))


def resolve(base_dir: str, path: str) -> str:
    return path if os.path.isabs(path) else os.path.join(base_dir, path)


def resolve_asset(base_dir: str, path: str) -> str:
    """相对 spec 目录解析；找不到时回退到当前工作目录，保证模板可移植。"""
    if not path:
        return path
    # 第三候选是工程根：spec 内素材可能相对工程根书写，不能依赖调用方 cwd
    pkg_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    candidates = [resolve(base_dir, path), resolve(os.getcwd(), path),
                  resolve(pkg_root, path)]
    candidates = list(dict.fromkeys(candidates))
    for c in candidates:
        if os.path.isfile(c):
            return os.path.abspath(c)
    return os.path.abspath(candidates[0])


def default_spec(
    code_paths: list[str],
    *,
    title: str = "代码讲解",
    subtitle: str = "Video as Code · 本地确定性渲染",
    points: list | None = None,
    execute: bool = True,
    language: str | None = None,
    theme: str = "midnight",
    width: int = 960,
    height: int = 540,
    fps: int = 24,
    frames_per_line: int = 14,
    audio: bool = False,
) -> dict:
    """把旧的 --code 用法转成声明式 spec，保证向后兼容。"""
    main = os.path.abspath(code_paths[0])
    sources = {"main": {"path": main, "language": language, "execute": execute}}
    scenes = [
        {"id": "cover", "type": "title", "duration": 2.0,
         "transition_in": "none", "caption": title,
         "props": {"title": title, "subtitle": subtitle, "kicker": "CODE -> VIDEO"}},
        {"id": "walkthrough", "type": "code", "transition_in": "fade",
         "caption": "逐行解读核心实现",
         "props": {"source": "main", "mode": "typing",
                   "frames_per_line": frames_per_line, "auto_frames": True}},
    ]
    if execute:
        scenes.append({"id": "run", "type": "terminal", "duration": 3.25,
                       "transition_in": "wipe", "caption": "本地真实执行结果",
                       "props": {"source": "main"}})
    scenes.append(
        {"id": "summary", "type": "recap", "duration": 2.75, "transition_in": "slide_left",
         "caption": "要点回顾", "props": {"title": title, "points": points or []}},
    )
    return validate_spec({
        "_base_dir": os.getcwd(),
        "meta": {"title": title, "subtitle": subtitle, "theme": theme,
                 "width": width, "height": height, "fps": fps,
                 "audio": audio, "audio_style": "lofi"},
        "sources": sources,
        "scenes": scenes,
    })
