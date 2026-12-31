"""命令契约矩阵：把「哪些命令该成功、该拒绝、不该吐异常栈」做成可复跑门禁。

技术体检盯的是**代码结构**，本模块盯的是**运行时行为**：
- 正向命令（positive）必须退出 0；
- 负向命令（negative）必须退出 2（阻断），且给出中文指引而非 traceback；
- 所有命令 stderr 不得出现 `Traceback` / `UnboundLocalError` 等裸异常；
- 只规划命令不得创建输出目录（防止「dry-run 其实渲染了」这类回归）；
- 报告确定性：`contracts_sha256` 连续两次一致，不含绝对路径与时间戳。

设计约束：命令集全部**无渲染**（不产 MP4/帧/音频），符合「视频先不做」的技术完善范围；
quick 模式只跑 3 条覆盖三个不同维度，供技术体检与自检低开销复用。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys

FORMAT = "code2video.contracts/1"

# (名称, 参数, 期望退出码, 不得创建的目录, 分类)
CASES = [
    ("capabilities", ["--capabilities"], 0, None, "positive"),
    ("presets", ["--presets"], 0, None, "positive"),
    ("paradigms", ["--paradigms"], 0, None, "positive"),
    ("timeline-check", ["--timeline-check"], 0, None, "positive"),
    ("voice-features", ["--voice-features"], 0, None, "positive"),
    ("alignment-check", ["--alignment-check"], 0, None, "positive"),
    ("gate-pass", ["--gate", "output/release.mp4", "--report",
                   "output/release_report.json"], 0, None, "positive"),
    ("gate-block", ["--gate", "output/ai_trends_2026.mp4", "--report",
                    "output/ai_trends_2026_report.json"], 2, None, "negative"),
    ("batch-dry-run", ["--product-batch", "examples/product_batch_demo.json",
                       "--product-batch-dry-run", "--batch-out",
                       "output/.contract_probe"], 0,
     "output/.contract_probe", "positive"),
    ("preflight-block", ["--spec", "examples/spec.json", "--preflight",
                         "--strict-preflight"], 2, None, "negative"),
    # 门禁自身的命令也必须有契约：否则改坏 verify_audit 之类的签名时，
    # 体检/契约还没开始跑就吐 traceback（负例注入真实复现过）。
    ("tech-audit", ["--tech-audit"], 0, None, "positive"),
    ("api-check", ["--api-check"], 0, None, "positive"),
]

QUICK = {"capabilities", "gate-block", "batch-dry-run"}

BAD_STDERR = ("Traceback (most recent call last)", "UnboundLocalError",
              "ImportError:", "ModuleNotFoundError:", "SyntaxError:")


def _root() -> str:
    return os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(
        obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        default=str).encode()).hexdigest()


def _clean(s: str) -> str:
    """归一化输出里的易变量，保证跨 cwd / 跨副本哈希稳定。"""
    s = s.replace(_root(), "<root>")
    s = re.sub(r"/tmp/[^\s\"']+", "<tmp>", s)
    s = re.sub(r"20\d\d-\d\d-\d\d[ T]\d\d:\d\d:\d\d", "<time>", s)
    return s


def run_contracts(quick: bool = False) -> dict:
    from . import gate_cache
    root = _root()
    fp = gate_cache.source_fingerprint()  # 整轮共用一次指纹
    rows, findings = [], []
    names = QUICK if quick else {c[0] for c in CASES}
    for name, argv, expect, no_dir, kind in CASES:
        if name not in names:
            continue
        target = os.path.join(root, no_dir) if no_dir else None
        if target and os.path.isdir(target):
            os.rmdir(target) if not os.listdir(target) else None
        r = gate_cache.run(argv, cwd=root, timeout=180, fp=fp)
        out = _clean(r["stdout"])
        err = _clean(r["stderr"])
        bad = [b for b in BAD_STDERR if b in err]
        created = bool(target and os.path.exists(target))
        ok = (r["exit"] == expect and not bad and not created)
        rows.append({"name": name, "kind": kind, "expect": expect,
                     "actual": r["exit"], "ok": ok,
                     "output_sha256": hashlib.sha256(out.encode()).hexdigest(),
                     "output_bytes": len(out.encode()),
                     "bad_stderr": bad, "created_dir": created})
        if not ok:
            findings.append(f"{name}: 期望 {expect} 实得 {r['exit']}"
                            + (f" / 裸异常 {bad}" if bad else "")
                            + (" / dry-run 创建了目录" if created else ""))
    body = {"format": FORMAT, "verdict": "PASS" if not findings else "FAIL",
            "mode": "quick" if quick else "full",
            "cases": len(rows), "passed": sum(1 for r in rows if r["ok"]),
            "positive": sum(1 for r in rows if r["kind"] == "positive"),
            "negative": sum(1 for r in rows if r["kind"] == "negative"),
            "rows": rows, "findings": findings}
    body["contracts_sha256"] = _sha(
        {k: v for k, v in body.items() if k != "contracts_sha256"})
    return body


def verify_contracts(c: dict) -> tuple[bool, str]:
    if c.get("format") != FORMAT:
        return False, "格式不符"
    if c["verdict"] != ("PASS" if c["passed"] == c["cases"] else "FAIL"):
        return False, "结论与统计不符"
    sha = c.get("contracts_sha256")
    if sha != _sha({k: v for k, v in c.items() if k != "contracts_sha256"}):
        return False, "哈希复算不一致"
    s = json.dumps(c, ensure_ascii=False)
    if "/data/workspace" in s or "/tmp/" in s or re.search(r"20\d\d-\d\d-\d\d", s):
        return False, "含绝对路径或时间戳，报告不确定"
    return True, (f"{c['passed']}/{c['cases']} 契约 / "
                  f"正向 {c['positive']} 负向 {c['negative']} / sha={str(sha)[:12]}")


def write_contracts(c: dict, path: str) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(c, f, ensure_ascii=False, indent=2)
    return os.path.abspath(path)
