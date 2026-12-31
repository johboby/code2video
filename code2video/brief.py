"""需求编排层：把用户写的一小段需求（brief）展开成完整可渲染的 spec。

三种输入方式：
  1. JSON 结构化 brief
  2. YAML 风格简写（key: value + "- " 列表）
  3. 自然语言要点文本（中文，按行/关键词解析，无需模型）

展开过程自动完成：选配方 → 生成镜头 → 分配时长 → 口语化旁白 →
按旁白长度校正镜头 → 字幕/主题/配乐/语音参数 → spec 校验。
"""

from __future__ import annotations

import json
import os
import re

from .presets import build_plan
from .spec import scene_types, validate_spec
from .voice import VoiceConfig, plan_prosody

DEFAULT_TONES = {
    "轻快": {"theme": "paper", "music": "pulse", "bpm": 112, "f0": 190.0},
    "专业": {"theme": "midnight", "music": "lofi", "bpm": 100, "f0": 132.0},
    "沉稳": {"theme": "midnight", "music": "ambient", "bpm": 88, "f0": 120.0},
    "活泼": {"theme": "paper", "music": "pulse", "bpm": 120, "f0": 205.0},
}

_BOOKISH = ("因此", "从而", "进而", "综上", "值得一提", "显著", "有效地",
            "实现了", "进行了", "本项目", "该方案", "基于", "通过")
_FILLER = ("其实", "你看", "说白了", "没错")


def parse_brief_text(text: str) -> dict:
    """从中文自然语言需求中提取结构化字段；未知行按要点处理。"""
    b: dict = {"points": [], "scenes": []}
    lines = [x.strip() for x in text.splitlines() if x.strip()]
    list_mode = None
    for line in lines:
        low = line.lower()
        if line.startswith("# ") and "title" not in b:
            b["title"] = line[2:].strip()
            continue
        m = re.match(r"^(标题|主题名|片名|副标题|时长|风格|语气|受众|配方|模板|音乐|主题|"
                     r"代码|源码|图片|素材|数据|图表|指标|流程|对比|意图|说明|节奏|"
                     r"分辨率|帧率|画幅|语速|音色|基频)\s*[:：]\s*(.+)$", line)
        if m:
            k, v = m.group(1), m.group(2).strip()
            list_mode = None
            if k in ("标题", "主题名", "片名"): b["title"] = v
            elif k == "副标题": b["subtitle"] = v
            elif k == "时长": b["duration"] = _seconds(v)
            elif k in ("风格", "语气"): b["tone"] = v
            elif k == "受众": b["audience"] = v
            elif k in ("配方", "模板"): b["recipe"] = v
            elif k == "音乐": b["music"] = v
            elif k == "主题": b["theme"] = v
            elif k in ("代码", "源码"): b["code"] = v
            elif k in ("图片", "素材"): b["images"] = [x.strip() for x in re.split(r"[,，;；]", v) if x.strip()]
            elif k in ("数据", "图表"): b["chart"] = _parse_kv(v)
            elif k == "指标": b["metrics"] = _parse_metrics(v)
            elif k == "流程": b["flow"] = _parse_flow(v)
            elif k == "对比": b["compare"] = _parse_compare(v)
            elif k in ("意图", "说明"): b["description"] = v
            elif k == "节奏": b["bpm"] = float(re.sub(r"[^0-9.]", "", v) or 100)
            elif k == "分辨率": b["resolution"] = v
            elif k == "帧率": b["fps"] = int(re.sub(r"[^0-9]", "", v) or 30)
            elif k == "语速": b["voice_rate"] = float(re.sub(r"[^0-9.]", "", v) or 1)
            elif k == "音色": b["voice_id"] = v
            elif k == "基频": b["voice_f0"] = float(re.sub(r"[^0-9.]", "", v) or 132)
            continue
        if re.match(r"^(要点|卖点|亮点|步骤|内容|变更|结论|清单)\s*[:：]?\s*$", line):
            list_mode = "points"; continue
        bullet = re.match(r"^(?:[-*•]|\d+[.、)])\s*(.+)$", line)
        if bullet:
            v = bullet.group(1).strip()
            if list_mode == "points" or list_mode is None:
                b["points"].append(v)
            continue
        if "title" not in b:
            b["title"] = line
        elif any(k in line for k in ("秒", "分钟", "教程", "讲解", "报告", "发布", "展示")) \
                and "description" not in b:
            b["description"] = line
        else:
            b["points"].append(line)
    return b


def _seconds(v: str) -> float:
    m = re.search(r"(\d+(?:\.\d+)?)\s*(秒|s|分钟|min|分)", v, re.I)
    if not m:
        return 30.0
    return float(m.group(1)) * (60 if m.group(2).lower().startswith(("分", "min")) else 1)


def _parse_kv(v: str) -> dict:
    pairs = re.findall(r"([^\s,，=:：]+)\s*[=:：]\s*(\d+(?:\.\d+)?)", v)
    if pairs:
        return {"kind": "bar", "labels": [p[0] for p in pairs],
                "values": [float(p[1]) for p in pairs]}
    return {"kind": "bar", "labels": ["A", "B"], "values": [1, 2]}


def _parse_metrics(v: str) -> list:
    out = []
    for item in re.split(r"[,，;；]", v):
        m = re.search(r"([^\d=:：,，]+)\s*[=:：]?\s*(\d+(?:\.\d+)?)\s*(%|倍|个|种|项|帧|秒|s)?", item)
        if m:
            out.append({"label": m.group(1).strip(), "value": float(m.group(2)),
                        "suffix": " " + (m.group(3) or "")})
    return out


def _parse_flow(v: str) -> dict:
    nodes = [x.strip() for x in re.split(r"[-–—>→,，;；]", v) if x.strip()]
    return {"nodes": [{"label": x} for x in nodes[:6]],
            "edges": [[i, i + 1] for i in range(len(nodes[:6]) - 1)]}


def _parse_compare(v: str) -> dict:
    parts = [x.strip() for x in re.split(r"[|｜]", v) if x.strip()]
    to_lines = lambda s: [x.strip() for x in re.split(r"[,，;；]", s) if x.strip()][:12]
    return {"left": {"title": "之前", "lines": to_lines(parts[0] if parts else "")},
            "right": {"title": "之后", "lines": to_lines(parts[1] if len(parts) > 1 else "")}}


def parse_brief_yaml(text: str) -> dict:
    """极简 YAML 子集：标量 key: value、`key:` + `- ` 列表、嵌套一层 dict。"""
    out: dict = {}
    cur_key, cur_sub = None, None
    for raw in text.splitlines():
        line = raw.rstrip()
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip())
        t = line.strip()
        m = re.match(r"^-\s+(.+)$", t)
        if m and cur_key:
            v = m.group(1).strip()
            if isinstance(out.get(cur_key), list):
                if cur_sub and isinstance(out[cur_key][-1], dict):
                    mm = re.match(r"^(\w+)\s*:\s*(.+)$", v)
                    if mm: out[cur_key][-1][mm.group(1)] = _scalar(mm.group(2))
                else:
                    out[cur_key].append(_scalar(v))
            continue
        mm = re.match(r"^([\w\u4e00-\u9fff]+)\s*:\s*(.*)$", t)
        if not mm:
            continue
        k, v = mm.group(1), mm.group(2).strip()
        if indent == 0:
            cur_key, cur_sub = k, None
            if v == "":
                out[k] = []
            elif v.startswith("[") or re.match(r"^[0-9.]+\s*[,，]\s*[0-9.]+", v):
                out[k] = _list(v)
            else:
                out[k] = _scalar(v)
        elif isinstance(out.get(cur_key), list):
            if not out[cur_key] or not isinstance(out[cur_key][-1], dict):
                out[cur_key].append({})
            mm2 = re.match(r"^(\w+)\s*:\s*(.*)$", v)
            if mm2:
                out[cur_key][-1][mm2.group(1)] = _scalar(mm2.group(2))
    return out


def _scalar(v: str):
    v = v.strip().strip('"\'')
    if v.lower() in ("true", "yes", "on"): return True
    if v.lower() in ("false", "no", "off"): return False
    try:
        return int(v) if re.fullmatch(r"-?\d+", v) else float(v)
    except ValueError:
        return v


def _list(v: str):
    v = v.strip().strip("[]")
    return [_scalar(x) for x in re.split(r"[,，]", v) if x.strip()]


_VAR = re.compile(r"\$\{([A-Za-z_][\w]*)\}")


def _substitute(o, env: dict, depth: int = 0):
    """递归替换 ${var}；变量来自 brief.vars 与顶层标量，未定义则原样保留。"""
    if depth > 12:
        return o
    if isinstance(o, str):
        prev = None
        cur = o
        for _ in range(4):
            if cur == prev:
                break
            prev = cur
            cur = _VAR.sub(lambda m: str(env.get(m.group(1), m.group(0))), cur)
        return cur
    if isinstance(o, dict):
        return {k: _substitute(v, env, depth + 1) for k, v in o.items()}
    if isinstance(o, list):
        return [_substitute(v, env, depth + 1) for v in o]
    return o


def _merge_brief(parent: dict, child: dict) -> dict:
    """浅合并，子覆盖父；`+points` 之类键表示在父列表后追加。"""
    out = {k: v for k, v in parent.items() if not k.startswith("_")}
    for k, v in child.items():
        if k.startswith("_") or k in ("extends", "vars"):
            continue
        if k.startswith("+") and isinstance(out.get(k[1:]), list) and isinstance(v, list):
            out[k[1:]] = out[k[1:]] + v
        else:
            out[k] = v
    return out


def load_brief(path: str, _seen: tuple = ()) -> dict:
    """加载需求；支持 `extends` 继承模板与 `${var}` 模板变量。

    继承链按「父 → 子」浅合并，`vars` 也逐层合并。相对素材路径始终
    以**最末级（子）需求文件**所在目录为基准，方便模板跨项目复用。
    """
    path = os.path.abspath(path)
    if path in _seen:
        raise ValueError(f"brief extends 成环: {' -> '.join(_seen + (path,))}")
    if len(_seen) >= 6:
        raise ValueError("brief extends 层级过深（上限 6）")
    text = open(path, encoding="utf-8").read()
    low = path.lower()
    if low.endswith(".json"):
        b = json.loads(text)
    elif low.endswith((".yaml", ".yml")):
        b = parse_brief_yaml(text)
    else:
        b = parse_brief_text(text)
    base = os.path.dirname(path)

    parent, env = {}, {}
    ext = b.get("extends")
    if ext:
        pp = ext if os.path.isabs(ext) else os.path.join(base, ext)
        parent = load_brief(pp, _seen + (path,))
        env.update(parent.get("vars", {}) or {})
    env.update(b.get("vars", {}) or {})
    # 顶层标量也能当变量用，例如 ${title} 出现在 subtitle 里
    merged = _merge_brief(parent, b)
    for k, v in merged.items():
        if isinstance(v, (str, int, float, bool)) and not k.startswith("_"):
            env.setdefault(k, v)
    merged = _substitute(merged, env)
    merged["vars"] = dict(env)
    merged["_base_dir"] = base
    merged["_extends_chain"] = list(_seen + (path,))
    return merged


def _fill_unused_assets(b: dict, scenes: list[dict], ctx: dict) -> list[str]:
    """用户给了素材就一定要出现在片子里：配方没编排到的自动补一个镜头。"""
    used = {s["type"] for s in scenes}
    specs = [
        ("metrics", "metric", "关键指标", lambda v: {"metrics": v}),
        ("chart", "chart", "数据对比", lambda v: dict(v)),
        ("flow", "flow", "整体流程", lambda v: dict(v)),
        ("compare", "compare", "前后对比", lambda v: dict(v)),
        ("image", "image", "素材展示", lambda v: {"path": ctx.get("image_path"),
                                                 "kenburns": True, "label": ""}),
        ("code", "code", "看一段实际代码", lambda v: {"source": ctx.get("source_key"),
                                                     "mode": "typing", "auto_frames": True}),
    ]
    added = []
    for key, typ, cap, mk in specs:
        v = b.get(key)
        if not v or typ in used:
            continue
        if typ == "image" and not ctx.get("image_path"):
            continue
        if typ == "code" and not ctx.get("source_key"):
            continue
        if key == "image":
            v = ctx.get("image_path")
        scenes.insert(max(0, len(scenes) - 1), {
            "type": typ, "weight": 1.15, "caption": b.get(f"{key}_caption", cap),
            "props": mk(v), "transition_in": "dissolve",
        })
        used.add(typ)
        added.append(typ)
    return added


def make_narration(caption: str, tone: str = "", index: int = 0) -> str:
    """书面字幕 -> 口语旁白：去书面连接词、切短句、少量语气词。"""
    t = caption.strip()
    for w in _BOOKISH:
        t = t.replace(w, "")
    t = re.sub(r"[（(].*?[)）]", "", t)
    t = re.sub(r"\s+", "", t)
    if not t:
        return ""
    parts = [x for x in re.split(r"[，,。；;、]", t) if x]
    if len(parts) > 1:
        t = parts[0] + "。" + "，".join(parts[1:])
    if tone == "活泼" and index % 3 == 0 and len(t) < 16:
        t = _FILLER[index % len(_FILLER)] + "，" + t
    if not re.search(r"[。！？!?]$", t):
        t += "。"
    return t


def _speech_seconds(text: str, cfg: VoiceConfig) -> float:
    syls = plan_prosody(text, cfg)
    return sum(s.dur + s.pause_after for s in syls) + 0.18


def _meta_from_brief(b: dict, duration_hint: float) -> dict:
    tone = str(b.get("tone", ""))
    preset = DEFAULT_TONES.get(tone, {})
    res = str(b.get("resolution", ""))
    w, h = 1280, 720
    reserve, margin = 0.095, 0.075
    aspect = str(b.get("aspect", "") or "")
    if aspect:
        from .spec import aspect_meta
        am = aspect_meta(aspect)
        w, h = am["width"], am["height"]
        reserve, margin = am["caption_reserve"], am["safe_margin"]
    if re.match(r"^\d+[xX×]\d+$", res):   # 显式分辨率优先
        w, h = (int(x) for x in re.split(r"[xX×]", res))
    if b.get("width"):                    # CLI --width / --height 覆盖
        w = int(b["width"])
    if b.get("height"):
        h = int(b["height"])
    extra = {"caption_reserve": reserve, "safe_margin": margin}
    if aspect:
        extra["aspect_label"] = aspect
    return {
        **extra,
        "title": b.get("title", "未命名视频"),
        "subtitle": b.get("subtitle", ""),
        "theme": b.get("theme", preset.get("theme", "midnight")),
        "width": w, "height": h,
        "fps": int(b.get("fps", 30)),
        "bpm": float(b.get("bpm", preset.get("bpm", 104))),
        "audio": b.get("audio", True),
        "audio_style": b.get("music", preset.get("music", "lofi")),
        "voice": b.get("voice", True),
        "voice_backend": b.get("voice_backend", "auto"),
        "voice_id": b.get("voice_id", "zh-CN-YunxiNeural"),
        "voice_f0": float(b.get("voice_f0", preset.get("f0", 132.0))),
        "voice_rate": float(b.get("voice_rate", 1.0)),
        "voice_style": b.get("voice_style", "narration"),
        "voice_role": b.get("voice_role", ""),
        "voice_volume": float(b.get("voice_volume", 1.0)),
        "auto_voice_roles": b.get("auto_voice_roles", True),
        "require_neural": b.get("require_neural", False),
        "voice_roles": dict(b.get("voice_roles", {}) or {}),
        "duck_db": float(b.get("duck_db", -9.0)),
        "target_lufs": float(b.get("target_lufs", -16.0)),
        "burn_captions": b.get("captions", True),
        "karaoke": bool(b.get("karaoke", False)),
        "transition": b.get("transition", "fade"),
        "transition_sec": float(b.get("transition_sec", 0.45)),
    }


def expand_brief(b: dict, *, base_dir: str | None = None) -> tuple[dict, dict]:
    """需求 -> (完整 spec, 编排说明)。"""
    from .theme_tokens import install_from
    install_from(b)
    base = base_dir or b.pop("_base_dir", os.getcwd())
    meta = _meta_from_brief(b, 0)
    ctx = {"subtitle": meta["subtitle"], "kicker": b.get("kicker", "VIDEO AS CODE"),
           "badge": b.get("badge", ""), "scene_types": scene_types()}
    sources: dict = {}
    if b.get("code"):
        p = b["code"] if os.path.isabs(b["code"]) else os.path.join(base, b["code"])
        sources["main"] = {"path": os.path.abspath(p), "language": b.get("language"),
                           "execute": b.get("execute", True)}
        ctx["source_key"] = "main"
    imgs = b.get("images") or []
    if imgs:
        ctx["image_path"] = imgs[0] if os.path.isabs(str(imgs[0])) else \
            os.path.join(base, str(imgs[0]))
        # 把相对图片路径统一解析
        for s in b.get("scenes", []):
            pr = s.get("props", {})
            if pr.get("path") and not os.path.isabs(pr["path"]):
                pr["path"] = os.path.join(base, pr["path"])

    plan = build_plan(b, ctx)
    scenes = plan["scenes"]
    auto_added = _fill_unused_assets(b, scenes, ctx)
    fps = meta["fps"]
    target = float(b.get("duration") or min(90, max(15, 9 + 3.4 * len(b.get("points", [])))))
    total_w = sum(float(s.get("weight", 1.0)) for s in scenes) or 1.0
    voice_cfg = VoiceConfig(f0=meta["voice_f0"], rate=meta["voice_rate"])

    # 先估全部旁白时长：既用来定时长下限，也防止「画面很长、话很少」的拖沓节奏
    needs = []
    for i, s in enumerate(scenes):
        cap = str(s.get("caption", "")).strip()
        nar = str(s.get("narration", "")).strip() or \
            (make_narration(cap, str(b.get("tone", "")), i) if cap else "")
        needs.append((nar, _speech_seconds(nar, voice_cfg) if nar else 0.0))
    speech_total = sum(n for _, n in needs)
    effective = target
    if speech_total > 0:
        effective = min(target, speech_total / 0.70)  # 留足余量，保证覆盖率过验收线

    out_scenes, adjusted = [], []
    for i, s in enumerate(scenes):
        cap = str(s.get("caption", "")).strip()
        nar, need_speech = needs[i]
        sec = max(1.8, min(8.0, effective * float(s.get("weight", 1.0)) / total_w))
        # 按旁白长度自动校正镜头时长，保证「话能说完」
        if nar:
            need = need_speech + 0.32
            if need > sec:
                adjusted.append({"id": s.get("id", f"s{i:02d}"),
                                 "from_sec": round(sec, 2), "to_sec": round(need, 2)})
                sec = min(need, 9.0)
        frames = max(1, round(sec * fps))
        d = {
            "id": s.get("id", f"s{i:02d}"),
            "type": s["type"],
            "frames": frames,
            "transition_in": s.get("transition_in", meta["transition"]),
            "caption": cap,
            "narration": nar,
            "speaker": str(s.get("speaker", "")),
            "props": dict(s.get("props", {})),
        }
        out_scenes.append(d)

    spec = {"meta": meta, "sources": sources, "scenes": out_scenes}
    if b.get("theme_tokens"):
        from .theme_tokens import parse_tokens, tokens_hash
        _, norm = parse_tokens(b["theme_tokens"])
        meta["theme_tokens_norm"] = norm
        meta["theme_tokens_hash"] = tokens_hash(norm)
    info = {
        "recipe": plan["name"], "recipe_desc": plan["desc"],
        "inferred": "recipe" not in b,
        "target_duration_sec": round(target, 2),
        "effective_duration_sec": round(effective, 2),
        "duration_clamped_for_voice_coverage": effective < target - 0.01,
        "estimated_speech_sec": round(speech_total, 2),
        "planned_duration_sec": round(sum(s["frames"] for s in out_scenes) / fps, 2),
        "scene_count": len(out_scenes),
        "narration_auto_generated": sum(1 for s, q in zip(scenes, out_scenes)
                                        if not s.get("narration") and q["narration"]),
        "duration_adjusted_for_voice": adjusted,
        "auto_added_scenes": auto_added,
        "tone": b.get("tone", ""), "audience": b.get("audience", ""),
        "resolution": f"{meta['width']}x{meta['height']}",
        "aspect": meta.get("aspect_label",
                           "9:16" if meta["height"] > meta["width"] else
                           "1:1" if meta["height"] == meta["width"] else "16:9"),
        "sources": list(sources),
        "speakers": sorted({str(s.get("speaker", "")) for s in scenes if s.get("speaker")}),
        "voice_roles": list(meta["voice_roles"]),
    }
    return validate_spec(spec), info
