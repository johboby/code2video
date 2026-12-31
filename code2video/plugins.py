"""自定义场景插件：让用户注册自己的画面类型，而不必改引擎源码。

插件就是一个 .py 文件，在里面用 `@scene("名字")` 装饰一个绘制函数：

    from code2video.plugins import scene

    @scene("quote")
    def draw_quote(scene, local, sb):
        from PIL import Image
        return Image.new("RGB", (sb.width, sb.height), sb.theme.bg)

装饰后 "quote" 即可作为 spec 里的 `type` 使用，旁白、字幕、转场、
缓存、验收等整套链路自动生效。
"""

from __future__ import annotations

import hashlib
import importlib.util
import os
import sys
from collections.abc import Callable

REGISTRY: dict[str, Callable] = {}
_META: dict[str, dict] = {}
_LOADED: list[str] = []


def register_scene(name: str, fn: Callable | None = None, **meta):
    """注册/装饰自定义场景绘制器。"""
    def wrap(f):
        if name in REGISTRY:
            raise ValueError(f"场景类型已存在: {name}")
        REGISTRY[name] = f
        _META[name] = {"file": getattr(f, "__module__", "?"), **meta}
        return f
    return wrap(fn) if fn else wrap


def scene(name: str, **meta):
    """装饰器写法：`@scene("quote")`。"""
    return lambda f: register_scene(name, f, **meta)


def load_plugins(paths) -> list[str]:
    """从目录/文件加载用户插件，返回成功加载的文件列表。"""
    if isinstance(paths, str):
        paths = [paths]
    for p in paths or []:
        p = os.path.abspath(p)
        files = []
        if os.path.isdir(p):
            files = sorted(f for f in os.listdir(p)
                           if f.endswith(".py") and not f.startswith("_"))
        elif os.path.isfile(p) and p.endswith(".py"):
            files = [p]
        for f in files:
            full = f if os.path.isabs(f) else os.path.join(p, f)
            if full in _LOADED:
                continue
            key = hashlib.md5(full.encode()).hexdigest()[:10]
            try:
                spec = importlib.util.spec_from_file_location(f"c2v_plugin_{key}", full)
                mod = importlib.util.module_from_spec(spec)
                sys.modules[spec.name] = mod
                spec.loader.exec_module(mod)
                _LOADED.append(full)
            except Exception as exc:  # noqa: BLE001
                raise RuntimeError(f"加载插件失败 {full}: {type(exc).__name__}: {exc}") from exc
    return list(_LOADED)


def scene_types(base: tuple) -> tuple:
    """内置 + 已注册插件，供 spec 校验使用。"""
    return tuple(dict.fromkeys((*base, *REGISTRY.keys())))


def describe() -> dict:
    return {"builtin": None, "plugins": dict(_META), "loaded_files": list(_LOADED)}


def install_into_drawers(drawers: dict) -> int:
    """把注册的场景注入渲染器，返回新增数量。"""
    n = 0
    for k, fn in REGISTRY.items():
        if k not in drawers:
            drawers[k] = fn
            n += 1
    return n
