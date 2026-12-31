"""工程元数据单一真源：版本、检查项、自检项、CLI 命令、能力标记。

此前 `__version__` / `quality_checks` / `tools` / 文档里的 42、43、67 全是手写常量，
任何一次新增检查都会让能力清单、README、验收报告悄悄漂移。本模块把真值改为
**从源码与 parser 动态推导**，其余地方一律引用，不再复制数字。

推导口径（可复算、无需成片）：
- 验收检查名：AST 提取 `verify.py` 中 `ck("...")` 的第一个字面量参数，去重。
  54 个调用点含条件分支中的同名 ck，唯一名恰为真实成片验收的 42 项。
- 自检项：AST 提取 `selftest.py` 中 `add("...")` 的唯一名。
- CLI 命令：`build_parser()` 的 option_strings，去掉 `--` 前缀。
- 能力标记：概念性能力（无独立 CLI 参数），与命令分开，避免清单里虚报工具。
"""

from __future__ import annotations

import ast
import os
from typing import Callable

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

# 概念性能力标记：有实现但没有同名独立 CLI 参数，过去混在 tools 里造成虚报
CAPABILITY_MARKERS = [
    "build-edgetts", "voice-roles", "voice-forensics-gate", "spec-snapshot",
    "lossless-reverse", "batch-preflight", "batch-autofix", "batch-voice-doctor",
    "inline-sources", "lossless-remix", "lineage-tree", "multi-generation-remix",
    "paradigm-map", "streaming-cn-gate", "content-addressed-build",
    "timeline-algebra", "product-pack", "delivery-previews", "overview-deck",
]


def _calls(path: str, func: str) -> list[str]:
    tree = ast.parse(open(path, encoding="utf-8").read())
    out = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == func and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)):
            out.append(node.args[0].value)
    return out


def _unique(seq: list[str]) -> list[str]:
    return list(dict.fromkeys(seq))


def check_names() -> list[str]:
    """验收检查名（顺序稳定，与 --verify 输出顺序一致）。"""
    return _unique(_calls(os.path.join(ROOT, "code2video", "verify.py"), "ck"))


def selftest_names() -> list[str]:
    return _unique(_calls(os.path.join(ROOT, "code2video", "selftest.py"), "add"))


def commands() -> list[str]:
    """真实 CLI 长参数名（不含 `--`）。"""
    from .cli import build_parser
    out = []
    for a in build_parser()._actions:
        for s in a.option_strings:
            if s.startswith("--"):
                out.append(s[2:])
    return _unique(out)


def version() -> str:
    import code2video
    return code2video.__version__


def truth() -> dict:
    """一次取齐全部真值；纯计算，不触碰渲染、不依赖成片文件。"""
    ck, st, cmd = check_names(), selftest_names(), commands()
    return {
        "format": "code2video.metadata/1",
        "version": version(),
        "quality_checks": len(ck), "check_names": ck,
        "selftests": len(st), "selftest_names": st,
        "commands": cmd, "command_count": len(cmd),
        "capability_markers": CAPABILITY_MARKERS,
        "capability_count": len(CAPABILITY_MARKERS),
        "derived_by": "AST(verify.ck / selftest.add) + argparse(parser)",
    }


def export_capabilities(plugin_scenes: list[str] | None = None) -> dict:
    """供 `--capabilities` 使用：能力清单里不再有任何手写计数。"""
    t = truth()
    from .spec import SCENE_TYPES, TRANSITIONS, AUDIO_STYLES, ASPECT_PRESETS
    from .themes import THEMES
    from .presets import list_recipes
    return {
        "scenes": list(SCENE_TYPES) + list(plugin_scenes or []),
        "transitions": list(TRANSITIONS),
        "themes": list(THEMES),
        "audio_styles": list(AUDIO_STYLES),
        "aspects": {k: f"{v[0]}x{v[1]}" for k, v in ASPECT_PRESETS.items()},
        "recipes": list_recipes(),
        "brief_features": ["json", "yaml", "natural-language", "extends",
                           "variables", "auto-recipe", "text-normalization",
                           "voice-roles"],
        "quality_checks": t["quality_checks"],
        "check_names": t["check_names"],
        "selftests": t["selftests"],
        "commands": t["commands"],
        "tools": t["commands"],                 # 真实命令，逐项可核对
        "capability_markers": t["capability_markers"],
        "version": t["version"],
    }
