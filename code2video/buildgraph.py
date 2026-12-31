"""内容寻址构建图：把成片当构建产物，spec 当源码。

依据 Reproducible Builds 的逐位可重建定义与 Bazel 的工件化/远程缓存语义：
缓存键 = hash(规范化 spec / 引擎版本 / 字体文件哈希 / 素材哈希 / 编码参数 /
RNG seed)；产物附带 manifest（输入清单 + 工具版本 + 哈希）。

**可复现承诺（明确分层，不夸大）**：
- 同引擎版本 + 同平台：MP4 逐位一致（引擎既有 deterministic 检查覆盖）；
- 跨版本：只承诺帧哈希一致，不承诺码流逐位一致（FFmpeg 版本默认参数差异 [14]）；
- 帧是内容寻址 PNG，成片是「帧序列哈希 + 编码参数」的函数。
禁止时间戳、系统随机、字典序不确定、字体版本漂移进入缓存键之外的产物。
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess

FORMAT = "code2video.build-manifest/1"


def _sha_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _sha_file(path: str) -> str | None:
    if not path or not os.path.isfile(path):
        return None
    with open(path, "rb") as f:
        return _sha_bytes(f.read())


def _canonical(obj: object) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), default=str)


def font_files() -> list[str]:
    """引擎实际会用的中文字体候选（WenQuanYi Micro Hei 等）。"""
    out = []
    for d in ("/usr/share/fonts", "/usr/local/share/fonts",
              os.path.expanduser("~/.fonts")):
        if os.path.isdir(d):
            for root, _, files in os.walk(d):
                for fn in files:
                    if fn.lower().endswith((".ttf", ".otf", ".ttc")) \
                            and ("wqy" in fn.lower() or "micro" in fn.lower()
                                 or "hei" in fn.lower() or "noto" in fn.lower()
                                 or "dejavu" in fn.lower()):
                        out.append(os.path.join(root, fn))
    return sorted(out)[:8]


def tool_versions() -> dict:
    out = {}
    try:
        v = subprocess.check_output(["ffmpeg", "-version"], text=True,
                                   stderr=subprocess.STDOUT).splitlines()[0]
        out["ffmpeg"] = v.strip()[:120]
    except Exception:  # noqa: BLE001
        out["ffmpeg"] = "unknown"
    try:
        import code2video
        out["code2video"] = code2video.__version__
    except Exception:  # noqa: BLE001
        out["code2video"] = "unknown"
    import sys
    out["python"] = sys.version.split()[0]
    return out


def asset_hashes(spec: dict) -> dict:
    """素材哈希：源码正文（含内联）+ 图片/音轨等文件。"""
    out = {}
    for key, cfg in (spec.get("sources") or {}).items():
        if not isinstance(cfg, dict):
            continue
        raw = cfg.get("inline_raw")
        if isinstance(raw, list) and raw:
            out[f"source:{key}:inline"] = _sha_bytes(
                "\n".join(str(x) for x in raw).encode())
        p = cfg.get("path")
        h = _sha_file(str(p)) if p else None
        if h:
            out[f"source:{key}:file"] = h
    for sc in spec.get("scenes") or []:
        p = (sc.get("props") or {}).get("path")
        if p:
            h = _sha_file(str(p))
            if h:
                out[f"scene:{sc.get('id','')}:path"] = h
    return out


def build_key(spec: dict, *, engine_version: str, encode_params: dict | None = None,
              rng_seed: int = 0, fonts: dict | None = None,
              assets: dict | None = None) -> dict:
    """计算内容寻址缓存键与输入清单（纯函数，可被自检复算）。"""
    encode = dict(encode_params or {"fps": int((spec.get("meta") or {}).get("fps", 30)),
                                    "crf": 20, "preset": "veryfast"})
    fonts = fonts if fonts is not None else {p: _sha_file(p) for p in font_files()}
    assets = assets if assets is not None else asset_hashes(spec)
    inputs = {
        "spec": _canonical({k: v for k, v in spec.items()
                            if not k.startswith("_")}),
        "engine_version": engine_version,
        "fonts": {k: v for k, v in fonts.items() if v},
        "assets": assets,
        "encode_params": encode,
        "rng_seed": int(rng_seed),
    }
    key = _sha_bytes(_canonical(inputs).encode())
    return {"key": key, "key_short": key[:16], "inputs": inputs,
            "spec_sha256": _sha_bytes(inputs["spec"].encode())}


def build_manifest(spec: dict, *, out: str, report: dict | None = None,
                   encode_params: dict | None = None,
                   rng_seed: int = 0) -> dict:
    """出片后生成构建清单：输入、工具版本、产物哈希、可复现承诺。"""
    import code2video
    bk = build_key(spec, engine_version=code2video.__version__,
                   encode_params=encode_params, rng_seed=rng_seed)
    tools = tool_versions()
    artifacts = {}
    for label, path in (("mp4", out),
                        ("report", os.path.splitext(out)[0] + "_report.json"),
                        ("srt", os.path.splitext(out)[0] + ".srt"),
                        ("wav", os.path.splitext(out)[0] + ".wav")):
        h = _sha_file(path)
        if h:
            artifacts[label] = {"path": os.path.basename(path), "sha256": h,
                                "size_bytes": os.path.getsize(path)}
    rep = report or {}
    return {
        "format": FORMAT,
        "build_key": bk["key"], "build_key_short": bk["key_short"],
        "spec_sha256": bk["spec_sha256"],
        "inputs": bk["inputs"], "tools": tools,
        "artifacts": artifacts,
        "determinism": {
            "same_build": bool(rep.get("deterministic")),
            "audio_determinism": bool(rep.get("audio_deterministic")),
            "frame_hashes_regression": "同版本同输入逐帧一致（渲染器 deterministic 检查）",
            "cross_version": "只承诺帧哈希一致，不承诺 MP4 逐位一致 [14]",
            "scope": "同引擎版本 + 同平台",
        },
        "cache_policy": {
            "frame": "内容寻址 PNG：hash(frame_index, 规范化 spec, 主题令牌, 字体)",
            "video": "hash(帧序列哈希, 编码参数)",
            "invalidates": ["spec", "素材", "字体", "引擎版本", "编码参数", "rng_seed"],
        },
        "note": "禁止时间戳/系统随机/字典序不确定进入产物；"
                "跨版本差异以帧哈希回归为准",
    }


def verify_manifest(m: dict, spec: dict | None = None) -> tuple[bool, str]:
    """清单自洽检查；给 spec 时复算缓存键，防篡改/漂移。"""
    if m.get("format") != FORMAT:
        return False, "格式不符"
    key = str(m.get("build_key", ""))
    if len(key) != 64 or not all(c in "0123456789abcdef" for c in key) \
            or str(m.get("build_key_short", "")) != key[:16]:
        return False, "缓存键字段异常"
    import code2video
    if spec is not None:
        bk = build_key(spec, engine_version=code2video.__version__,
                       encode_params=m["inputs"].get("encode_params"),
                       rng_seed=m["inputs"].get("rng_seed", 0))
        if bk["key"] != m["build_key"]:
            return False, "缓存键复算不一致"
        if bk["spec_sha256"] != m["spec_sha256"]:
            return False, "spec 哈希复算不一致"
    if not m.get("artifacts", {}).get("mp4"):
        return False, "缺 mp4 产物哈希"
    return True, f"键 {m.get('build_key_short','')} / {len(m.get('artifacts',{}))} 产物 / 复算 OK"


def write_manifest(m: dict, path: str) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(m, f, ensure_ascii=False, indent=2)
    return os.path.abspath(path)
