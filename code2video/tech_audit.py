"""技术体检：把「成片质量门禁」的思路搬到「工程自身质量」。

`--tech-audit` 不渲染、不产视频，只对引擎做若干维度的可复算检查：
模块导入、静态卫生、元数据真值、能力清单诚实性、文档一致性、格式契约、
环境依赖、公开 API 面、报告自身确定性。

**为什么需要它**：此前 `__version__` / `quality_checks` / `tools` / 文档数字全是
手写常量。实测发现能力清单 67 个「工具」里 19 个没有对应 CLI 参数——清单在虚报。
`metadata.py` 把真值改为从 AST 与 argparse 推导，本模块负责盯住真值与文档、
产物、清单之间不再漂移。

设计约束：
- 纯离线、不触碰渲染器、不依赖成片文件；
- 输出不含时间戳与绝对路径（工程内相对路径），同版本同仓库逐字节可复算；
- 每个维度给 findings 明细，失败即退出码 2。
"""

from __future__ import annotations

import ast
import hashlib
import importlib
import glob
import importlib
import json
import os
import re
import subprocess
import sys

def _clean_exc(e: Exception) -> str:
    """异常文本里的绝对路径会破坏体检报告的可移植性/确定性，统一归一化。"""
    s = f"{type(e).__name__}: {e}"
    s = s.replace(_root(), "<root>")
    s = re.sub(r"(/[A-Za-z0-9_.\-]+){2,}/", "<path>/", s)
    return s


FORMAT = "code2video.tech-audit/1"


def _root() -> str:
    return os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(
        obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        default=str).encode()).hexdigest()


def _dim(name, ok, detail, findings=None, advisories=None) -> dict:
    return {"name": name, "pass": bool(ok), "detail": detail,
            "findings": findings or [], "advisories": advisories or []}


# ---------- D1 模块导入完整性 ----------

def _modules() -> list[str]:
    d = os.path.join(_root(), "code2video")
    return sorted(f[:-3] for f in os.listdir(d)
                  if f.endswith(".py") and not f.startswith("_"))


def d1_imports() -> dict:
    mods = _modules()
    bad = []
    for m in mods:
        try:
            importlib.import_module("code2video." + m)
        except Exception as e:  # noqa: BLE001
            bad.append(f"{m}: {_clean_exc(e)}")
    # __main__.py 导入即执行 main() 属 CLI 入口设计，显式登记而非误报
    entry = os.path.join(_root(), "code2video", "__main__.py")
    side_effect = os.path.isfile(entry) and "main()" in open(entry, encoding="utf-8").read()
    return _dim("模块导入完整性", not bad,
                f"{len(mods)} 个模块全部可导入；__main__ 入口副作用="
                f"{side_effect}（CLI 入口设计，已从扫描排除）", bad)


# ---------- D2 静态卫生 ----------

def d2_static() -> dict:
    root, findings, advisories = _root(), [], []
    py = sorted(os.path.join("code2video", f) for f in
                os.listdir(os.path.join(root, "code2video")) if f.endswith(".py"))
    for rel in py:
        p = os.path.join(root, rel)
        try:
            t = ast.parse(open(p, encoding="utf-8").read())
        except SyntaxError as e:
            findings.append(f"{rel}: 语法错 {_clean_exc(e)}")
            continue
        top = {}
        for n in t.body:
            if isinstance(n, ast.ImportFrom) and n.level and n.module:
                for a in n.names:
                    top[a.asname or a.name] = n.lineno
        # 精确口径：只看 CLI 主函数作用域内，分支导入是否遮蔽模块顶部同名全局
        for fn in (n for n in t.body if isinstance(n, ast.FunctionDef)):
            if fn.name != "_main":
                continue
            for n in ast.walk(fn):
                if isinstance(n, ast.ImportFrom) and n.level and n.module:
                    for a in n.names:
                        k = a.asname or a.name
                        if k in top:
                            findings.append(
                                f"{rel}:{n.lineno} _main 内导入 {k} 遮蔽顶部第 {top[k]} 行")
        # 未使用的顶层相对导入；__init__.py 是再导出面，按 __all__ 豁免
        reexport = set()
        for n in t.body:
            if isinstance(n, ast.Assign) and any(
                    isinstance(x, ast.Name) and x.id == "__all__" for x in n.targets):
                if isinstance(n.value, (ast.List, ast.Tuple)):
                    reexport = {e.value for e in n.value.elts
                                if isinstance(e, ast.Constant)
                                and isinstance(e.value, str)}
        # 字符串常量也算引用（__all__ / getattr 动态名）；未用导入只作建议，
        # 不判失败——真正会造成 UnboundLocalError 的是 _main 内遮蔽。
        used = {n.id for n in ast.walk(t) if isinstance(n, ast.Name)}
        used |= {n.value for n in ast.walk(t) if isinstance(n, ast.Constant)
                 and isinstance(n.value, str)}
        for k, ln in top.items():
            if k not in used and k not in reexport and k != "*":
                advisories.append(f"{rel}:{ln} 顶层导入 {k} 未被引用")
    return _dim("静态卫生与导入遮蔽", not findings,
                f"AST 解析 {len(py)} 个模块，_main 作用域内零遮蔽；"
                f"{len(advisories)} 条未用导入建议（不阻断）", findings,
                advisories)


# ---------- D3 元数据真值 ----------

def d3_metadata() -> dict:
    from . import metadata as md
    t = md.truth()
    findings = []
    # 自检模块可导入且入口可调用；**不运行自检**（自检契约会调用 audit，
    # 运行即形成 run_selftest → d3 → run_selftest 递归）
    from . import selftest as _st
    if not callable(getattr(_st, "run_selftest", None)):
        findings.append("selftest.run_selftest 不可调用")
    if len(t["selftest_names"]) != t["selftests"]:
        findings.append("自检名清单与自检数不一致")
    # 基准验收报告（工程包自带）与 AST 检查名一致
    base = os.path.join(_root(), "examples", "product_delivery", "verify.json")
    if os.path.isfile(base):
        v = json.load(open(base, encoding="utf-8"))
        if v.get("total") != t["quality_checks"]:
            findings.append(f"验收数 AST={t['quality_checks']} 基准报告={v.get('total')}")
        got = [c["check"] for c in v.get("checks", [])]
        if set(got) != set(t["check_names"]):
            findings.append("验收检查名集合与基准报告不一致")
        # AST walk 不保证运行时执行顺序，只核对集合，顺序不判失败
    else:
        findings.append("缺基准 verify.json，无法交叉核对")
    # cli.py 里不得残留手写计数
    cli = open(os.path.join(_root(), "code2video", "cli.py"), encoding="utf-8").read()
    if re.search(r'"quality_checks"\s*:\s*\d+', cli):
        findings.append("cli.py 仍残留手写 quality_checks 常量")
    if re.search(r'"tools"\s*:\s*\[', cli):
        findings.append("cli.py 仍残留手写 tools 列表")
    return _dim("元数据单一真源自洽", not findings,
                f"v{t['version']} / {t['quality_checks']} 检查 / {t['selftests']} 自检 / "
                f"{t['command_count']} 命令 / {t['capability_count']} 能力标记", findings)


# ---------- D4 能力清单诚实性 ----------

def d4_capabilities() -> dict:
    from .metadata import export_capabilities, truth
    c, t = export_capabilities(), truth()
    findings = []
    ghost = [x for x in c["tools"] if x not in c["commands"]]
    if ghost:
        findings.append("tools 中存在无对应 CLI 参数的虚报: " + ", ".join(ghost))
    overlap = sorted(set(t["capability_markers"]) & set(c["commands"]))
    if overlap:
        findings.append("能力标记与真实命令重名: " + ", ".join(overlap))
    if not c["scenes"] or not c["recipes"] or not c["aspects"]:
        findings.append("场景/配方/画幅清单为空")
    if c.get("version") != t["version"]:
        findings.append("能力清单版本与真值不一致")
    return _dim("能力清单诚实性", not findings,
                f"{len(c['tools'])} 工具全部有对应命令 / {len(c['capability_markers'])} "
                f"个概念标记独立登记 / 零虚报", findings)


# ---------- D5 文档一致性 ----------

def d5_docs() -> dict:
    from .metadata import truth
    t = truth()
    findings, exempt, historical = [], 0, []
    root = _root()
    # 覆盖工程内全部 Markdown；研究报告里的「38 项验收」是 v1.0 前的分析语境，
    # 强行改数字会篡改研究结论，因此按文件显式登记为历史豁免而非判失败。
    docs = ["README.md", "PRODUCT.md"]
    for base, _, names in os.walk(root):
        if any(x in base for x in (os.sep + "node_modules", os.sep + ".")):
            continue
        for n in sorted(names):
            if n.endswith(".md"):
                rel = os.path.relpath(os.path.join(base, n), root)
                if rel not in docs:
                    docs.append(rel)
    research = {d for d in docs if d.startswith("docs" + os.sep)
                and ("研究" in d or "范式" in d)}
    for fn in docs:
        p = os.path.join(root, fn)
        if not os.path.isfile(p):
            findings.append(f"缺 {fn}")
            continue
        s = open(p, encoding="utf-8").read()
        vers = set(re.findall(r"v(\d+\.\d+\.\d+)", s))
        stale = [v for v in vers if v != t["version"]]
        if stale and fn not in research:
            findings.append(f"{fn} 含过时版本号 {stale}（当前 {t['version']}）")
        elif stale:
            historical.append(f"{fn}: v{','.join(sorted(stale))}")
        for line in s.splitlines():
            # 历史版本叙述中的「当时共 N 项」不应当作当前声明，显式豁免并计数
            if "当时" in line:
                if re.search(r"\d+\s*项", line):
                    exempt += 1
                continue
            if fn in research:
                if re.search(r"\d+\s*项", line):
                    exempt += 1
                continue  # 研究文档的当时态计数整体豁免
            for pat, label, want in (
                    (r"(\d+)\s*项离线自检", "自检数", t["selftests"]),
                    (r"(\d+)\s*项硬检查", "检查数", t["quality_checks"]),
                    (r"(\d+)\s*项成片验收", "检查数", t["quality_checks"])):
                for m in re.finditer(pat, line):
                    if int(m.group(1)) != want:
                        findings.append(f"{fn} {label} 写 {m.group(1)}，真值 {want}")
    # 模块 docstring 里的「当前态」数量声明也纳入核对（历史叙述豁免）
    for fn in sorted(glob.glob(os.path.join(root, "code2video", "*.py"))):
        try:
            doc = ast.get_docstring(ast.parse(open(fn, encoding="utf-8").read())) or ""
        except Exception:  # noqa: BLE001
            continue
        lines = doc.splitlines()
        line = (lines[0] if lines else "") + " " + " ".join(lines[1:4])
        if "当时" in line:
            continue
        m = re.search(r"(\d+)\s*项成片验收", line)
        if m and int(m.group(1)) != t["quality_checks"]:
            findings.append(os.path.basename(fn) + " docstring 检查数 "
                            + m.group(1) + "，真值 " + str(t["quality_checks"]))
    return _dim("文档数字与版本一致性", not findings,
                f"{len(docs)} 份文档对齐 v{t['version']} / {t['quality_checks']} 检查 / "
                f"{t['selftests']} 自检 / 历史语境豁免 {exempt} 行 / "
                f"研究文档 {len(historical)} 份显式登记", findings,
                ["研究文档历史版本声明: " + x for x in historical])


# ---------- D6 格式契约 ----------

def d6_formats() -> dict:
    from . import (standards, buildgraph, ir, product_build, review_deck,
                   product_batch, alignment, paradigm)
    pairs = [
        ("standards.FORMAT", standards.FORMAT),
        ("buildgraph.FORMAT", buildgraph.FORMAT),
        ("ir.SCHEMA_VERSION", ir.SCHEMA_VERSION),
        ("product_build.FORMAT", product_build.FORMAT),
        ("review_deck.FORMAT", review_deck.FORMAT),
        ("product_batch.FORMAT", product_batch.FORMAT),
        ("alignment.FORMAT", alignment.FORMAT),
        ("paradigm.FORMAT", paradigm.FORMAT),
    ]
    findings = [f"{k} 未声明" for k, v in pairs if not str(v).startswith("code2video.")]
    expected = {
        "gate.json": standards.FORMAT,
        "build_manifest.json": buildgraph.FORMAT,
        "ir.json": ir.SCHEMA_VERSION,
        "delivery.json": product_build.FORMAT,
        "paradigms.json": paradigm.FORMAT,
    }
    d = os.path.join(_root(), "examples", "product_delivery")
    checked = 0
    for fn, want in expected.items():
        p = os.path.join(d, fn)
        if not os.path.isfile(p):
            findings.append(f"样例交付缺 {fn}")
            continue
        doc = json.load(open(p, encoding="utf-8"))
        got = doc.get("format", doc.get("schema_version"))
        if got != want:
            findings.append(f"{fn} format={got!r} 应为 {want!r}")
        checked += 1
    return _dim("格式契约与产物一致", not findings,
                f"{len(pairs)} 个模块常量 / {checked} 份样例产物交叉核对", findings)


def stdlib_names() -> set:
    import sys
    return set(sys.stdlib_module_names) | {"__future__"}


# ---------- D7 环境依赖 ----------

def d7_environment() -> dict:
    findings, env = [], {}
    for cmd in ("ffmpeg", "ffprobe"):
        try:
            v = subprocess.check_output([cmd, "-version"], text=True,
                                       stderr=subprocess.STDOUT).splitlines()[0]
            env[cmd] = v.strip()[:80]
        except Exception:  # noqa: BLE001
            findings.append(f"缺必需外部命令 {cmd}")
            env[cmd] = "MISSING"
    # import 名 → PyPI 名；只为跨名映射服务，声明本身从 pyproject 动态读取
    pip_name = {"PIL": "Pillow", "yaml": "PyYAML", "edge_tts": "edge-tts",
                "pypinyin": "pypinyin", "scipy": "scipy",
                "pygments": "Pygments", "numpy": "numpy",
                "matplotlib": "matplotlib"}
    import ast as _ast
    declared = set()
    ptoml = os.path.join(_root(), "pyproject.toml")
    if os.path.isfile(ptoml):
        try:
            import tomllib as _tl
            deps = _tl.load(open(ptoml, "rb"))["project"]["dependencies"]
            declared = {str(d).split(">=")[0].split("==")[0].strip().lower()
                        for d in deps}
        except Exception as e:  # noqa: BLE001
            findings.append("pyproject.toml 依赖解析失败: " + type(e).__name__)
    # AST 顶层硬导入（不在 try 内的）必须全部有声明，杜绝「本机预装所以没暴露」
    hard = set()
    for fn in sorted(glob.glob(os.path.join(_root(), "code2video", "*.py"))):
        tree = _ast.parse(open(fn, encoding="utf-8").read())
        for node in tree.body:
            if isinstance(node, _ast.Try):
                continue
            targets = []
            if isinstance(node, _ast.Import):
                targets = [a.name.split(".")[0] for a in node.names]
            elif isinstance(node, _ast.ImportFrom) and node.module and node.level == 0:
                targets = [node.module.split(".")[0]]
            for m in targets:
                if m not in stdlib_names() and m != "code2video":
                    hard.add(m)
    req = tuple(sorted(hard))
    for m in req:
        if pip_name.get(m, m).lower() not in declared:
            findings.append(f"硬导入未声明依赖: {m} → {pip_name.get(m, m)}")
    opt = ("pypinyin", "yaml", "edge_tts")
    for k in req + opt:
        try:
            m = importlib.import_module(k)
            env[k] = getattr(m, "__version__", "available")
        except Exception:  # noqa: BLE001
            env[k] = "absent"
            if k in req:
                findings.append(f"缺必需 Python 包 {k}")
    from .buildgraph import font_files
    fonts = font_files()
    env["fonts"] = len(fonts)
    if not fonts:
        findings.append("未找到中文字体候选")
    req_txt = os.path.join(_root(), "requirements.txt")
    if not os.path.isfile(req_txt):
        findings.append("缺 requirements.txt 依赖声明")
    else:
        rdecl = {l.split(">=")[0].split("==")[0].strip().lower()
                 for l in open(req_txt, encoding="utf-8")
                 if l.strip() and not l.startswith("#")}
        for m in req:
            k = pip_name.get(m, m).lower()
            if k not in rdecl:
                findings.append(f"requirements.txt 缺 {k}")
    return _dim("环境与依赖完备性", not findings,
                f"ffmpeg/ffprobe 就绪 / 硬导入 {len(req)} 项已声明 / 可选包 "
                f"{sum(1 for k in opt if env[k] != 'absent')}/{len(opt)} / "
                f"字体候选 {env['fonts']}", findings)


# ---------- D8 公开 API 面 ----------

def d8_api() -> dict:
    import code2video
    findings = []
    names = list(getattr(code2video, "__all__", []))
    if not names:
        findings.append("__all__ 未声明")
    for n in names:
        if not hasattr(code2video, n):
            findings.append(f"__all__ 声明的 {n} 不可获取")
    import inspect
    callables = sum(1 for n in names if callable(getattr(code2video, n, None)))
    # 入口模块不应被误当普通库导入（已知设计，仅登记）
    entry = os.path.join(_root(), "code2video", "__main__.py")
    entry_ok = os.path.isfile(entry) and "main()" in open(entry, encoding="utf-8").read()
    return _dim("公开 API 面", not findings,
                f"__all__ {len(names)} 项全部可取，{callables} 个可调用；"
                f"入口模块副作用={entry_ok}", findings)


# ---------- D9 架构分层与依赖健康 ----------

def d9_architecture() -> dict:
    """静态依赖零环、合并环可解释、自动分层可复算。"""
    from .architecture import health, graph
    try:
        h = health()
        g = graph()
    except Exception as e:  # noqa: BLE001
        # 静态环本身可能让 import 期失败；体检必须能报出来而不是跟着崩
        return _dim("架构分层与依赖健康", False,
                    "依赖图构建失败（可能已出现 import 期循环）",
                    [_clean_exc(e)])
    findings = list(h["findings"])
    # 依赖图必须与体检报告同源：模块数与边数自洽
    if h["modules"] != len(g):
        findings.append("架构报告模块数与依赖图不一致")
    # 分层必须覆盖全部模块，不能有模块被漏掉
    covered = sum(len(v) for v in h["levels"].get("levels", {}).values())
    if covered != len(g):
        findings.append(f"分层覆盖 {covered}/{len(g)} 模块")
    return _dim("架构分层与依赖健康", not findings,
                f"{h['modules']} 模块 / {h['static_edges']} 静态边 / "
                f"{h['lazy_edges']} 延迟边 / 静态环 {len(h['static_cycles'])} / "
                f"合并环 {h['merged_cycles']} 全部可解释 / "
                f"{h['levels'].get('max_level',0)+1} 层 / "
                f"graph_sha={h['graph_sha256'][:12]}", findings)


# ---------- D10 命令契约矩阵 ----------

def d10_contracts() -> dict:
    """quick 模式：正向 0、负向 2、无裸异常栈、dry-run 零目录。"""
    from .contracts import run_contracts, verify_contracts
    c = run_contracts(quick=True)
    ok, detail = verify_contracts(c)
    findings = list(c["findings"])
    if not ok:
        findings.append("契约报告自洽失败: " + detail)
    return _dim("命令契约矩阵", not findings,
                f"{c['passed']}/{c['cases']} quick 契约 / 正向 {c['positive']} "
                f"负向 {c['negative']} / {detail}", findings)


# ---------- D11 黄金基线 ----------

def d11_baseline() -> dict:
    """命令输出内容不得悄悄漂移；quick 子集比对 + 基线自洽。"""
    from .baseline import (default_path, verify_baseline, capture, compare)
    path = default_path()
    findings = []
    if not os.path.isfile(path):
        return _dim("黄金基线无漂移", False, "缺 baseline.json",
                    ["先跑 --baseline-update"])
    base = json.load(open(path, encoding="utf-8"))
    ok, detail = verify_baseline(base)
    if not ok:
        findings.append("基线自洽失败: " + detail)
    cur = capture(quick=True)
    r = compare(cur, base, subset_ok=True)
    for d in r["drift"]:
        findings.append(f"{d['name']}: {d['kind']} 漂移 "
                        f"{d.get('before','')} → {d.get('after','')}")
    if r["missing_cases"]:
        findings.append("基线含 quick 未覆盖命令: " + ",".join(r["missing_cases"]))
    return _dim("黄金基线无漂移", not findings,
                f"{base['cases']} 条基线 / quick {cur['cases']} 条比对 / "
                f"{len(r['drift'])} 漂移 / {detail}", findings)


# ---------- D12 API 签名契约 ----------

def d12_api_contract() -> dict:
    """公开 API 不得有破坏性签名变更。"""
    from .api_contract import default_path, snapshot, compare, verify_snapshot
    path = default_path()
    if not os.path.isfile(path):
        return _dim("公开 API 签名契约", False, "缺 api_contract.json",
                    ["先跑 --api-update"])
    base = json.load(open(path, encoding="utf-8"))
    ok, detail = verify_snapshot(base)
    r = compare(snapshot(), base)
    findings = []
    if not ok:
        findings.append("快照自洽失败: " + detail)
    for b in r["breaking"]:
        findings.append(f"{b['name']}: {b['kind']}"
                        + (f" ({b.get('param','')})" if b.get("param") else ""))
    return _dim("公开 API 签名契约", not findings,
                f"{r['names']} 名字 / {r['callables']} 可调用 / "
                f"破坏性 {len(r['breaking'])} / 新增 {len(r['additive'])} / "
                f"{detail}", findings)


# ---------- D13 变更影响分析 ----------

def d13_impact() -> dict:
    """反向闭包正确、建议可解释、报告可复算。"""
    from .impact import analyze, verify_impact
    findings = []
    a = analyze(["metadata"])
    ok, detail = verify_impact(a)
    if not ok:
        findings.append("影响报告自洽失败: " + detail)
    for m in ("cli", "selftest", "tech_audit", "impact"):
        if m not in a["affected"]:
            findings.append(f"反向闭包漏了直接依赖者 {m}")
    if a["unknown"]:
        findings.append("已知模块被误判为未知: " + ",".join(a["unknown"]))
    if not a["recommend"] or not a["affected_commands"]:
        findings.append("影响面为空或建议缺失")
    b = analyze(["metadata"])
    if a["impact_sha256"] != b["impact_sha256"]:
        findings.append("影响报告不确定")
    u = analyze(["definitely_not_a_module"])
    if not u["unknown"] or u["affected_count"] != 0:
        findings.append("未知模块未被显式登记")
    return _dim("变更影响分析自洽", not findings,
                f"metadata → {a['affected_count']} 模块 / "
                f"{a['command_count']} 命令 / {len(a['recommend'])} 条建议 / "
                f"unknown 显式登记 / {detail}", findings)


# ---------- D14 工程健康聚合自洽 ----------

def d14_health_aggregation() -> dict:
    """统一总览的静态契约：门禁覆盖、预算键、篡改拦截。

    刻意**不调用 run_health()**：它内部会调用 audit()，调用即递归；
    且 quick 全量约 2 分钟，不适合放进体检。这里只核对聚合器的契约。
    """
    import ast as _ast
    from . import healthcheck as hc
    findings = []
    src = open(os.path.join(_root(), "code2video", "healthcheck.py"),
               encoding="utf-8").read()
    t = _ast.parse(src)
    gates = []
    for n in _ast.walk(t):
        if (isinstance(n, _ast.Call) and isinstance(n.func, _ast.Name)
                and n.func.id == "add" and n.args
                and isinstance(n.args[0], _ast.Constant)
                and isinstance(n.args[0].value, str)):
            gates.append(n.args[0].value)
    keys = set(hc.BUDGET) - {"total"}
    if set(gates) != keys:
        findings.append(f"预算键与聚合门禁不一致: 门禁={sorted(gates)} 预算={sorted(keys)}")
    if len(gates) < 7:
        findings.append(f"聚合门禁仅 {len(gates)} 套，疑似漏接")
    for fn in ("run_health", "verify_health_check", "markdown", "write_health"):
        if not callable(getattr(hc, fn, None)):
            findings.append(f"healthcheck.{fn} 不可调用")
    # 合成报告验证篡改拦截（不跑真实门禁）
    fake = {"format": hc.FORMAT, "verdict": "PASS", "gates": 7,
            "passed": 7, "failing": [], "first_failure": None,
            "mode": "quick", "version": "test", "summary": {},
            "advisories": [], "health_sha256": ""}
    import hashlib as _hl
    fake["health_sha256"] = _hl.sha256(json.dumps(
        {k: v for k, v in fake.items()
         if k not in ("health_sha256", "elapsed", "total_elapsed_sec", "budget", "advisories")},
        ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    ok, detail = hc.verify_health_check(fake)
    if not ok:
        findings.append("合成 PASS 报告自洽失败: " + detail)
    bad = dict(fake); bad["verdict"] = "FAIL"
    if hc.verify_health_check(bad)[0]:
        findings.append("结论与失败列表不符未被拦")
    bad2 = dict(fake); bad2["first_failure"] = "selftest"
    if hc.verify_health_check(bad2)[0]:
        findings.append("最先失败项不一致未被拦")
    bad3 = dict(fake); bad3["health_sha256"] = "0" * 64
    if hc.verify_health_check(bad3)[0]:
        findings.append("哈希篡改未被拦")
    md = hc.markdown(fake)
    if "工程健康总览" not in md or "| 门禁 |" not in md:
        findings.append("Markdown 总览结构缺失")
    return _dim("工程健康聚合自洽", not findings,
                f"{len(gates)} 套门禁 / {len(keys)} 预算键一致 / "
                f"format={hc.FORMAT} / 3 类篡改拦截 / 不递归调用 run_health",
                findings)


# ---------- D15 缓存契约 ----------

def d15_cache_contract() -> dict:
    """内容寻址缓存：键可复算、源码失效、投毒拦截、不进结论哈希。"""
    from . import gate_cache, healthcheck
    findings = []
    if gate_cache.FORMAT != "code2video.gate-cache/1":
        findings.append("缓存 FORMAT 不符")
    fp1 = gate_cache.source_fingerprint()
    fp2 = gate_cache.source_fingerprint()
    if fp1 != fp2:
        findings.append("源码指纹不确定")
    k1 = gate_cache.key(["--capabilities"], fp1)
    k2 = gate_cache.key(["--presets"], fp1)
    k3 = gate_cache.key(["--capabilities"], fp1)
    if k1 == k2 or k1 != k3:
        findings.append("缓存键未正确绑定 argv 或不可复算")
    env1 = gate_cache.environment_fingerprint()
    if env1 != gate_cache.environment_fingerprint():
        findings.append("环境指纹不确定")
    e = {"format": gate_cache.FORMAT, "fp": fp1, "argv": ["--x"],
         "exit": 0, "stdout": "ok", "stderr": "", "elapsed_sec": 1.0}
    e["entry_sha256"] = __import__("hashlib").sha256(json.dumps(
        {k: v for k, v in e.items() if k != "entry_sha256"},
        ensure_ascii=False, sort_keys=True,
        separators=(",", ":")).encode()).hexdigest()
    if not gate_cache.valid_entry(e):
        findings.append("合法条目被判无效")
    bad = dict(e); bad["exit"] = 2
    if gate_cache.valid_entry(bad):
        findings.append("篡改退出码未被拦")
    ok, detail = gate_cache.verify_cache({"a": e})
    if not ok:
        findings.append("合法缓存文件自洽失败: " + detail)
    if gate_cache.verify_cache({"a": bad})[0]:
        findings.append("坏条目未被拦")
    if gate_cache.verify_cache({"a": e, "b": {**e, "fp": "other"}})[0]:
        findings.append("混入多指纹未被拦")
    # 整体健康缓存：只缓存 PASS、篡改拦截
    fake_h = {"format": healthcheck.FORMAT, "verdict": "PASS", "gates": 7,
              "passed": 7, "failing": [], "first_failure": None,
              "mode": "quick", "version": "test", "summary": {},
              "advisories": [], "cache": {"hit": False}, "elapsed": {},
              "total_elapsed_sec": 0.0, "budget": {}}
    import hashlib as _hl
    fake_h["health_sha256"] = _hl.sha256(json.dumps(
        {k: v for k, v in fake_h.items()
         if k not in ("health_sha256", "elapsed", "total_elapsed_sec",
                      "budget", "advisories", "cache")},
        ensure_ascii=False, sort_keys=True,
        separators=(",", ":")).encode()).hexdigest()
    c1 = fake_h["health_sha256"]
    fh2 = dict(fake_h); fh2["cache"] = {"hit": True, "fp": "abc"}
    fh2["elapsed"] = {"selftest": 999.0}
    if healthcheck.verify_health_check(fh2)[0] is False:
        findings.append("缓存命中/耗时不应改变结论合法性")
    if c1 != fh2["health_sha256"]:
        findings.append("cache/耗时字段不应进 health_sha256")
    for fn in ("run", "stats", "clear", "set_enabled", "verify_cache",
               "environment_fingerprint"):
        if not callable(getattr(gate_cache, fn, None)):
            findings.append(f"gate_cache.{fn} 不可调用")
    for fn in ("read_health_cache", "write_health_cache", "clear_health_cache"):
        if not callable(getattr(healthcheck, fn, None)):
            findings.append(f"healthcheck.{fn} 不可调用")
    return _dim("内容寻址缓存契约", not findings,
                f"fp={fp1[:12]} / env={env1[:12]} / 键绑定 argv+fp / "
                f"3 类投毒拦截 / cache 与耗时不进结论哈希", findings)


# ---------- D16 科研极简落地页 ----------

def d16_landing() -> dict:
    """落地页契约：结构、无外链无 JS、真值同步、页脚哈希、确定性。"""
    from . import landing
    findings = []
    try:
        c = landing.context()
        s = landing.render(c)
        ok, detail = landing.verify_landing(s, c)
    except Exception as e:  # noqa: BLE001
        return _dim("科研极简落地页自洽", False, "渲染或校验异常",
                    [_clean_exc(e)])
    if not ok:
        findings.append(detail)
    if landing.FORMAT != "code2video.landing/1":
        findings.append("落地页 FORMAT 不符")
    if s.count("<section") < 6:
        findings.append("章节数不足")
    if s.count("<table") < 6:
        findings.append("数据表不足")
    if "REFERENCES" not in s:
        findings.append("缺引用章节")
    hit = [x for x in landing.AI_SLANG if x in s]
    if hit:
        findings.append("模板腔词: " + ", ".join(hit[:4]))
    m_ok, m_detail = landing.verify_measurements()
    if not m_ok:
        findings.append("实测表溯源: " + m_detail[:120])
    if landing.render(c) != s:
        findings.append("渲染不确定")
    return _dim("科研极简落地页自洽", not findings,
                f"{len(s.encode())} 字节 / {s.count('<section')} 章节 / "
                f"{s.count('<table')} 表 / 无外链 / 零模板腔 / 真值同步 / {detail}",
                findings)


# ---------- D17 可部署性与 CI 契约 ----------

def d17_deploy_ci() -> dict:
    """发布源与 workflow：结构、命令真实性、最小权限、负例拦截。"""
    from . import deploy
    findings = []
    ci = deploy.ci_yaml()
    v = deploy.verify_ci(ci)
    if v["verdict"] != "PASS":
        findings.append("CI: " + v["detail"][:160])
    plan = deploy.ci_plan()
    if plan["unknown"]:
        findings.append("CI 编造命令: " + ", ".join(plan["unknown"]))
    for flag in ("tech-audit", "selftest", "contracts", "baseline-check",
                 "api-check", "landing-check", "health-fresh",
                 "site-out", "site-check"):
        if f"--{flag}" not in ci:
            findings.append("CI 缺 " + flag)
    bad_ci = ci.replace("--selftest", "--not-a-command")
    if deploy.verify_ci(bad_ci)["verdict"] == "PASS":
        findings.append("编造命令未被拦")
    bad_ci2 = ci.replace("actions/checkout@v4", "someone/checkout@main")
    if deploy.verify_ci(bad_ci2)["verdict"] == "PASS":
        findings.append("非官方 action 未被拦")
    bad_ci3 = ci.replace("contents: read", "contents: write")
    if deploy.verify_ci(bad_ci3)["verdict"] == "PASS":
        findings.append("权限放宽未被拦")
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        r = deploy.build_site(td)
        if r["verdict"] != "PASS":
            findings.append("站点生成: " + r["detail"][:120])
        vs = deploy.verify_site(td)
        if vs["verdict"] != "PASS":
            findings.append("站点核对: " + vs["detail"][:120])
        os.remove(os.path.join(td, deploy.NOJEKYLL))
        if deploy.verify_site(td)["verdict"] == "PASS":
            findings.append("缺 .nojekyll 未被拦")
        open(os.path.join(td, "notes.md"), "w", encoding="utf-8").write("x")
        if deploy.verify_site(td)["verdict"] == "PASS":
            findings.append("多余说明文件未被拦")
    return _dim("可部署性与 CI 契约", not findings,
                f"{len(plan['steps'])} 步 / {len(deploy.ACTIONS)} 官方 action / "
                f"发布源 {len(deploy.site_manifest())} 文件 / "
                "3 类 CI + 2 类站点负例拦截", findings)


# ---------- D18 Pages 发布链路 ----------

def d18_pages_release() -> dict:
    """发布 workflow 与产物：官方 action、needs/OIDC/环境、tar 解包闭环、负例。"""
    import tempfile
    from . import deploy
    findings = []
    p = deploy.pages_yaml()
    v = deploy.verify_pages(p)
    if v["verdict"] != "PASS":
        findings.append("pages workflow: " + v["detail"][:160])
    pl = deploy.pages_plan()
    if pl["unknown"]:
        findings.append("编造命令: " + ", ".join(pl["unknown"]))
    if set(pl["jobs"]) != {"build", "deploy"}:
        findings.append("job 结构不符")
    for needed in ("actions/configure-pages@v5",
                   "actions/upload-pages-artifact@v3",
                   "actions/deploy-pages@v4"):
        if needed not in p:
            findings.append("缺 " + needed)
    for tag, bad in (
            ("删 needs", p.replace("    needs: build\n", "")),
            ("改环境", p.replace("name: github-pages", "name: production")),
            ("改产物路径", p.replace("          path: site", "          path: docs")),
            ("非官方 action", p.replace("actions/deploy-pages@v4", "x/y@main"))):
        if deploy.verify_pages(bad)["verdict"] == "PASS":
            findings.append("负例未拦: " + tag)
    # 产物闭环：生成 → tar → 解包核对 → 入口哈希一致
    with tempfile.TemporaryDirectory(prefix=".c2v_d18_") as td:
        site = os.path.join(td, "site")
        r = deploy.build_site(site)
        if r["verdict"] != "PASS":
            findings.append("站点生成: " + r["detail"][:120])
        tar = os.path.join(td, "artifact.tar")
        deploy.site_tar(tar, site)
        sim = deploy.deploy_sim(tar)
        if sim["verdict"] != "PASS":
            findings.append("部署模拟: " + sim["detail"][:120])
        if sim.get("page_sha256") != r.get("page_sha256"):
            findings.append("解包后入口与生成时哈希不一致")
        # 归档缺文件必须被 deploy_sim 拦
        import tarfile
        bad_tar = os.path.join(td, "bad.tar")
        with tarfile.open(tar, "r:") as t0, tarfile.open(bad_tar, "w") as t1:
            for m in t0.getmembers():
                if m.name != deploy.NOJEKYLL:
                    t1.addfile(m, t0.extractfile(m))
        if deploy.deploy_sim(bad_tar)["verdict"] == "PASS":
            findings.append("缺 .nojekyll 的归档未被拦")
    return _dim("Pages 发布链路", not findings,
                f"2 job / {len(pl['steps'])} 构建步 / 5 官方 action / "
                "4 类 workflow + 1 类归档负例 / 解包入口哈希一致", findings)


# ---------- D19 产品 MVP ----------

def d19_mvp() -> dict:
    """MVP 工作台：状态机、接入校验、恢复、UI、API 契约、CI 接入。"""
    from . import deploy, mvp
    findings = []
    r = mvp.selftest_mvp()
    if r["verdict"] != "PASS":
        findings.append("MVP 自检: " + "; ".join(
            c["check"] for c in r["checks"] if not c["pass"])[:160])
    states = set(mvp.STATES)
    if not {"CREATED", "QUEUED", "PLANNING", "PREFLIGHT", "VOICE",
            "RENDERING", "COMPLETED", "BLOCKED", "FAILED",
            "CANCELED"} <= states:
        findings.append("状态机缺状态")
    if mvp.NEXT.get("RENDERING") != "COMPLETED" \
            or mvp.NEXT.get("PLANNING") != "PREFLIGHT" \
            or mvp.NEXT.get("PREFLIGHT") != "VOICE" \
            or mvp.NEXT.get("VOICE") != "RENDERING":
        findings.append("状态迁移链不符")
    if not set(mvp.VOICE_BACKENDS) >= {"segments", "external", "edge", "neural"} \
            or "narration-relaxed" not in mvp.VOICE_STYLES:
        findings.append("语音白名单不齐")
    if "BLOCKED" not in mvp.TERMINAL:
        findings.append("预检拦下未列为终态")
    src = open(os.path.join(_root(), "code2video", "mvp.py"),
               encoding="utf-8").read()
    for token in ("remix_manifest", "remix_audit", "lineage",
                  "remix_from", "spec_from_report", "remix_sources",
                  "def assets", "source_jobs", "cancel_rejected"):
        if token not in src:
            findings.append("改一版/素材库链路缺 " + token)
    if mvp.MAX_REMIX_SOURCES > 8:
        findings.append("跨片源数上限过大")
    if not any(name == "MVP selftest" for name, _ in deploy.CI_STEPS):
        findings.append("CI 未接入 --mvp-selftest")
    plan = deploy.ci_plan()
    if plan["unknown"]:
        findings.append("CI 编造命令: " + ", ".join(plan["unknown"]))
    page = mvp.ui_html()
    for bad in ("https://", "http://", "<link", "/data/workspace"):
        if bad in page:
            findings.append("UI 含外链/路径: " + bad)
    for route in ("/api/capabilities", "/api/jobs", "/api/health",
                  "/api/jobs/", "/preview", "/download"):
        if route not in page and route not in open(
                os.path.join(_root(), "code2video", "mvp.py"),
                encoding="utf-8").read():
            findings.append("缺路由 " + route)
    return _dim("产品 MVP 工作台", not findings,
                f"{r['passed']}/{r['total']} 自检 / 10 状态 / "
                "预检+autofix+语音工作台+跨片素材库 / 接入白名单 / "
                "崩溃恢复 / 离线 UI / CI 已接入",
                findings)


# ---------- 汇总 ----------

def audit() -> dict:
    # 逐维隔离：任何一维抛异常都转成 FAIL 维度，绝不让体检本身崩掉
    # （静态环注入时 import 期就可能失败，体检必须仍能给出诊断报告）
    dims = []
    for fn in (d1_imports, d2_static, d3_metadata, d4_capabilities,
               d5_docs, d6_formats, d7_environment, d8_api,
               d9_architecture, d10_contracts,
               d11_baseline, d12_api_contract, d13_impact,
               d14_health_aggregation, d15_cache_contract, d16_landing,
               d17_deploy_ci, d18_pages_release, d19_mvp):
        try:
            dims.append(fn())
        except Exception as e:  # noqa: BLE001
            dims.append(_dim(fn.__name__, False, "维度执行异常（已隔离）",
                             [_clean_exc(e)]))
    passed = sum(1 for d in dims if d["pass"])
    body = {"format": FORMAT, "verdict": "PASS" if passed == len(dims) else "FAIL",
            "passed": passed, "total": len(dims), "dimensions": dims,
            "truth": {"version": __import__("code2video").__version__}}
    body["audit_sha256"] = _sha(body)
    return body


def verify_audit(a: dict) -> tuple[bool, str]:
    """体检报告自洽：维度齐全、哈希可复算、无绝对路径/时间戳泄漏。"""
    if a.get("format") != FORMAT:
        return False, "格式不符"
    if a.get("verdict") != ("PASS" if a["passed"] == a["total"] else "FAIL"):
        return False, "结论与统计不符"
    sha = a.get("audit_sha256")
    body = {k: v for k, v in a.items() if k != "audit_sha256"}
    if sha != _sha(body):
        return False, "哈希复算不一致"
    s = json.dumps(a, ensure_ascii=False)
    if "/data/workspace" in s or "/tmp/" in s or re.search(r"20\d\d-\d\d-\d\d", s):
        return False, "含绝对路径或时间戳，报告不确定"
    return True, f"{a['passed']}/{a['total']} 维度 / sha={str(sha)[:12]} / 确定性 OK"


def write_audit(a: dict, path: str) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(a, f, ensure_ascii=False, indent=2)
    return os.path.abspath(path)
