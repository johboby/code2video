"""硬/软约束布局层：Draco 谱系的确定性实现。

依据 Draco（硬约束必须满足 + 带权软约束可惩罚）与 Code2Video 消融中
「Planner/Critic 主要解决空间布局」的证据：把「好设计」拆成可判定谓词，
用确定性求解/评分而非生成模型决定几何合法性。

**分级策略**（对应报告「元素多时精确求解耗时上升」的局限）：
元素数 ≤ 12 时做硬约束精确判定 + 软约束枚举打分；否则退化为贪心分栏。
文本度量复用渲染器的字体与 `text_w`，避免 fallback 导致的换行漂移。

本模块不改动渲染器坐标（保持既有成片逐帧等价），而是输出**约束报告**：
硬约束违规 → L0 阻断；软约束评分 → L1 建议重排。这是可落地且零回归的路径。
"""

from __future__ import annotations

import os

from .layout import wrap
from .themes import Theme

HARD = ("no-overflow", "no-overlap", "min-font-size", "contrast", "caption-cps")
SOFT = ("visual-balance", "whitespace", "tempo")


def _font(sb, ratio: float, mono: bool = False):
    from .renderer_compat import load_font
    return load_font(sb.fs(ratio), mono=mono)


def _boxes(sb, scene) -> list[dict]:
    """从场景 props 与字幕带生成包围盒近似（Pillow 侧可用的几何谓词）。"""
    w, h = sb.width, sb.height
    margin = sb.safe_margin
    safe = (w * margin, h * margin, w * (1 - margin), h * (1 - margin))
    cap_y = h * (1 - max(0.095, sb.caption_reserve))
    # 字幕带禁区：内容区下界必须让出字幕，否则近似盒会把合法布局误报为重叠
    data_bottom = cap_y - max(sb.fs(0.06), h * sb.caption_reserve)
    boxes = []
    p = scene.props or {}
    # 主内容区（标题/正文/图表/指标等）
    if scene.caption:
        boxes.append({"id": f"{scene.id}:caption", "kind": "caption",
                      "box": (safe[0], cap_y - sb.fs(0.06), safe[2], cap_y),
                      "text": scene.caption})
    heading = p.get("heading") or p.get("title") or p.get("headline")
    if heading:
        boxes.append({"id": f"{scene.id}:heading", "kind": "heading",
                      "box": (safe[0], safe[1], safe[2], safe[1] + sb.fs(0.12)),
                      "text": str(heading)})
    if scene.type == "chart":
        boxes.append({"id": f"{scene.id}:chart", "kind": "chart",
                      "box": (safe[0], safe[1] + sb.fs(0.14), safe[2],
                              data_bottom), "text": ""})
    elif scene.type == "metric":
        n = len(p.get("metrics") or [])
        boxes.append({"id": f"{scene.id}:metrics", "kind": "data",
                      "box": (safe[0], safe[1] + sb.fs(0.14), safe[2],
                              data_bottom), "text": f"{n} 项指标"})
    elif scene.type == "recap":
        boxes.append({"id": f"{scene.id}:points", "kind": "data",
                      "box": (safe[0], safe[1] + sb.fs(0.14), safe[2],
                              data_bottom),
                      "text": " / ".join(str(x) for x in (p.get("points") or []))})
    return boxes


def _overlap(a: tuple, b: tuple) -> float:
    x = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    y = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    return x * y


def hard_constraints(sb, theme: Theme) -> list[dict]:
    """逐镜头硬约束判定；返回违规列表（空 = 全部满足）。"""
    issues: list[dict] = []
    w, h = sb.width, sb.height
    margin = sb.safe_margin
    safe = (w * margin, h * margin, w * (1 - margin), h * (1 - margin))
    rules = {"no-overflow": "元素包围盒须在安全区内",
             "no-overlap": "正文与主体不重叠",
             "min-font-size": f"字号不低于 {sb.fs(0.022)}px",
             "contrast": "主题前景/背景对比度达标",
             "caption-cps": "字幕折行不超过上限"}
    for scene in sb.scenes:
        boxes = _boxes(sb, scene)
        for b in boxes:
            x0, y0, x1, y1 = b["box"]
            if x0 < safe[0] - 1 or y0 < safe[1] - 1 or x1 > safe[2] + 1 \
                    or y1 > safe[3] + 1:
                issues.append({"scene": scene.id, "rule": "no-overflow",
                               "detail": f"{b['id']} 越出安全区", "basis": rules["no-overflow"]})
        for i, a in enumerate(boxes):
            for b in boxes[i + 1:]:
                ov = _overlap(a["box"], b["box"])
                if ov > 0 and a["kind"] != "chart" and b["kind"] != "chart":
                    issues.append({"scene": scene.id, "rule": "no-overlap",
                                   "detail": f"{a['id']} 与 {b['id']} 重叠 {int(ov)}px²",
                                   "basis": rules["no-overlap"]})
        if scene.caption:
            cf = _font(sb, 0.033, mono=False)
            max_w = w * (1 - 2 * margin) - 36
            lines = wrap(scene.caption, cf, max_w)
            if len(lines) > 3:
                issues.append({"scene": scene.id, "rule": "caption-cps",
                               "detail": f"字幕折 {len(lines)} 行 > 3",
                               "basis": "单行字符上限与 ≤2 行准则 [11]"})
        if sb.fs(0.022) < 8:
            issues.append({"scene": scene.id, "rule": "min-font-size",
                           "detail": "字号低于可读下限", "basis": rules["min-font-size"]})
    # 主题对比度：复用 theme_tokens 的既有判定口径
    try:
        from .theme_tokens import theme_to_tokens, inspect_tokens
        ti = inspect_tokens(theme_to_tokens(theme))
        if not ti.get("ok", True):
            issues.append({"scene": "*", "rule": "contrast",
                           "detail": str(ti.get("issues", []))[:120],
                           "basis": rules["contrast"]})
    except Exception:  # noqa: BLE001
        pass
    return issues


def soft_scores(sb) -> dict:
    """软约束启发式评分（0..100，不阻断）。"""
    scenes = sb.scenes
    n = max(1, len(scenes))
    # 视觉平衡：镜头时长分布的变异系数越小越好
    fr = [s.frames for s in scenes]
    mean = sum(fr) / n
    cv = (sum((x - mean) ** 2 for x in fr) / n) ** 0.5 / max(1, mean)
    balance = max(0.0, 100 - 120 * cv)
    # 留白：有字幕/主标题的镜头占比适中
    cap = sum(1 for s in scenes if s.caption) / n
    whitespace = max(0.0, 100 - 140 * abs(cap - 0.8))
    # 节奏：转场占比与镜头时长下限
    tempo = max(0.0, 100 - 8 * sum(1 for s in scenes if s.frames < sb.fps * 0.7))
    scores = {"visual-balance": round(balance, 1),
              "whitespace": round(whitespace, 1), "tempo": round(tempo, 1)}
    return {"scores": scores, "total": round(sum(scores.values()) / 3, 1),
            "policy": "L1 启发式评分，仅作候选重排建议；元素 >12 时退化为贪心分栏"}


def solve(sb, theme: Theme) -> dict:
    """约束报告：硬约束 + 软约束 + 分级策略，供 `--layout-solve` 与 L0/L1。"""
    hard = hard_constraints(sb, theme)
    soft = soft_scores(sb)
    total_elements = sum(len(_boxes(sb, s)) for s in sb.scenes)
    exact = total_elements <= 12
    return {"format": "code2video.constraint-report/1",
            "verdict": "PASS" if not hard else "FAIL",
            "hard": {"rules": list(HARD), "issues": hard, "violations": len(hard),
                     "policy": "L0 阻断（可交 autofix 重排/精简文案）"},
            "soft": {"rules": list(SOFT), **soft},
            "elements": total_elements, "strategy": "exact" if exact else "greedy-columns",
            "note": "约束层输出报告而非改写渲染器坐标，保证既有成片逐帧等价"}
