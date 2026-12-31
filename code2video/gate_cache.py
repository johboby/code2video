"""内容寻址门禁缓存：让重复的确定性命令不再付冷启动成本。

实测瓶颈（v1.6，CPU 配额紧张时）：单次 `python -m code2video` 冷启动约 3.2s，
`--tech-audit` 内部要跑 quick contracts(3) + quick baseline(3)，
`--health` 再跑一遍 contracts/baseline，合计十余个 subprocess，
全绿总览 142s 里绝大部分是**重复**的进程冷启动。

设计：
- 缓存键 = sha256(source_fingerprint + argv + cache_format)；
- `source_fingerprint` 遍历工程内所有**可能影响输出**的文本文件
  （.py/.md/.json/.txt/.yaml/.yml/.toml/.sh），按相对路径 + 内容哈希汇总；
  排除 output/、缓存自身、__pycache__、二进制与成片产物；
  改任何源码/文档/spec/快照都会自动失效，不会掩盖回归；
- 两级缓存：进程内 dict（同一次 `--health` 内复用）+ 磁盘 json（跨进程/CI 复用）；
- 条目自带 `entry_sha256`，读取时复算；篡改/损坏视为 miss 并重写，防缓存投毒；
- `stats()` 给 hit/miss/saved 估算，`--cache-stats` 可观测；
- `--gate-cache-clear` 一键清空，缓存永远可绕过（不进任何结论哈希）。

缓存**只用于纯确定的无渲染诊断命令**，绝不用于渲染/验收/编码路径。
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time

FORMAT = "code2video.gate-cache/1"
CACHE_NAME = ".gate_cache.json"
TEXT_EXT = {".py", ".md", ".json", ".txt", ".yaml", ".yml", ".toml", ".sh",
            ".cfg", ".ini", ".srt", ".vtt", ".ts", ".tsx", ".js", ".css",
            ".html", ".csv"}
SKIP_DIRS = {"output", "__pycache__", ".git", "node_modules", ".pytest_cache",
             ".c2v_frames", "assets", "product"}
SKIP_FILES = {CACHE_NAME, "health.json", "HEALTH.md"}

_MEM: dict[str, dict] = {}
_STATS = {"hits": 0, "misses": 0, "disk_hits": 0, "invalid": 0,
          "saved_sec": 0.0, "enabled": True}


def _root() -> str:
    return os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(
        obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        default=str).encode()).hexdigest()


def source_fingerprint() -> str:
    """工程内所有相关文本文件的内容哈希汇总（确定性、跨副本可复算）。"""
    root = _root()
    items = []
    for base, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS
                         and not d.startswith(".")
                         and not d.endswith(".egg-info"))
        for fn in sorted(files):
            if fn in SKIP_FILES or os.path.splitext(fn)[1].lower() not in TEXT_EXT:
                continue
            p = os.path.join(base, fn)
            rel = os.path.relpath(p, root)
            try:
                h = hashlib.sha256(open(p, "rb").read()).hexdigest()
            except OSError:
                continue
            items.append([rel, h])
    return _sha({"format": FORMAT, "files": items})


def _cache_path() -> str:
    return os.path.join(_root(), "output", CACHE_NAME)


def _load_disk() -> dict:
    p = _cache_path()
    if not os.path.isfile(p):
        return {}
    try:
        d = json.load(open(p, encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def _save_disk(d: dict) -> None:
    p = _cache_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2, sort_keys=True)


def key(argv: list[str], fp: str | None = None) -> str:
    return _sha({"format": FORMAT, "fp": fp or source_fingerprint(),
                 "argv": list(argv), "py": sys.version_info[:2]})


def valid_entry(e: dict) -> bool:
    if not isinstance(e, dict):
        return False
    sha = e.get("entry_sha256")
    if not sha:
        return False
    body = {k: v for k, v in e.items() if k != "entry_sha256"}
    return sha == _sha(body) and isinstance(e.get("stdout"), str) \
        and isinstance(e.get("exit"), int)


def run(argv: list[str], cwd: str | None = None, env: dict | None = None,
        timeout: int = 180, use_disk: bool = True, fp: str | None = None) -> dict:
    """跑 `python -m code2video <argv>`，命中缓存则返回同构结果。

    返回 {exit, stdout, stderr, elapsed_sec, cached}，与 subprocess 结果同构。
    """
    fp = fp or source_fingerprint()
    k = key(argv, fp)
    if _STATS["enabled"] and k in _MEM and valid_entry(_MEM[k]):
        _STATS["hits"] += 1
        e = _MEM[k]
        _STATS["saved_sec"] += float(e.get("elapsed_sec", 0))
        return {**e, "cached": True}
    disk = _load_disk() if (use_disk and _STATS["enabled"]) else {}
    if k in disk and valid_entry(disk[k]):
        _STATS["hits"] += 1
        _STATS["disk_hits"] += 1
        e = disk[k]
        _MEM[k] = e
        _STATS["saved_sec"] += float(e.get("elapsed_sec", 0))
        return {**e, "cached": True}
    if k in disk:  # 坏条目
        _STATS["invalid"] += 1
        del disk[k]
    t = time.time()
    p = subprocess.run([sys.executable, "-m", "code2video", *argv],
                       cwd=cwd or _root(), capture_output=True, text=True,
                       env=env, timeout=timeout)
    el = round(time.time() - t, 3)
    e = {"format": FORMAT, "fp": fp, "argv": list(argv),
         "exit": p.returncode, "stdout": p.stdout, "stderr": p.stderr,
         "elapsed_sec": el}
    e["entry_sha256"] = _sha(e)
    if _STATS["enabled"]:
        _MEM[k] = e
        if use_disk:
            disk[k] = e
            # 只保留当前指纹的条目，避免无限增长与跨版本误用
            disk = {kk: vv for kk, vv in disk.items()
                    if isinstance(vv, dict) and vv.get("fp") == fp}
            _save_disk(disk)
    _STATS["misses"] += 1
    return {**e, "cached": False}


def stats() -> dict:
    s = dict(_STATS)
    s["mem_entries"] = len(_MEM)
    d = _load_disk()
    s["disk_entries"] = len(d)
    s["disk_valid"] = sum(1 for v in d.values() if valid_entry(v))
    s["fp"] = source_fingerprint()[:16]
    return s


def clear() -> dict:
    _MEM.clear()
    p = _cache_path()
    n = 0
    if os.path.isfile(p):
        try:
            n = len(_load_disk())
        except Exception:  # noqa: BLE001
            n = 0
        os.remove(p)
    for k in ("hits", "misses", "disk_hits", "invalid", "saved_sec"):
        _STATS[k] = 0 if k != "saved_sec" else 0.0
    return {"format": FORMAT, "cleared": n, "enabled": _STATS["enabled"]}


def set_enabled(v: bool) -> None:
    _STATS["enabled"] = bool(v)


def environment_fingerprint() -> str:
    """环境指纹：外部命令与必需包版本；整体结论缓存必须绑定它。"""
    import importlib, subprocess as _sp
    env = {}
    for cmd in ("ffmpeg", "ffprobe"):
        try:
            env[cmd] = _sp.check_output([cmd, "-version"], text=True,
                                        stderr=_sp.STDOUT).splitlines()[0][:100]
        except Exception:  # noqa: BLE001
            env[cmd] = "MISSING"
    for mod in ("PIL", "numpy", "matplotlib", "pypinyin", "yaml", "edge_tts"):
        try:
            m = importlib.import_module(mod)
            env[mod] = str(getattr(m, "__version__", "available"))
        except Exception:  # noqa: BLE001
            env[mod] = "absent"
    return _sha({"format": FORMAT + "/env", "env": env})


def verify_cache(d: dict) -> tuple[bool, str]:
    """缓存文件自洽：格式、全部条目哈希、指纹一致。"""
    if not isinstance(d, dict):
        return False, "缓存文件不是对象"
    bad = [k for k, v in d.items() if not valid_entry(v)]
    if bad:
        return False, f"{len(bad)} 个坏条目: {bad[:3]}"
    fps = {v.get("fp") for v in d.values()}
    if len(fps) > 1:
        return False, "缓存混入多个源码指纹"
    return True, f"{len(d)} 条目全部自洽 / 指纹 {len(fps)} 个"
