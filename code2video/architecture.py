"""架构依赖图：把「模块怎么互相依赖」变成可复算、可门禁的工程质量对象。

背景：工程 53 个模块、299 条相对依赖边，其中 125 条是模块级静态导入、
174 条是函数内**延迟导入**（历史两次 `UnboundLocalError` 修复留下的设计）。
静态导入一旦成环，Python 会在 import 期直接崩；延迟导入成环则是有意的
解耦手段，但必须能被识别、解释，不能和真环混为一谈。

本模块做四件事：
1. `graph()`：AST 区分 `static` 与 `lazy` 两类边（含 `from . import x` 形式）；
2. `static_cycles()`：模块级依赖必须**零环**；
3. `lazy_cycles()`：合并图的环必须每条都含至少一条延迟边，并逐环给出解释；
4. `levels()`：最长路径自动分层（不手写层级常量），报告层跨度、扇入扇出、
   孤立模块等架构异味。

所有输出不含绝对路径与时间戳，`graph_sha256` 可跨 cwd 复算。
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
from collections import Counter, deque

FORMAT = "code2video.architecture/1"


def _root() -> str:
    return os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(
        obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        default=str).encode()).hexdigest()


def graph() -> dict:
    """返回 {module: {"static": [...], "lazy": [...]}}，纯 AST，不导入任何模块。"""
    d = os.path.join(_root(), "code2video")
    out = {}
    for fn in sorted(f for f in os.listdir(d) if f.endswith(".py")):
        mod = fn[:-3]
        t = ast.parse(open(os.path.join(d, fn), encoding="utf-8").read())

        def deps(nodes) -> set[str]:
            r = set()
            for n in nodes:
                if isinstance(n, ast.ImportFrom) and n.level:
                    if n.module:
                        r.add(n.module)
                    else:
                        r.update(a.name for a in n.names)
                elif isinstance(n, ast.Import):
                    for a in n.names:
                        if a.name.startswith("code2video."):
                            r.add(a.name.rsplit(".", 1)[-1])
            return r

        top = deps(t.body)
        # ast.walk 会遍历嵌套作用域；剔除顶层节点即为「函数/分支内延迟导入」
        lazy = deps(n for n in ast.walk(t)
                    if isinstance(n, (ast.ImportFrom, ast.Import))
                    and n not in t.body)
        out[mod] = {"static": sorted(top - {mod} - lazy),
                    "lazy": sorted(lazy - {mod} - top)}
    return out


def _edges(g: dict, kind: str) -> dict:
    return {k: v[kind] for k, v in g.items()}


def _cycle_set(g: dict) -> list[tuple[str, ...]]:
    """枚举所有简单环，旋转归一化后去重（同一环不同起点只记一次）。"""
    found = set()

    def dfs(n, path, seen_edge):
        for m in sorted(g.get(n, [])):
            key = (n, m)
            if m in path:
                cyc = path[path.index(m):] + [m]
                # 旋转到最小节点开头，保证表示唯一
                i = cyc.index(min(cyc[:-1]))
                norm = tuple(cyc[i:-1] + cyc[:i] + [cyc[i]])
                found.add(norm)
                continue
            if key not in seen_edge:
                seen_edge.add(key)
                dfs(m, path + [m], seen_edge)

    for n in sorted(g):
        dfs(n, [n], set())
    return sorted(found)


def static_cycles() -> list[tuple[str, ...]]:
    return _cycle_set(_edges(graph(), "static"))


def lazy_cycles() -> list[dict]:
    """合并图里的环 + 逐环解释：哪条边是延迟导入（因此不是 import 期真环）。"""
    g = graph()
    merged = {k: sorted(set(v["static"]) | set(v["lazy"])) for k, v in g.items()}
    out = []
    for cyc in _cycle_set(merged):
        pairs = list(zip(cyc[:-1], cyc[1:]))
        lazy_pairs = [(a, b) for a, b in pairs
                      if b in g.get(a, {}).get("lazy", [])]
        pure = [(a, b) for a, b in pairs
                if b in g.get(a, {}).get("static", [])]
        out.append({"cycle": list(cyc),
                    "lazy_edges": [f"{a}→{b}" for a, b in lazy_pairs],
                    "static_edges": [f"{a}→{b}" for a, b in pure],
                    "explained": bool(lazy_pairs),
                    "import_time_risk": not bool(lazy_pairs)})
    return out


def levels() -> dict:
    """最长路径分层：level(m) = max(level(依赖)) + 1；静态图必须无环。"""
    g = _edges(graph(), "static")
    if static_cycles():
        return {"ok": False, "reason": "静态图有环，无法分层"}
    # Kahn 拓扑
    indeg = {m: 0 for m in g}
    rev = {m: [] for m in g}
    for m, ds in g.items():
        for x in ds:
            if x in indeg:
                indeg[m] += 1
                rev[x].append(m)
    q = deque(sorted(m for m in indeg if indeg[m] == 0))
    order = []
    while q:
        m = q.popleft()
        order.append(m)
        for x in sorted(rev[m]):
            indeg[x] -= 1
            if indeg[x] == 0:
                q.append(x)
    lv = {m: 0 for m in g}
    for m in order:
        lv[m] = max([lv[x] + 1 for x in g[m] if x in lv] or [0])
    by_level = {}
    for m, l in sorted(lv.items(), key=lambda x: (x[1], x[0])):
        by_level.setdefault(str(l), []).append(m)
    fan_in = Counter(x for ds in g.values() for x in ds if x in g)
    fan_out = {m: len(ds) for m, ds in g.items()}
    spans = [lv[m] - lv[x] for m, ds in g.items() for x in ds if x in lv]
    return {"ok": True, "max_level": max(lv.values()), "levels": by_level,
            "level_of": lv,
            "max_edge_span": max(spans) if spans else 0,
            "top_fan_in": fan_in.most_common(8),
            "top_fan_out": sorted(fan_out.items(), key=lambda x: (-x[1], x[0]))[:8],
            "isolated": sorted(m for m in g if fan_out[m] == 0 and fan_in[m] == 0)}


def health() -> dict:
    g = graph()
    sc, lc, lv = static_cycles(), lazy_cycles(), levels()
    findings = []
    if sc:
        findings.append(f"模块级静态依赖存在 {len(sc)} 个环: "
                        + "; ".join("→".join(c) for c in sc[:5]))
    risky = [x for x in lc if x["import_time_risk"]]
    if risky:
        findings.append(f"{len(risky)} 个合并环全由静态边组成，会在 import 期成环")
    if not lv.get("ok"):
        findings.append("分层失败: " + str(lv.get("reason")))
    n_static = sum(len(v["static"]) for v in g.values())
    n_lazy = sum(len(v["lazy"]) for v in g.values())
    if n_static == 0 or n_lazy == 0:
        findings.append("静态/延迟边异常为零，AST 解析口径可能失效")
    body = {
        "format": FORMAT,
        "verdict": "PASS" if not findings else "FAIL",
        "modules": len(g), "static_edges": n_static, "lazy_edges": n_lazy,
        "static_cycles": [list(c) for c in sc],
        "merged_cycles": len(lc), "explained_cycles": sum(1 for x in lc
                                                          if x["explained"]),
        "cycle_details": lc,
        "levels": {k: v for k, v in lv.items() if k != "level_of"},
        "findings": findings,
    }
    body["graph_sha256"] = _sha({
        "graph": g, "static_cycles": body["static_cycles"],
        "merged_cycles": len(lc), "max_level": lv.get("max_level")})
    return body


def verify_health(h: dict) -> tuple[bool, str]:
    """架构报告自洽：结论与统计一致、哈希可复算、无路径/时间戳泄漏。"""
    import re
    if h.get("format") != FORMAT:
        return False, "格式不符"
    if h.get("verdict") != ("PASS" if not h.get("findings") else "FAIL"):
        return False, "结论与 findings 不符"
    g = graph()
    sha = h.get("graph_sha256")
    if sha != _sha({"graph": g, "static_cycles": h.get("static_cycles"),
                    "merged_cycles": h.get("merged_cycles"),
                    "max_level": h.get("levels", {}).get("max_level")}):
        return False, "依赖图哈希复算不一致"
    s = json.dumps(h, ensure_ascii=False)
    if "/data/workspace" in s or "/tmp/" in s or re.search(r"20\d\d-\d\d-\d\d", s):
        return False, "含绝对路径或时间戳，报告不确定"
    return True, f"{h['modules']} 模块 / sha={str(sha)[:12]} / 确定性 OK"


def write_graph(h: dict, path: str) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(h, f, ensure_ascii=False, indent=2)
    return os.path.abspath(path)
