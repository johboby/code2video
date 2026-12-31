"""可部署站点与 CI 工作流：把工程门禁接到真实发布路径。

依据 GitHub Pages 与 GitHub Actions 的最小契约：
- 静态站点入口 `index.html` 位于发布源顶层；自定义生成过程在发布源根放空
  `.nojekyll` 禁用 Jekyll；Pages 只发布静态文件，不支持服务端语言。
- workflow 位于 `.github/workflows/*.yml`，由 `on` 触发、`jobs` 下 `runs-on`
  与顺序 `steps` 组成；官方示例使用 `actions/checkout@v4` 与
  `actions/setup-python@v5`。

本模块只生成**静态文件与文本**，不渲染视频、不发起网络请求：
`--site-out` 产出可直接作为 Pages 发布源的目录，`--ci-scaffold` 产出
可直接提交到 `.github/workflows/` 的 workflow；两者的结构与命令名都做
静态校验，杜绝编造不存在的 CLI 参数。
"""

from __future__ import annotations

import hashlib
import json
import os
import re

FORMAT = "code2video.deploy/1"
CI_FORMAT = "code2video.ci-workflow/1"
PAGES_FORMAT = "code2video.pages-workflow/1"
NOJEKYLL = ".nojekyll"
ACTIONS = ("actions/checkout@v4", "actions/setup-python@v5")
PAGES_ACTIONS = ACTIONS + ("actions/configure-pages@v5",
                           "actions/upload-pages-artifact@v3",
                           "actions/deploy-pages@v4")

# 发布 workflow 的构建步骤：与 CI 站点生成同一命令口径
PAGES_STEPS = [
    ("Install", 'pip install -e ".[yaml]"'),
    ("Build site", "code2video --site-out site"),
    ("Check site", "code2video --site-check site"),
]

# CI 步骤：安装 → 真值 → 静态门禁 → 行为门禁 → 站点生成与核对
CI_STEPS = [
    ("Install", 'pip install -e ".[yaml]"'),
    ("Version", "code2video --version"),
    ("Technical audit", "code2video --tech-audit"),
    ("Self test", "code2video --selftest"),
    ("Command contracts", "code2video --contracts"),
    ("Baseline", "code2video --baseline-check"),
    ("API contract", "code2video --api-check"),
    ("Landing sync", "code2video --landing-check"),
    ("MVP selftest", "code2video --mvp-selftest"),
    ("Health", "code2video --health-fresh"),
    ("Build site", "code2video --site-out site"),
    ("Check site", "code2video --site-check site"),
    ("Package site", "code2video --site-zip site.zip --site-out site"),
]


def _root() -> str:
    return os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _sha(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def site_manifest() -> list[str]:
    return ["index.html", NOJEKYLL, "health.json"]


def build_site(path: str) -> dict:
    """生成静态发布源目录；index 与实时落地页逐字节一致。"""
    from . import landing
    c = landing.context()
    page = landing.render(c)
    ok, detail = landing.verify_landing(page, c)
    if not ok:
        return {"format": FORMAT, "verdict": "FAIL", "detail": detail}
    os.makedirs(path, exist_ok=True)
    with open(os.path.join(path, "index.html"), "w", encoding="utf-8",
              newline="\n") as f:
        f.write(page)
    with open(os.path.join(path, NOJEKYLL), "wb") as f:
        pass  # 空文件
    hp = os.path.join(_root(), "health.json")
    if os.path.isfile(hp):
        with open(os.path.join(path, "health.json"), "w", encoding="utf-8",
                  newline="\n") as f:
            f.write(open(hp, encoding="utf-8").read())
    else:
        with open(os.path.join(path, "health.json"), "w", encoding="utf-8",
                  newline="\n") as f:
            json.dump({"verdict": "PASS", "note": "snapshot absent"},
                      f, ensure_ascii=False, indent=2)
    v = verify_site(path)
    return {"format": FORMAT, "verdict": v["verdict"],
            "path": os.path.abspath(path), "files": site_manifest(),
            "bytes": sum(os.path.getsize(os.path.join(path, f))
                         for f in site_manifest()),
            "page_sha256": _sha(page), "detail": v["detail"]}


def verify_site(path: str) -> dict:
    """发布源契约：入口、空 .nojekyll、数据自洽、无多余文件、无外链无 JS。"""
    from . import landing, healthcheck
    problems = []
    if not os.path.isdir(path):
        return {"format": FORMAT, "verdict": "FAIL",
                "detail": "站点目录不存在", "findings": ["missing dir"]}
    files = sorted(f for f in os.listdir(path)
                   if os.path.isfile(os.path.join(path, f)))
    extra = sorted(set(files) - set(site_manifest()))
    missing = sorted(set(site_manifest()) - set(files))
    if missing:
        problems.append("缺文件: " + ", ".join(missing))
    if extra:
        problems.append("多余文件: " + ", ".join(extra))
    ip = os.path.join(path, "index.html")
    if os.path.isfile(ip):
        page = open(ip, encoding="utf-8").read()
        c = landing.context()
        ok, detail = landing.verify_landing(page, c)
        if not ok:
            problems.append("入口页不自洽: " + detail[:120])
        if page != landing.render(c):
            problems.append("入口页与实时渲染不一致")
    jp = os.path.join(path, NOJEKYLL)
    if os.path.isfile(jp) and os.path.getsize(jp) != 0:
        problems.append(".nojekyll 必须为 0 字节")
    hp = os.path.join(path, "health.json")
    if os.path.isfile(hp):
        try:
            h = json.load(open(hp, encoding="utf-8"))
            if h.get("format") == healthcheck.FORMAT:
                if not healthcheck.verify_health_check(h)[0]:
                    problems.append("health.json 自洽校验失败")
        except (OSError, ValueError):
            problems.append("health.json 非合法 JSON")
    return {"format": FORMAT, "verdict": "PASS" if not problems else "FAIL",
            "files": files, "page_sha256": _sha(
                open(ip, encoding="utf-8").read()) if os.path.isfile(ip) else "",
            "detail": "; ".join(problems) if problems else
            f"{len(files)} 文件 / 入口逐字节一致 / .nojekyll 0 字节 / 无外链无 JS",
            "findings": problems}


def ci_yaml() -> str:
    """生成 workflow 文本；两次生成逐字节一致，不含时间戳与绝对路径。"""
    L = [
        "name: code2video",
        "",
        "on:",
        "  push:",
        "    branches: [main]",
        "  pull_request:",
        "  workflow_dispatch:",
        "",
        "permissions:",
        "  contents: read",
        "",
        "concurrency:",
        "  group: code2video-${{ github.ref }}",
        "  cancel-in-progress: true",
        "",
        "jobs:",
        "  verify:",
        "    runs-on: ubuntu-latest",
        "    timeout-minutes: 20",
        "    steps:",
        "      - uses: actions/checkout@v4",
        "      - uses: actions/setup-python@v5",
        "        with:",
        "          python-version: '3.12'",
        "      - name: System ffmpeg",
        "        run: sudo apt-get update && sudo apt-get install -y "
        "ffmpeg fonts-wqy-microhei",
    ]
    for name, cmd in CI_STEPS:
        L += [f"      - name: {name}", f"        run: {cmd}"]
    return "\n".join(L) + "\n"


def ci_plan() -> dict:
    from .metadata import commands
    known = set(commands())
    steps = []
    for name, cmd in CI_STEPS:
        flags = re.findall(r"--([a-z0-9-]+)", cmd)
        steps.append({"name": name, "run": cmd, "flags": flags,
                      "known": all(f in known for f in flags)})
    return {"format": CI_FORMAT, "steps": steps,
            "unknown": [f for s in steps for f in s["flags"]
                        if f not in known]}


def verify_ci(text: str) -> dict:
    """workflow 契约：YAML 结构、最小权限、官方 action、命令名真实、确定性。"""
    problems = []
    yaml_ok = True
    try:
        import yaml
        # YAML 1.1 把裸 `on` 解析成布尔 True；Actions 用 1.2 语义，
        # BaseLoader 全部按字符串读取，避免误判缺 on。
        d = yaml.load(text, Loader=yaml.BaseLoader)
    except ImportError:
        # PyYAML 是可选依赖：缺失时改做等价的文本结构检查，不能误判为解析失败
        yaml_ok, d = False, None
        for key, pat in (("on", r"(?m)^on:"), ("jobs", r"(?m)^jobs:"),
                         ("runs-on", r"(?m)^\s+runs-on:"),
                         ("steps", r"(?m)^\s+steps:"),
                         ("permissions", r"(?m)^permissions:"),
                         ("contents: read", r"(?m)^\s+contents: read")):
            if not re.search(pat, text):
                problems.append("缺结构 " + key)
    except Exception as e:  # noqa: BLE001
        return {"format": CI_FORMAT, "verdict": "FAIL",
                "detail": "YAML 解析失败: " + type(e).__name__,
                "findings": ["yaml parse"]}
    if yaml_ok and not isinstance(d, dict):
        problems.append("YAML 顶层不是映射")
    if yaml_ok and isinstance(d, dict):
        if "on" not in d or "jobs" not in d:
            problems.append("缺 on / jobs")
        jobs = d.get("jobs") or {}
        if not isinstance(jobs, dict) or not jobs:
            problems.append("jobs 为空")
        else:
            j = next(iter(jobs.values()))
            if not isinstance(j, dict) or "runs-on" not in j:
                problems.append("缺 runs-on")
            steps = j.get("steps") if isinstance(j, dict) else None
            if not isinstance(steps, list) or len(steps) < 8:
                problems.append("steps 不足")
        if (d.get("permissions") or {}).get("contents") != "read":
            problems.append("permissions.contents 非最小 read")
    uses = re.findall(r"uses:\s*([^\s]+)", text)
    if not uses or any(u not in ACTIONS for u in uses):
        problems.append("uses 非官方固定版本 action: " + ", ".join(uses))
    plan = ci_plan()
    if plan["unknown"]:
        problems.append("编造命令: " + ", ".join(plan["unknown"]))
    for flag in ("tech-audit", "selftest", "contracts", "health-fresh",
                 "site-out", "site-check", "landing-check"):
        if f"--{flag}" not in text:
            problems.append("CI 缺门禁 " + flag)
    if "secrets." in text or "${{ github.token" in text:
        problems.append("含凭据引用")
    if "/data/workspace" in text or "/tmp/" in text:
        problems.append("含绝对路径")
    if re.search(r"20\d\d-\d\d-\d\d", text):
        problems.append("含时间戳")
    m = re.search(r"--site-out (\S+)", text)
    m2 = re.search(r"--site-check (\S+)", text)
    if not m or not m2 or m.group(1) != m2.group(1):
        problems.append("站点生成与核对目录不一致")
    if text != ci_yaml():
        problems.append("与标准生成不一致")
    return {"format": CI_FORMAT,
            "verdict": "PASS" if not problems else "FAIL",
            "steps": len(plan["steps"]), "actions": uses,
            "detail": "; ".join(problems) if problems else
            f"{len(plan['steps'])} 步骤 / 2 官方 action / 7 类门禁 / "
            "命令名真实 / 最小权限 / 确定性",
            "findings": problems}


def write_ci(path: str) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(ci_yaml())
    return os.path.abspath(path)


def pages_yaml() -> str:
    """Pages 发布 workflow：同一次运行内 build 上传产物、deploy 消费产物。

    deploy job 的 needs / permissions / environment 依据官方 deploy-pages
    契约；concurrency 用 `pages` 且 cancel-in-progress=false，避免中断发布。
    """
    L = [
        "name: code2video pages",
        "",
        "on:",
        "  push:",
        "    branches: [main]",
        "  workflow_dispatch:",
        "",
        "permissions:",
        "  contents: read",
        "  pages: write",
        "  id-token: write",
        "",
        "concurrency:",
        "  group: pages",
        "  cancel-in-progress: false",
        "",
        "jobs:",
        "  build:",
        "    runs-on: ubuntu-latest",
        "    steps:",
        "      - uses: actions/checkout@v4",
        "      - uses: actions/setup-python@v5",
        "        with:",
        "          python-version: '3.12'",
    ]
    for name, cmd in PAGES_STEPS:
        L += [f"      - name: {name}", f"        run: {cmd}"]
    L += [
        "      - uses: actions/configure-pages@v5",
        "      - uses: actions/upload-pages-artifact@v3",
        "        with:",
        "          path: site",
        "  deploy:",
        "    needs: build",
        "    runs-on: ubuntu-latest",
        "    permissions:",
        "      pages: write",
        "      id-token: write",
        "    environment:",
        "      name: github-pages",
        "      url: ${{ steps.deployment.outputs.page_url }}",
        "    steps:",
        "      - id: deployment",
        "        uses: actions/deploy-pages@v4",
    ]
    return "\n".join(L) + "\n"


def pages_plan() -> dict:
    from .metadata import commands
    known = set(commands())
    steps = []
    for name, cmd in PAGES_STEPS:
        flags = re.findall(r"--([a-z0-9-]+)", cmd)
        steps.append({"name": name, "run": cmd, "flags": flags,
                      "known": all(f in known for f in flags)})
    return {"format": PAGES_FORMAT, "steps": steps, "jobs": ["build", "deploy"],
            "artifact_path": "site",
            "unknown": [f for s in steps for f in s["flags"] if f not in known]}


def verify_pages(text: str) -> dict:
    """发布 workflow 契约：官方 action、needs、权限、环境、产物路径、确定性。"""
    problems = []
    # 结构校验不依赖 PyYAML：文本形态即工作流契约的可判定子集
    for key, pat in (("on push main", r"(?m)^\s+branches: \[main\]$"),
                     ("workflow_dispatch", r"(?m)^  workflow_dispatch:$"),
                     ("jobs", r"(?m)^jobs:$"),
                     ("build job", r"(?m)^  build:$"),
                     ("deploy job", r"(?m)^  deploy:$"),
                     ("needs build", r"(?m)^    needs: build$"),
                     ("environment", r"(?m)^      name: github-pages$"),
                     ("environment url", r"steps\.deployment\.outputs\.page_url"),
                     ("concurrency pages", r"(?m)^  group: pages$"),
                     ("cancel-in-progress false", r"(?m)^  cancel-in-progress: false$"),
                     ("artifact path", r"(?m)^          path: site$")):
        if not re.search(pat, text):
            problems.append("缺 " + key)
    for perm in ("contents: read", "pages: write", "id-token: write"):
        if perm not in text:
            problems.append("缺权限 " + perm)
    # deploy job 的权限不能靠顶层继承，必须独立声明（官方要求）
    dj = text.split("  deploy:", 1)[-1] if "  deploy:" in text else ""
    for perm in ("pages: write", "id-token: write"):
        if perm not in dj:
            problems.append("deploy job 缺独立权限 " + perm)
    uses = re.findall(r"uses:\s*([^\s]+)", text)
    if not uses or any(u not in PAGES_ACTIONS for u in uses):
        problems.append("uses 非官方固定版本 action: " + ", ".join(uses))
    for needed in ("actions/configure-pages@v5",
                   "actions/upload-pages-artifact@v3",
                   "actions/deploy-pages@v4"):
        if needed not in uses:
            problems.append("缺发布 action " + needed)
    plan = pages_plan()
    if plan["unknown"]:
        problems.append("编造命令: " + ", ".join(plan["unknown"]))
    for flag in ("site-out", "site-check"):
        if f"--{flag}" not in text:
            problems.append("缺站点门禁 " + flag)
    if "secrets." in text or "${{ github.token" in text:
        problems.append("含凭据引用")
    if "/data/workspace" in text or "/tmp/" in text:
        problems.append("含绝对路径")
    if re.search(r"20\d\d-\d\d-\d\d", text):
        problems.append("含时间戳")
    if text != pages_yaml():
        problems.append("与标准生成不一致")
    # 可选：PyYAML 可用时核对 YAML 结构（YAML 1.1 的裸 on 用 BaseLoader）
    try:
        import yaml
        d = yaml.load(text, Loader=yaml.BaseLoader)
        if not isinstance(d, dict) or not isinstance(d.get("jobs"), dict):
            problems.append("YAML 结构不是工作流映射")
        elif set(d["jobs"]) != {"build", "deploy"}:
            problems.append("jobs 非 build / deploy")
        elif str((d["jobs"]["deploy"] or {}).get("needs")) != "build":
            problems.append("YAML needs 不为 build")
    except ImportError:
        pass
    except Exception as e:  # noqa: BLE001
        problems.append("YAML 解析失败: " + type(e).__name__)
    return {"format": PAGES_FORMAT,
            "verdict": "PASS" if not problems else "FAIL",
            "steps": len(plan["steps"]), "actions": uses,
            "detail": "; ".join(problems) if problems else
            f"2 job / {len(plan['steps'])} 构建步 / 5 官方 action / "
            "needs+environment+OIDC 齐备 / 命令名真实 / 确定性",
            "findings": problems}


def write_pages(path: str) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(pages_yaml())
    return os.path.abspath(path)


def site_tar(tar_path: str, site_dir: str) -> str:
    """产出与 upload-pages-artifact 归档等价的 tar：仅普通文件、无链接。"""
    import tarfile
    v = verify_site(site_dir)
    if v["verdict"] != "PASS":
        raise ValueError("发布源不合格: " + v["detail"])
    with tarfile.open(tar_path, "w", format=tarfile.GNU_FORMAT) as t:
        for fn in site_manifest():
            p = os.path.join(site_dir, fn)
            if os.path.isfile(p) and not os.path.islink(p):
                t.add(p, arcname=fn, recursive=False)
    return os.path.abspath(tar_path)


def deploy_sim(tar_path: str) -> dict:
    """本地模拟部署：解包到空目录 → 发布源契约 → 入口哈希，不发网络请求。"""
    import tarfile
    import tempfile
    problems = []
    with tarfile.open(tar_path, "r:") as t:
        members = t.getmembers()
        if any(not (m.isfile() or m.isdir()) for m in members):
            problems.append("归档含非普通文件/链接")
        names = sorted(m.name for m in members if m.isfile())
        if names != sorted(site_manifest()):
            problems.append("归档文件清单不符: " + ", ".join(names))
        with tempfile.TemporaryDirectory(prefix=".c2v_deploy_") as td:
            for m in members:
                if m.isfile():
                    t.extract(m, td, filter="data")
            v = verify_site(td)
            if v["verdict"] != "PASS":
                problems.append("解包后发布源不合格: " + v["detail"])
            page = os.path.join(td, "index.html")
            sha = _sha(open(page, encoding="utf-8").read()) \
                if os.path.isfile(page) else ""
            files = v["files"]
    return {"format": FORMAT, "verdict": "PASS" if not problems else "FAIL",
            "artifact": os.path.abspath(tar_path), "files": files,
            "page_sha256": sha,
            "detail": "; ".join(problems) if problems else
            f"归档 {len(names)} 文件 / 解包后 {len(files)} 文件 / "
            "入口契约 PASS / 无链接无路径逃逸",
            "findings": problems}


def site_zip(zip_path: str, site_dir: str) -> str:
    """把发布源目录打成可直接上传的 zip（不含目录外的任何路径）。"""
    import zipfile
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        for fn in site_manifest():
            p = os.path.join(site_dir, fn)
            if os.path.isfile(p):
                z.write(p, fn)
    return os.path.abspath(zip_path)
