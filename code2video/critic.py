from __future__ import annotations

from .planner import Storyboard
from .renderer_compat import load_font, text_w


def check_layout(sb: Storyboard) -> list[str]:
    """轻量版 Critic：不依赖视觉模型，对声明式分镜做布局与数据自检。"""
    w: list[str] = []
    t = sb.theme
    font = load_font(sb.font_size)
    cjk = load_font(sb.font_size, mono=False)
    r = sb.width * (1 - 2 * sb.safe_margin)

    def width_of(text: str) -> float:
        f = cjk if any(ord(c) > 127 for c in text) else font
        return text_w(f, text)

    # 源码：最长行是否越界
    for key, src in sb.sources.items():
        longest = max((ln.expandtabs(4) for ln in src.get("raw", [])), default="", key=len)
        usable = r * 0.84
        if longest and (cjk if any(ord(c) > 127 for c in longest) else font).getlength(longest) > usable:
            w.append(f"source[{key}] 最长行约 {int(width_of(longest))}px 超出可用宽度 {int(usable)}px，将按字符裁切")
        if src.get("status") == "missing":
            w.append(f"source[{key}] 文件不存在: {src.get('path')}")

    for s in sb.scenes:
        p = s.props
        if s.frames < sb.fps * 0.7:
            w.append(f"{s.id} 时长仅 {s.frames} 帧，动画可能来不及展开")
        if s.transition_frames > s.frames / 2:
            w.append(f"{s.id} 转场帧数超过场景一半，已自动收敛")
        cap = s.caption
        if cap:
            from .layout import wrap
            cf = load_font(sb.fs(0.033), mono=False)
            max_w = sb.width * (1 - 2 * sb.safe_margin) - 36
            if len(wrap(cap, cf, max_w)) > 3:
                w.append(f"{s.id} 字幕折行超过 3 行，将被截断（建议精简文案）")
        if s.type == "chart":
            if len(p.get("values", [])) != len(p.get("labels", [])):
                w.append(f"{s.id} chart 的 labels/values 数量不一致")
            if not p.get("values"):
                w.append(f"{s.id} chart 没有 values")
        elif s.type == "flow":
            n = len(p.get("nodes", []))
            for e in p.get("edges", []):
                if isinstance(e, (list, tuple)) and len(e) >= 2 and (int(e[0]) >= n or int(e[1]) >= n):
                    w.append(f"{s.id} flow 存在越界的 edges 索引")
                    break
        elif s.type == "metric":
            if len(p.get("metrics", [])) > 4:
                w.append(f"{s.id} metric 超过 4 项，将只显示前 3 列")
        elif s.type == "compare":
            for side in ("left", "right"):
                if len(p.get(side, {}).get("lines", [])) > 14:
                    w.append(f"{s.id} {side} 行数超过 14，将被截断")
        elif s.type == "image" and p.get("path"):
            import os
            if not os.path.isfile(p["path"]):
                w.append(f"{s.id} 图片不存在: {p['path']}")
        elif s.type == "title":
            # 渲染器用 fit_font 自动缩放；只有缩到过小才值得提示
            from .layout import fit_font
            title = p.get("title", "")
            if title:
                base = sb.fs(0.095)
                fitted = fit_font(title, sb.width * 0.84, base, mono=False)
                if fitted.size < base * 0.6:
                    w.append(f"{s.id} 标题偏长，自动缩放后字号仅 {fitted.size}px"
                             f"（基准 {base}px，建议精简标题）")
        if s.narration:
            from .voice import VoiceConfig, plan_prosody
            syls = plan_prosody(s.narration, VoiceConfig(rate=1.0))
            est = sum(x.dur + x.pause_after for x in syls) + 0.18
            limit = s.frames / sb.fps - 0.14 + 0.22  # 与母带的跨镜余量口径一致
            if est > limit * 1.15:
                w.append(f"{s.id} 旁白约 {est:.2f}s 明显长于镜头余量 {limit:.2f}s，"
                         f"需明显提速（建议文案控制在 {int(limit*4.5)} 字内）")

    # 卡拉OK 模式下画面字幕换成朗读文本，也要按同一折行口径检查
    if sb.meta.get("karaoke"):
        from .layout import wrap
        from .textnorm import normalize_for_speech
        cf = load_font(sb.fs(0.033), mono=False)
        max_w = sb.width * (1 - 2 * sb.safe_margin) - 36
        for s in sb.scenes:
            spoken = normalize_for_speech(s.narration or "")
            if spoken and len(wrap(spoken, cf, max_w)) > 3:
                w.append(f"{s.id} 卡拉OK 朗读文本折行超过 3 行，建议精简旁白")

    # 竖屏/方屏：内容区底边必须落在字幕条之上，否则画面会被字幕压住
    if sb.caption_reserve > 0.10:
        from .scenes import body_rect
        br = body_rect(sb)
        gap = sb.caption_y - br.y2
        if gap < sb.fs(0.02):
            w.append(f"竖屏内容区底边 {int(br.y2)}px 与字幕基线 {int(sb.caption_y)}px "
                     f"过近（{int(gap)}px），可能被字幕遮挡")

    if not w:
        w.append("布局自检通过：分镜、数据与字幕均无越界风险")
    return w
