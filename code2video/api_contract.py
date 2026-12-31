"""公开 API 签名契约：防止「导入还在、调用方式已变」的静默破坏。

v1.4 的 D8 只检查 `__all__` 里的名字**能不能取到**（配合 PEP 562 惰性导出），
但取得到不等于签名没变：把 `render_review(d)` 改成 `render_review(d, force)`、
或把 `verify(mp4, rp)` 的 `rp` 改名，导入全绿、调用方全崩。

本模块给 `__all__` 的可调用对象做签名快照，并按四类判**破坏性变更**：
1. 名字被移除；
2. 参数被移除或改名（位置参数契约变化）；
3. 新增无默认值的必填参数；
4. 默认值变化（行为契约变化）。

非破坏性变更（新增名字、新增可选参数）列为 `additive`，不阻断。

设计约束：快照不含模块文件路径/内存地址/时间戳；`api_sha256` 可复算；
`verify_snapshot()` 会拦哈希篡改与路径泄漏。
"""

from __future__ import annotations

import hashlib
import inspect
import json
import os
import re

FORMAT = "code2video.api-contract/1"
DEFAULT_NAME = "api_contract.json"


def _root() -> str:
    return os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(
        obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        default=str).encode()).hexdigest()


def _params(sig: str) -> dict:
    """把签名字符串解析成 {参数名: (是否有默认值, 默认值文本, kind)}。

    用 ast 解析 `def f<sig>: pass`，避免手写括号切分被返回注解 / 嵌套引号坑到。
    """
    import ast
    if sig == "<opaque>":
        return {}
    try:
        fn = ast.parse("def _f" + sig + ": pass").body[0]
        a = fn.args
    except (SyntaxError, ValueError, IndexError):
        return {}
    out: dict[str, dict] = {}
    positional = list(a.posonlyargs) + list(a.args)
    defaults = [None] * (len(positional) - len(a.defaults)) + list(a.defaults)
    for p, d in zip(positional, defaults):
        out[p.arg] = {"required": d is None,
                      "default": ast.unparse(d) if d is not None else None,
                      "kind": "pos_or_kw"}
    for p, d in zip(a.kwonlyargs, a.kw_defaults):
        out[p.arg] = {"required": d is None,
                      "default": ast.unparse(d) if d is not None else None,
                      "kind": "kwonly"}
    if a.vararg:
        out[a.vararg.arg] = {"required": False, "default": None, "kind": "var"}
    if a.kwarg:
        out[a.kwarg.arg] = {"required": False, "default": None, "kind": "var"}
    return out


def snapshot() -> dict:
    import code2video
    names = list(code2video.__all__)
    entries = {}
    for n in names:
        try:
            obj = getattr(code2video, n)
        except Exception as e:  # noqa: BLE001
            entries[n] = {"kind": "error", "detail": type(e).__name__}
            continue
        if not callable(obj):
            entries[n] = {"kind": "constant",
                          "type": type(obj).__name__,
                          "value": str(obj)[:120]}
            continue
        try:
            sig = str(inspect.signature(obj))
        except (TypeError, ValueError):
            sig = "<opaque>"
        entries[n] = {"kind": "callable", "signature": sig,
                      "params": _params(sig),
                      "type": "class" if inspect.isclass(obj) else "function"}
    body = {"format": FORMAT,
            "version": code2video.__version__,
            "names": len(names),
            "callables": sum(1 for v in entries.values()
                             if v["kind"] == "callable"),
            "classes": sum(1 for v in entries.values()
                           if v.get("type") == "class"),
            "entries": entries}
    body["api_sha256"] = _sha(
        {k: v for k, v in body.items() if k != "api_sha256"})
    return body


def compare(current: dict, base: dict) -> dict:
    old, new = base.get("entries", {}), current["entries"]
    breaking, additive = [], []
    for n, o in old.items():
        if n not in new:
            breaking.append({"name": n, "kind": "removed"})
            continue
        x = new[n]
        if o.get("kind") != x.get("kind"):
            breaking.append({"name": n, "kind": "kind_changed",
                             "before": o.get("kind"), "after": x.get("kind")})
            continue
        if o.get("kind") != "callable":
            continue
        op, np_ = o.get("params", {}), x.get("params", {})
        for pn, meta in op.items():
            if pn not in np_:
                breaking.append({"name": n, "kind": "param_removed",
                                 "param": pn})
            elif meta["default"] != np_[pn]["default"]:
                breaking.append({"name": n, "kind": "default_changed",
                                 "param": pn, "before": meta["default"],
                                 "after": np_[pn]["default"]})
        for pn, meta in np_.items():
            if pn not in op:
                if meta["required"]:
                    breaking.append({"name": n, "kind": "required_param_added",
                                     "param": pn})
                else:
                    additive.append({"name": n, "kind": "optional_param_added",
                                     "param": pn})
    for n in sorted(set(new) - set(old)):
        additive.append({"name": n, "kind": "name_added"})
    return {"format": FORMAT, "verdict": "PASS" if not breaking else "FAIL",
            "breaking": breaking, "additive": additive,
            "names": current["names"], "callables": current["callables"],
            "base_api_sha256": base.get("api_sha256"),
            "current_api_sha256": current["api_sha256"]}


def verify_snapshot(s: dict) -> tuple[bool, str]:
    if s.get("format") != FORMAT:
        return False, "格式不符"
    sha = s.get("api_sha256")
    if sha != _sha({k: v for k, v in s.items() if k != "api_sha256"}):
        return False, "API 哈希复算不一致"
    if s["names"] != len(s["entries"]):
        return False, "名字数与条目数不符"
    txt = json.dumps(s, ensure_ascii=False)
    if "/data/workspace" in txt or "/tmp/" in txt or re.search(r"20\d\d-\d\d-\d\d", txt):
        return False, "含绝对路径或时间戳，快照不确定"
    return True, (f"{s['names']} 名字 / {s['callables']} 可调用 / "
                  f"sha={str(sha)[:12]} / 确定性 OK")


def write_snapshot(s: dict, path: str) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(s, f, ensure_ascii=False, indent=2)
    return os.path.abspath(path)


# 避免与 code2video.snapshot 子模块同名（PEP 562 __getattr__ 会被子模块属性遮蔽）
api_snapshot = snapshot


def default_path() -> str:
    return os.path.join(_root(), DEFAULT_NAME)
