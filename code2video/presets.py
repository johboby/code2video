"""场景配方库：把「我要做什么视频」映射成一组可编排的镜头骨架。

配方不写死内容，只决定镜头序列与权重；具体内容来自 brief（用户需求）。
新增配方只需在 RECIPES 里加一个 build 函数。
"""

from __future__ import annotations

from .plugins import REGISTRY


def _point_scenes(points: list, ctx: dict) -> list[dict]:
    """把要点展开成镜头；穿插打字/缩放转场，避免全片一个样子。"""
    out = []
    for i, p in enumerate(points):
        text = str(p).strip()
        if not text:
            continue
        out.append({
            "type": "text", "weight": 1.0,
            "caption": text,
            "props": {"headline": text, "typing": i % 2 == 0,
                      "sub": "" if i % 3 == 1 else ctx.get("subtitle", "")},
            "transition_in": "zoom" if i % 3 == 1 else "fade",
        })
    return out


def _cover(brief: dict, ctx: dict) -> dict:
    return {
        "type": "title", "weight": 1.0, "transition_in": "none",
        "caption": brief.get("title", "未命名视频"),
        "props": {"title": brief.get("title", "未命名视频"),
                  "subtitle": brief.get("subtitle", ""),
                  "kicker": brief.get("kicker", ctx.get("kicker", "VIDEO AS CODE")),
                  "badge": brief.get("badge", ctx.get("badge", ""))},
    }


def _recap(brief: dict, ctx: dict) -> dict:
    points = [str(p) for p in brief.get("points", []) if str(p).strip()][:5]
    return {
        "type": "recap", "weight": 1.15, "transition_in": "slide_left",
        "caption": "要点回顾",
        "props": {"heading": "TAKEAWAYS", "title": brief.get("title", ""),
                  "points": points or [brief.get("subtitle", "")]},
    }


def _optional(key: str, typ: str, caption: str, weight: float = 1.0,
              transition: str = "dissolve", **props):
    """brief 里有对应素材时才生成镜头。"""
    def f(brief, ctx):
        v = brief.get(key)
        if not v:
            return []
        p = dict(props)
        if isinstance(v, dict):
            p.update(v)
        elif typ in ("code", "terminal"):
            p["source"] = ctx.get("source_key")
        elif typ == "image":
            p["path"] = ctx.get("image_path")
        return [{"type": typ, "weight": weight, "caption": caption,
                 "props": p, "transition_in": transition}]
    return f


RECIPES: dict[str, dict] = {}


def recipe(name: str, desc: str):
    def wrap(f):
        RECIPES[name] = {"desc": desc, "build": f}
        return f
    return wrap


@recipe("tutorial", "教程/讲解：封面 → 逐条要点 → 可选代码 → 回顾")
def _tutorial(brief, ctx):
    return ([_cover(brief, ctx)] + _point_scenes(brief.get("points", []), ctx)
            + _optional("code", "code", "看一段实际代码", 1.4)(brief, ctx)
            + [_recap(brief, ctx)])


@recipe("code_walkthrough", "代码解读：封面 → 逐行代码 → 真实运行 → 要点 → 回顾")
def _code(brief, ctx):
    seq = [_cover(brief, ctx)]
    if ctx.get("source_key"):
        seq += [
            {"type": "code", "weight": 2.2, "caption": "逐行解读核心实现",
             "props": {"source": ctx["source_key"], "mode": "typing",
                       "auto_frames": True, "frames_per_line": 10},
             "transition_in": "dissolve"},
            {"type": "terminal", "weight": 1.1, "caption": "本地真实执行结果",
             "props": {"source": ctx["source_key"]}, "transition_in": "wipe"},
        ]
    return seq + _point_scenes(brief.get("points", []), ctx) + [_recap(brief, ctx)]


@recipe("data_report", "数据报告：封面 → 图表 → 指标 → 要点 → 回顾")
def _report(brief, ctx):
    return ([_cover(brief, ctx)]
            + _optional("chart", "chart", "数据对比", 1.3)(brief, ctx)
            + _optional("metrics", "metric", "关键指标", 1.1)(brief, ctx)
            + _point_scenes(brief.get("points", []), ctx)
            + [_recap(brief, ctx)])


@recipe("product_launch", "产品发布：封面 → 主张 → 指标 → 素材 → 卖点 → 回顾")
def _launch(brief, ctx):
    seq = [_cover(brief, ctx)]
    if brief.get("points"):
        first = str(brief["points"][0])
        seq.append({"type": "text", "weight": 1.15, "caption": first,
                    "props": {"headline": first, "typing": True, "sub": ""},
                    "transition_in": "zoom"})
    seq += _optional("metrics", "metric", "关键指标", 1.1)(brief, ctx)
    seq += _optional("image", "image", "产品视觉", 1.1, kenburns=True)(brief, ctx)
    return seq + _point_scenes(brief.get("points", [])[1:], ctx) + [_recap(brief, ctx)]


@recipe("changelog", "版本更新：封面 → 前后对比 → 指标 → 变更点 → 回顾")
def _changelog(brief, ctx):
    return ([_cover(brief, ctx)]
            + _optional("compare", "compare", "重构前后对比", 1.4)(brief, ctx)
            + _optional("metrics", "metric", "本次改进数据", 1.1)(brief, ctx)
            + _point_scenes(brief.get("points", []), ctx)
            + [_recap(brief, ctx)])


@recipe("explainer", "概念科普：封面 → 流程 → 定义 → 数据 → 回顾")
def _explainer(brief, ctx):
    return ([_cover(brief, ctx)]
            + _optional("flow", "flow", "整体流程", 1.35)(brief, ctx)
            + _point_scenes(brief.get("points", []), ctx)
            + _optional("chart", "chart", "直观对比", 1.2)(brief, ctx)
            + [_recap(brief, ctx)])


@recipe("showcase", "素材展示：封面 → 多图运动 → 指标 → 回顾")
def _showcase(brief, ctx):
    seq = [_cover(brief, ctx)]
    labels = brief.get("image_labels") or []
    for i, path in enumerate(brief.get("images", [])[:4]):
        seq.append({"type": "image", "weight": 1.1, "caption": f"素材 {i + 1}",
                    "props": {"path": str(path), "kenburns": True,
                              "label": labels[i] if i < len(labels) else ""},
                    "transition_in": "zoom" if i % 2 else "dissolve"})
    seq += _optional("metrics", "metric", "关键指标", 1.1)(brief, ctx)
    return seq + [_recap(brief, ctx)]


@recipe("custom", "完全自定义：按 brief.scenes 原样编排（可含插件场景）")
def _custom(brief, ctx):
    seq = []
    for s in brief.get("scenes", []):
        d = dict(s)
        d.setdefault("weight", 1.0)
        d.setdefault("caption", "")
        d.setdefault("props", {})
        seq.append(d)
    if brief.get("cover", True) and (not seq or seq[0].get("type") != "title"):
        seq.insert(0, _cover(brief, ctx))
    if brief.get("recap", True) and (not seq or seq[-1].get("type") != "recap"):
        seq.append(_recap(brief, ctx))
    return seq


def infer_recipe(brief: dict) -> str:
    """没有显式指定时，按需求内容推断配方。"""
    blob = " ".join(str(brief.get(k, "")) for k in
                    ("title", "subtitle", "intent", "description", "recipe"))
    blob += " " + " ".join(str(x) for x in brief.get("points", []))
    rules = [
        ("code_walkthrough", ("代码", "源码", "逐行", "实现", "函数", "code")),
        ("changelog", ("更新", "变更", "重构", "版本", "changelog", "对比")),
        ("data_report", ("报告", "数据", "指标", "统计", "增长", "report")),
        ("product_launch", ("发布", "上线", "产品", "新品", "launch", "介绍")),
        ("showcase", ("展示", "作品", "素材", "相册", "showcase")),
        ("explainer", ("科普", "解释", "原理", "流程", "是什么", "explainer")),
        ("tutorial", ("教程", "教学", "入门", "讲解", "指南", "tutorial", "如何")),
    ]
    for name, kws in rules:
        if any(k in blob for k in kws):
            return name
    if brief.get("chart") or brief.get("metrics"):
        return "data_report"
    if brief.get("compare"):
        return "changelog"
    if brief.get("flow"):
        return "explainer"
    return "tutorial"


def list_recipes() -> dict:
    return {k: v["desc"] for k, v in RECIPES.items()}


def build_plan(brief: dict, ctx: dict) -> list[dict]:
    name = brief.get("recipe") or infer_recipe(brief)
    if name not in RECIPES:
        raise ValueError(f"未知配方 {name!r}，可用: {list(RECIPES)}")
    plan = RECIPES[name]["build"](brief, ctx)
    extra = brief.get("scenes") or []
    if name != "custom" and extra:
        # 配方负责骨架，用户额外给的镜头插到「要点回顾」之前，两者可组合
        at = max(0, len(plan) - 1)
        for i, s in enumerate(extra):
            d = dict(s)
            d.setdefault("weight", 1.0)
            d.setdefault("caption", "")
            d.setdefault("props", {})
            plan.insert(at + i, d)
    for s in plan:
        if s["type"] not in ctx["scene_types"]:
            raise ValueError(f"配方产物含未知场景类型 {s['type']!r}，"
                             f"是否忘记 --plugins？可用: {ctx['scene_types']}")
    return {"name": name, "desc": RECIPES[name]["desc"], "scenes": plan}
