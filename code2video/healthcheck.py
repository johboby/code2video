"""工程健康总览：把散落的七套门禁聚合成一次可复算的 CI 入口。

v1.3–1.5 陆续加了技术体检、自检、架构图、命令契约、黄金基线、API 签名契约、
变更影响分析，但用户得自己记住跑哪几条、按什么顺序、失败了该看哪份报告。
本模块做**统一聚合**：

- 一次调用给出单一 `verdict` 与「最先失败项」定位；
- 逐门禁摘要（结论、通过数、耗时、哈希前 12 位）；
- 全结果 `health_sha256` 可复算，不含时间戳与绝对路径；
- 每门禁耗时可观测，超预算给 advisory（不硬失败，因环境 CPU 配额波动大）；
- `quick` 模式复用体检内部已跑过的 quick 契约/基线，避免重复 subprocess。

设计约束：全部 in-process 调用门禁函数，不额外拉起 CLI 进程；
耗时只作可观测字段参与 advisory，**不进入哈希**（否则报告永远不确定）。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time

FORMAT = "code2video.engine-health/1"

# 耗时预算（秒）：仅作 advisory，环境 CPU 配额波动时不阻断结论
BUDGET = {"selftest": 120.0, "tech_audit": 60.0, "architecture": 20.0,
          "contracts": 60.0, "baseline": 90.0, "api_contract": 15.0,
          "impact": 20.0, "total": 300.0}


def _root() -> str:
    return os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(
        obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        default=str).encode()).hexdigest()


def _gate(name, fn, budget=None) -> dict:
    t = time.time()
    try:
        r = fn()
    except Exception as e:  # noqa: BLE001
        # 门禁自身崩了也要能汇总，而不是让总览消失
        return {"name": name, "pass": False, "verdict": "ERROR",
                "detail": f"{type(e).__name__}: {str(e)[:160]}",
                "elapsed_sec": round(time.time() - t, 2),
                "over_budget": False, "budget": budget}
    el = round(time.time() - t, 2)
    return {"name": name, "pass": True, "verdict": "OK",
            "report": r, "elapsed_sec": el,
            "over_budget": bool(budget and el > budget), "budget": budget}


def _summarize(g: dict) -> dict:
    """从各门禁原始报告里抽出稳定摘要，避免把整份大报告塞进总览。"""
    r = g.get("report") or {}
    n = g["name"]
    if n == "tech_audit":
        return {"verdict": r.get("verdict"), "passed": r.get("passed"),
                "total": r.get("total"), "sha": (r.get("audit_sha256") or "")[:12],
                "failing": [d["name"] for d in r.get("dimensions", [])
                            if not d["pass"]]}
    if n == "selftest":
        return {"verdict": r.get("verdict"), "passed": r.get("passed"),
                "total": r.get("total"),
                "failing": [c["name"] for c in r.get("checks", [])
                            if not c["pass"]]}
    if n == "architecture":
        return {"verdict": r.get("verdict"), "modules": r.get("modules"),
                "static_cycles": len(r.get("static_cycles", [])),
                "merged_cycles": r.get("merged_cycles"),
                "sha": (r.get("graph_sha256") or "")[:12]}
    if n == "contracts":
        return {"verdict": r.get("verdict"), "passed": r.get("passed"),
                "cases": r.get("cases"), "sha": (r.get("contracts_sha256") or "")[:12],
                "findings": r.get("findings", [])[:3]}
    if n == "baseline":
        return {"verdict": r.get("verdict"), "cases": r.get("cases"),
                "drift": [x["name"] for x in r.get("drift", [])][:5],
                "mode": r.get("mode")}
    if n == "api_contract":
        return {"verdict": r.get("verdict"), "names": r.get("names"),
                "breaking": len(r.get("breaking", []))}
    if n == "impact":
        return {"verdict": "PASS" if r.get("format") else "FAIL",
                "changed": r.get("changed"), "affected": r.get("affected_count"),
                "commands": r.get("command_count"),
                "sha": (r.get("impact_sha256") or "")[:12]}
    return {"verdict": "UNKNOWN"}


HEALTH_CACHE_NAME = ".health_cache.json"


def _health_cache_path() -> str:
    return os.path.join(_root(), "output", HEALTH_CACHE_NAME)


def _health_cache_key(quick: bool) -> str:
    from . import gate_cache
    return _sha({"format": FORMAT, "mode": "quick" if quick else "full",
                 "fp": gate_cache.source_fingerprint(),
                 "env": gate_cache.environment_fingerprint()})


def read_health_cache(quick: bool = True) -> dict | None:
    """只复用 PASS 结论；FAIL 必须每次真实复跑，绝不缓存成功幻觉。"""
    import json as _json
    p = _health_cache_path()
    if not os.path.isfile(p):
        return None
    try:
        d = _json.load(open(p, encoding="utf-8"))
    except (OSError, ValueError):
        return None
    e = d.get("entry")
    if d.get("key") != _health_cache_key(quick) or not isinstance(e, dict):
        return None
    if e.get("verdict") != "PASS":
        return None
    core = {k: v for k, v in e.items() if k != "health_sha256" and
            k not in ("elapsed", "total_elapsed_sec", "budget",
                      "advisories", "cache")}
    if e.get("health_sha256") != _sha(core):
        return None          # 篡改/损坏视为 miss
    out = dict(e)
    out["cache"] = {"hit": True, "fp": d["key"][:12],
                    "reason": "源码与环境指纹未变，上次结论 PASS"}
    out["elapsed"] = {}
    out["total_elapsed_sec"] = 0.0
    out["advisories"] = list(e.get("advisories", []))
    return out


def write_health_cache(h: dict, quick: bool = True) -> None:
    import json as _json
    if h.get("verdict") != "PASS":
        return
    p = _health_cache_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    e = {k: v for k, v in h.items() if k != "cache"}
    with open(p, "w", encoding="utf-8") as f:
        _json.dump({"format": FORMAT, "key": _health_cache_key(quick),
                    "entry": e}, f, ensure_ascii=False, indent=2,
                   sort_keys=True)


def clear_health_cache() -> dict:
    p = _health_cache_path()
    n = 0
    if os.path.isfile(p):
        n = 1
        os.remove(p)
    return {"format": FORMAT, "cleared": n}


def run_health(quick: bool = True, use_cache: bool = True) -> dict:
    from . import tech_audit, selftest, architecture, contracts, baseline, api_contract, impact
    if use_cache:
        hit = read_health_cache(quick)
        if hit is not None:
            return hit

    ts = time.time()
    gates = []

    def add(name, fn, budget):
        gates.append(_gate(name, fn, budget))

    add("tech_audit", tech_audit.audit, BUDGET["tech_audit"])
    add("selftest", selftest.run_selftest, BUDGET["selftest"])
    add("architecture", architecture.health, BUDGET["architecture"])
    add("contracts",
        (lambda: contracts.run_contracts(quick=quick)), BUDGET["contracts"])
    add("baseline", lambda: _baseline_check(quick), BUDGET["baseline"])
    add("api_contract", _api_check, BUDGET["api_contract"])
    add("impact", lambda: impact.analyze(["metadata"]), BUDGET["impact"])

    total_el = round(time.time() - ts, 2)
    summaries = {}
    for g in gates:
        s = _summarize(g)
        g.pop("report", None)  # 原始大报告不进总览，哈希才稳定
        g["summary"] = s
        ok = (g["verdict"] == "OK" and s.get("verdict") == "PASS")
        g["pass"] = ok
        if g["verdict"] == "OK":
            g["verdict"] = s.get("verdict", "UNKNOWN")
        summaries[g["name"]] = s

    failing = [g["name"] for g in gates if not g["pass"]]
    advisories = []
    for g in gates:
        if g["over_budget"]:
            advisories.append(f"{g['name']} 耗时 {g['elapsed_sec']}s 超预算 "
                              f"{g['budget']}s（环境 CPU 配额波动，不阻断）")
    if total_el > BUDGET["total"]:
        advisories.append(f"总耗时 {total_el}s 超预算 {BUDGET['total']}s（不阻断）")

    body = {
        "format": FORMAT,
        "verdict": "PASS" if not failing else "FAIL",
        "mode": "quick" if quick else "full",
        "version": __import__("code2video").__version__,
        "gates": len(gates), "passed": len(gates) - len(failing),
        "failing": failing, "first_failure": failing[0] if failing else None,
        "advisories": advisories,
        "summary": summaries,
        # 耗时只作可观测，不参与哈希
        "elapsed": {g["name"]: g["elapsed_sec"] for g in gates},
        "total_elapsed_sec": total_el,
        "budget": BUDGET,
    }
    body["cache"] = {"hit": False, "fp": "", "reason": "本次真实执行 7 套门禁"}
    body["health_sha256"] = _sha({
        k: v for k, v in body.items()
        if k not in ("health_sha256", "elapsed", "total_elapsed_sec",
                     "budget", "advisories", "cache")})
    if use_cache:
        write_health_cache(body, quick)
    return body


def _baseline_check(quick: bool) -> dict:
    from .baseline import default_path, capture, compare
    p = default_path()
    if not os.path.isfile(p):
        return {"format": "code2video.baseline-drift/1", "verdict": "FAIL",
                "cases": 0, "drift": [{"name": "baseline.json", "kind": "missing"}]}
    import json
    base = json.load(open(p, encoding="utf-8"))
    return compare(capture(quick=quick), base, subset_ok=quick)


def _api_check() -> dict:
    from .api_contract import default_path, snapshot, compare
    p = default_path()
    if not os.path.isfile(p):
        return {"format": "code2video.api-drift/1", "verdict": "FAIL",
                "names": 0, "breaking": [{"name": "api_contract.json",
                                          "kind": "missing"}]}
    import json
    return compare(snapshot(), json.load(open(p, encoding="utf-8")))


def verify_health_check(h: dict) -> tuple[bool, str]:
    if h.get("format") != FORMAT:
        return False, "格式不符"
    if h.get("verdict") != ("PASS" if not h.get("failing") else "FAIL"):
        return False, "结论与失败列表不符"
    if h["passed"] + len(h["failing"]) != h["gates"]:
        return False, "通过数统计不符"
    if h.get("first_failure") != (h["failing"][0] if h["failing"] else None):
        return False, "最先失败项不一致"
    sha = h.get("health_sha256")
    if sha != _sha({k: v for k, v in h.items()
                    if k not in ("health_sha256", "elapsed",
                                 "total_elapsed_sec", "budget",
                                 "advisories", "cache")}):
        return False, "健康哈希复算不一致"
    s = json.dumps(h, ensure_ascii=False)
    if "/data/workspace" in s or "/tmp/" in s or re.search(r"20\d\d-\d\d-\d\d", s):
        return False, "含绝对路径或时间戳，报告不确定"
    return True, (f"{h['passed']}/{h['gates']} 门禁 / "
                  f"first_failure={h['first_failure']} / sha={str(sha)[:12]}")


def markdown(h: dict) -> str:
    """人类可读总览；耗时与 advisory 明确标为非阻断可观测项。"""
    L = [f"# 工程健康总览 · v{h['version']}", "",
         f"**{h['verdict']}** — {h['passed']}/{h['gates']} 门禁通过"
         f"（模式 `{h['mode']}`，哈希 `{h['health_sha256'][:12]}`）", ""]
    if h["failing"]:
        L += [f"最先失败：**{h['first_failure']}**；失败项："
              + ", ".join(f"`{x}`" for x in h["failing"]), ""]
    L += ["| 门禁 | 结论 | 摘要 | 耗时 |", "| --- | --- | --- | --- |"]
    for name, s in h["summary"].items():
        bits = [f"{k}={v}" for k, v in s.items()
                if k not in ("verdict", "findings", "failing", "drift")
                and not isinstance(v, list)]
        extra = ""
        for key in ("failing", "drift", "findings"):
            if s.get(key):
                extra += f"；{key}: " + ", ".join(str(x)[:60] for x in s[key][:3])
        el = h.get("elapsed", {}).get(name, 0)
        L.append(f"| `{name}` | {s.get('verdict')} | "
                 f"{', '.join(bits)}{extra} | {el}s |")
    L += ["", f"总耗时 {h.get('total_elapsed_sec', 0)}s（可观测，不参与哈希）。", ""]
    if h["advisories"]:
        L += ["## 非阻断提示", ""] + [f"- {a}" for a in h["advisories"]] + [""]
    c = h.get("cache") or {}
    if c.get("hit"):
        L += [f"> 命中整体结论缓存（{c.get('reason')}），本次未重跑门禁。"
              " `--health-fresh` 可强制复跑。", ""]
    L += ["耗时、预算与缓存命中仅作可观测项：环境 CPU 配额波动较大时不据此判失败。", ""]
    return "\n".join(L)


markdown_health = markdown  # 与 architecture.health 命名空间错开


def write_health(h: dict, path: str, md_path: str | None = None) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(h, f, ensure_ascii=False, indent=2)
    if md_path:
        os.makedirs(os.path.dirname(os.path.abspath(md_path)) or ".", exist_ok=True)
        with open(md_path, "w", encoding="utf-8") as f:
            f.write(markdown(h))
    return os.path.abspath(path)
