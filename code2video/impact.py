"""变更影响分析：改一个模块之前，先算出会波及哪些模块、命令、检查与自检。

复用 v1.4 架构依赖图，做**反向可达闭包**：
`changed` 集合 → 直接/间接依赖它的模块（static + lazy 边都算，因为延迟导入
在运行时同样会被调用）→ 由 `cli.py` 的 AST 分支→模块映射反查受影响命令
→ 由 `contracts.CASES` / `tech_audit` 维度 / 自检项给出建议复跑清单。

用途：改 `voice.py` 前，一眼看到会动到多少条命令、是否要重跑 42 项成片验收、
是否必须刷新黄金基线。避免「改完只跑一条命令就以为没事」。

设计约束：
- 纯静态分析，不导入被分析模块（因此在依赖图损坏时仍能给出诊断）；
- 输出无绝对路径/时间戳，`impact_sha256` 可复算；
- 未识别的模块名显式列入 `unknown`，不静默忽略。
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re

FORMAT = "code2video.impact/1"


def _root() -> str:
    return os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(
        obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        default=str).encode()).hexdigest()


def cli_branches() -> dict[str, list[str]]:
    """{命令名: [该分支内导入的模块]}，来自 cli._main 的 AST。"""
    p = os.path.join(_root(), "code2video", "cli.py")
    t = ast.parse(open(p, encoding="utf-8").read())
    fn = next((n for n in t.body
               if isinstance(n, ast.FunctionDef) and n.name == "_main"), None)
    from .cli import build_parser
    opt = {}
    for a in build_parser()._actions:
        for s in a.option_strings:
            if s.startswith("--"):
                opt[s[2:].replace("-", "_")] = s[2:]
    out: dict[str, list[str]] = {}
    for n in (fn.body if fn else []):
        if not isinstance(n, ast.If):
            continue
        attrs = [x.attr for x in ast.walk(n.test)
                 if isinstance(x, ast.Attribute)
                 and isinstance(x.value, ast.Name) and x.value.id == "args"]
        mods = set()
        for x in ast.walk(n):
            if isinstance(x, ast.ImportFrom) and x.level:
                if x.module:
                    mods.add(x.module)
                else:
                    mods.update(a.name for a in x.names)
        for a in attrs:
            if a in opt:
                out.setdefault(opt[a], []).extend(sorted(mods))
    return {k: sorted(set(v)) for k, v in out.items()}


def analyze(changed: list[str]) -> dict:
    from .architecture import graph, levels
    from .metadata import truth
    from .contracts import CASES as CONTRACT_CASES
    g = graph()
    merged = {k: sorted(set(v["static"]) | set(v["lazy"])) for k, v in g.items()}
    known = set(g)
    unknown = sorted(set(changed) - known)
    seeds = sorted(set(changed) & known)
    # 反向图：谁依赖我
    rev = {k: [] for k in g}
    for m, ds in merged.items():
        for d in ds:
            if d in rev:
                rev[d].append(m)
    # BFS 反向闭包
    affected, q = set(seeds), list(seeds)
    while q:
        m = q.pop(0)
        for x in rev.get(m, []):
            if x not in affected:
                affected.add(x)
                q.append(x)
    affected.discard("")
    branches = cli_branches()
    hit_cmd = sorted({c for c, mods in branches.items()
                      if any(m in affected or m in seeds for m in mods)})
    t = truth()
    lv = levels().get("level_of", {})
    body = {
        "format": FORMAT,
        "changed": sorted(set(changed)), "unknown": unknown,
        "modules": len(g), "static_edges": sum(len(v["static"]) for v in g.values()),
        "lazy_edges": sum(len(v["lazy"]) for v in g.values()),
        "affected_count": len(affected),
        "affected": sorted(affected),
        "affected_levels": sorted({lv.get(m, 0) for m in affected}),
        "direct_dependents": sorted({m for s in seeds for m in rev.get(s, [])}),
        "affected_commands": hit_cmd, "command_count": len(hit_cmd),
        "cli_branches": len(branches),
        "contract_cases": sorted({n for n, *_ in CONTRACT_CASES}),
        "quality_checks": t["quality_checks"],
        "selftests": t["selftests"],
        "recommend": [],
    }
    rec = []
    if affected & {"verify", "encoder", "audio", "voice", "mix", "renderer",
                   "spec", "planner", "scenes", "textnorm"}:
        rec.append("渲染/验收关键路径受影响：需重跑 42 项成片验收与 --contracts")
    else:
        rec.append("未触及渲染关键路径：可只跑 --contracts 与 --selftest")
    if hit_cmd:
        rec.append("优先复跑受影响命令：" + ", ".join("--" + c for c in hit_cmd[:10]))
    if "cli" in affected or "metadata" in affected:
        rec.append("CLI/元数据受影响：需刷新黄金基线 --baseline-update")
    if "selftest" in affected or "tech_audit" in affected:
        rec.append("门禁自身受影响：--selftest 与 --tech-audit 都要跑")
    if unknown:
        rec.append("存在未识别模块：" + ", ".join(unknown))
    body["recommend"] = rec
    body["impact_sha256"] = _sha(
        {k: v for k, v in body.items() if k != "impact_sha256"})
    return body


def verify_impact(a: dict) -> tuple[bool, str]:
    if a.get("format") != FORMAT:
        return False, "格式不符"
    sha = a.get("impact_sha256")
    if sha != _sha({k: v for k, v in a.items() if k != "impact_sha256"}):
        return False, "影响面哈希复算不一致"
    if a["affected_count"] != len(a["affected"]):
        return False, "影响模块数与列表不符"
    s = json.dumps(a, ensure_ascii=False)
    if "/data/workspace" in s or "/tmp/" in s or re.search(r"20\d\d-\d\d-\d\d", s):
        return False, "含绝对路径或时间戳，报告不确定"
    return True, (f"{len(a['changed'])} 变更 → {a['affected_count']} 模块 / "
                  f"{a['command_count']} 命令 / sha={str(sha)[:12]}")


def write_impact(a: dict, path: str) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(a, f, ensure_ascii=False, indent=2)
    return os.path.abspath(path)
