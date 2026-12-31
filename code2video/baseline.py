"""黄金基线：把「无渲染命令该输出什么」固化成可复算的哈希快照。

v1.4 的命令契约矩阵只核对**退出码与异常栈**，不核对**输出内容**：
只要命令仍返回 0，悄悄少一项能力、改一个范式状态、漂移一段配色清单，
契约全绿但产品已经变了。本模块把 8 条核心命令的输出做内容哈希基线，
任何改动导致内容漂移都能定位到具体命令。

设计约束：
- 命令全部无渲染、无需外部成片文件，纯离线可跑；
- 归一化版本号 / 时间戳 / 绝对路径，保证跨 cwd、跨副本、跨版本复算稳定；
- 基线文件不含绝对路径与时间戳，`baseline_sha256` 可复算；
- 漂移分 `content`（输出哈希变）与 `exit`（退出码变），逐条给明细。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys

FORMAT = "code2video.baseline/1"
DEFAULT_NAME = "baseline.json"

CASES = [
    ("capabilities", ["--capabilities"]),
    ("presets", ["--presets"]),
    ("paradigms", ["--paradigms"]),
    ("timeline-check", ["--timeline-check"]),
    ("voice-features", ["--voice-features"]),
    ("alignment-check", ["--alignment-check"]),
    ("architecture", ["--architecture"]),
    ("contracts-quick", ["--contracts", "--contracts-out", "{tmp}"]),
]


def _root() -> str:
    return os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(
        obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        default=str).encode()).hexdigest()


def normalize(s: str) -> str:
    """归一化易变量：版本号、时间、绝对路径、临时文件名。"""
    s = s.replace(_root(), "<root>")
    s = re.sub(r"/(?:tmp|data/workspace)/[^\s\"']+", "<tmp>", s)
    s = re.sub(r"\b\d+\.\d+\.\d+\b", "<ver>", s)
    s = re.sub(r"20\d\d-\d\d-\d\d[ T]\d\d:\d\d:\d\d", "<time>", s)
    s = re.sub(r"sha=[0-9a-f]{12}", "sha=<hash>", s)
    return s


def capture(quick: bool = False) -> dict:
    """跑全部基线命令，返回逐条输出哈希（纯计算，不写文件）。"""
    root = _root()
    rows = []
    from . import gate_cache
    env = dict(os.environ)
    env["PYTHONPATH"] = root + os.pathsep + env.get("PYTHONPATH", "")
    fp = gate_cache.source_fingerprint()  # 整轮共用一次指纹
    cases = CASES if not quick else CASES[:3]
    for name, argv in cases:
        args = [a.replace("{tmp}", os.path.join(root, "output", ".baseline_probe.json"))
                for a in argv]
        r = gate_cache.run(args, cwd=root, env=env, timeout=180, fp=fp)
        out = normalize(r["stdout"])
        err = normalize(r["stderr"])
        rows.append({"name": name, "exit": r["exit"],
                     "stdout_sha256": hashlib.sha256(out.encode()).hexdigest(),
                     "stdout_bytes": len(out.encode()),
                     "stderr_sha256": hashlib.sha256(err.encode()).hexdigest(),
                     "stderr_bytes": len(err.encode())})
    probe = os.path.join(root, "output", ".baseline_probe.json")
    if os.path.isfile(probe):
        os.remove(probe)
    body = {"format": FORMAT, "version": __import__("code2video").__version__,
            "cases": len(rows), "rows": rows}
    body["baseline_sha256"] = _sha(
        {k: v for k, v in body.items() if k != "baseline_sha256"})
    return body


def compare(current: dict, base: dict, subset_ok: bool = False) -> dict:
    """当前快照 vs 基线，逐条列漂移；subset_ok 用于 quick 子集体检。"""
    old = {r["name"]: r for r in base.get("rows", [])}
    drift, missing = [], []
    for r in current["rows"]:
        o = old.get(r["name"])
        if not o:
            missing.append(r["name"])
            continue
        if o["stdout_sha256"] != r["stdout_sha256"]:
            drift.append({"name": r["name"], "kind": "content",
                          "before": o["stdout_sha256"][:12],
                          "after": r["stdout_sha256"][:12],
                          "bytes_before": o["stdout_bytes"],
                          "bytes_after": r["stdout_bytes"]})
        if o["exit"] != r["exit"]:
            drift.append({"name": r["name"], "kind": "exit",
                          "before": o["exit"], "after": r["exit"]})
    extra = [] if subset_ok else sorted(set(old) - {r["name"] for r in current["rows"]})
    return {"format": FORMAT, "verdict": "PASS" if not (drift or missing or extra)
            else "FAIL", "cases": current["cases"], "mode": "subset" if subset_ok else "full",
            "drift": drift, "missing_cases": missing, "extra_cases": extra,
            "baseline_sha256": base.get("baseline_sha256"),
            "current_sha256": current["baseline_sha256"]}


def verify_baseline(b: dict) -> tuple[bool, str]:
    if b.get("format") != FORMAT:
        return False, "格式不符"
    sha = b.get("baseline_sha256")
    if sha != _sha({k: v for k, v in b.items() if k != "baseline_sha256"}):
        return False, "基线哈希复算不一致"
    if b["cases"] != len(b["rows"]):
        return False, "命令数与行数不符"
    s = json.dumps(b, ensure_ascii=False)
    if "/data/workspace" in s or "/tmp/" in s or re.search(r"20\d\d-\d\d-\d\d", s):
        return False, "含绝对路径或时间戳，基线不确定"
    return True, f"{b['cases']} 条命令 / sha={str(sha)[:12]} / 确定性 OK"


def write_baseline(b: dict, path: str) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(b, f, ensure_ascii=False, indent=2)
    return os.path.abspath(path)


def default_path() -> str:
    return os.path.join(_root(), DEFAULT_NAME)
