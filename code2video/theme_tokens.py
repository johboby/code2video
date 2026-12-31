"""设计令牌：让用户自定义整套配色，而不只是二选一的 midnight / paper。

一份令牌 JSON 就是一个主题：18 个颜色字段，缺的从基底主题继承，
因此可以只改 3 个强调色就得到一套新风格。令牌会做可读性校验
（前景/背景对比度、强调色与背景对比度），并把哈希注入场景签名，
保证「改了令牌但没改主题名」也能让帧缓存正确失效。

导出/导入都是纯 JSON，可版本控制、可在团队间复用。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import fields, replace

from .themes import THEMES, Theme, get_theme

FORMAT = "code2video.theme-tokens/1"
COLOR_FIELDS = tuple(f.name for f in fields(Theme) if f.name != "name")
HEX = re.compile(r"^#?([0-9a-fA-F]{6})$")


def _rgb(value) -> tuple[int, int, int]:
    if isinstance(value, str):
        m = HEX.match(value.strip())
        if not m:
            raise ValueError(f"颜色必须是 #RRGGBB 或 RRGGBB: {value!r}")
        s = m.group(1)
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
    if isinstance(value, (list, tuple)) and len(value) == 3:
        r = tuple(int(v) for v in value)
        if all(0 <= v <= 255 for v in r):
            return r
    raise ValueError(f"颜色格式不支持: {value!r}")


def _lum(c: tuple) -> float:
    def ch(v):
        v /= 255.0
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * ch(c[0]) + 0.7152 * ch(c[1]) + 0.0722 * ch(c[2])


def contrast(a: tuple, b: tuple) -> float:
    la, lb = _lum(a), _lum(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def theme_to_tokens(theme: Theme) -> dict:
    return {"format": FORMAT, "name": theme.name,
            "colors": {k: "#%02x%02x%02x" % tuple(getattr(theme, k))
                       for k in COLOR_FIELDS}}


def parse_tokens(data: dict) -> tuple[Theme, dict]:
    """令牌 JSON -> (Theme, 归一化后的令牌)。缺字段从 base 继承。"""
    if not isinstance(data, dict):
        raise ValueError("令牌必须是 JSON 对象")
    name = str(data.get("name") or "custom")
    if not re.match(r"^[A-Za-z0-9_\-]{1,40}$", name):
        raise ValueError(f"主题名不合法: {name!r}（字母数字下划线连字符，≤40）")
    base_name = str(data.get("base") or "midnight")
    if base_name not in THEMES:
        raise ValueError(f"未知基底主题 {base_name!r}，可选 {list(THEMES)}")
    base = THEMES[base_name]
    colors = data.get("colors") or {}
    if not isinstance(colors, dict):
        raise ValueError("colors 必须是对象")
    unknown = set(colors) - set(COLOR_FIELDS)
    if unknown:
        raise ValueError(f"未知颜色字段: {sorted(unknown)}；可用 {list(COLOR_FIELDS)}")
    values = {k: getattr(base, k) for k in COLOR_FIELDS}
    for k, v in colors.items():
        values[k] = _rgb(v)
    theme = replace(base, name=name, **values)
    norm = {"format": FORMAT, "name": name, "base": base_name,
            "colors": {k: "#%02x%02x%02x" % values[k] for k in COLOR_FIELDS}}
    return theme, norm


def tokens_hash(norm: dict) -> str:
    return hashlib.md5(json.dumps(norm["colors"], ensure_ascii=False,
                                 sort_keys=True).encode()).hexdigest()[:16]


def inspect_tokens(norm: dict) -> dict:
    """可读性体检：文字/强调色在背景上是否够清楚。"""
    c = {k: _rgb(v) for k, v in norm["colors"].items()}
    checks = {
        "fg_on_bg": round(contrast(c["fg"], c["bg"]), 2),
        "dim_on_bg": round(contrast(c["dim"], c["bg"]), 2),
        "accent_on_bg": round(contrast(c["accent"], c["bg"]), 2),
        "accent2_on_bg": round(contrast(c["accent2"], c["bg"]), 2),
        "fg_on_panel": round(contrast(c["fg"], c["panel"]), 2),
        "good_on_bg": round(contrast(c["good"], c["bg"]), 2),
    }
    # WCAG AA 正文 4.5；辅助文字 dim 放宽到 3.0，强调色 3.0
    thresholds = {"fg_on_bg": 4.5, "dim_on_bg": 3.0, "accent_on_bg": 3.0,
                  "accent2_on_bg": 3.0, "fg_on_panel": 4.5, "good_on_bg": 3.0}
    issues = [f"{k}={v} 低于 {thresholds[k]}" for k, v in checks.items()
              if v < thresholds[k]]
    return {"ok": not issues, "contrast": checks, "issues": issues,
            "wcag": "AA (正文 4.5:1 / 大字与强调 3:1)"}


def install_from(data: dict) -> bool:
    """从报告/spec/反推摘要里恢复自定义主题，让下游进程不依赖外部令牌文件。

    自定义主题出的成片，报告里只写主题名是不够的：验收、联系表、反推、
    补词级字幕都是**新进程**，不加载令牌就会 `unknown theme 'ocean'`。
    所以出片时把归一化令牌嵌进报告，各消费端进来先调这个函数。
    """
    if not isinstance(data, dict):
        return False
    tok = data.get("theme_tokens")
    if not tok and isinstance(data.get("meta"), dict):
        tok = data["meta"].get("theme_tokens_norm")
    if not tok:
        return False
    theme, norm = parse_tokens(tok)
    THEMES[theme.name] = theme
    return True


def load_tokens(path: str) -> tuple[Theme, dict]:
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    return parse_tokens(data)


def register_tokens(path: str) -> dict:
    """加载令牌、体检、注册为可用主题；返回摘要（失败时抛异常）。"""
    theme, norm = load_tokens(path)
    report = inspect_tokens(norm)
    if not report["ok"]:
        raise ValueError("主题可读性体检未通过: " + "; ".join(report["issues"]))
    THEMES[theme.name] = theme
    return {"name": theme.name, "base": norm["base"], "path": os.path.abspath(path),
            "hash": tokens_hash(norm), "check": report, "theme": theme,
            "tokens": norm}


def write_tokens(path: str, name: str, *, base: str = "midnight",
                 colors: dict | None = None) -> str:
    """导出一份可改的令牌模板。"""
    theme, norm = parse_tokens({"name": name, "base": base, "colors": colors or {}})
    norm["base"] = base
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(norm, f, ensure_ascii=False, indent=2)
    return os.path.abspath(path)
