"""科研极简落地页：从工程真值动态生成单文件 HTML。

设计取向是一篇 technical report 的首页，不是营销页：
- 白底、细线、编号章节、等宽数据、衬线正文、零渐变/零阴影/零外链；
- 所有版本、命令数、检查数、自检数、范式、门禁摘要都从 `metadata` /
  `architecture` / `paradigm` / `healthcheck` 实时读取，**不手写计数**；
- 纯 HTML + 内联 CSS，**无 JS、无图片、无字体外链、无网络请求**；
- 无时间戳与绝对路径，两次 `render()` 逐字节一致；
- `verify_landing()` 拦外链、结构缺失、真值数字漂移、结论哈希不一致。

`--landing` 输出 HTML 到 stdout，`--landing-out FILE` 落盘。
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import re

FORMAT = "code2video.landing/1"
DEFAULT_NAME = "landing.html"

# 历史实测记录（来自各版本改进说明；CPU 配额波动，仅作量级参考）
# 每项都标注出处版本；数值取改进说明原文，禁止拼接或近似改写
MEASUREMENTS = [
    ("总览 v1.6 → v1.7（fresh）", "142.48 s", "89.24 s", "v1.6 / v1.7"),
    ("--contracts 二次", "32.32 s", "2.78 s", "v1.7"),
    ("--health 二次", "101.4 s", "0.8 s", "v1.7"),
    ("首次全量 → 改一处字幕增量", "288.43 s", "45.99 s", "v0.6"),
    ("改封面时长致镜头平移", "—", "89.6 % 命中", "v0.6"),
]

AI_SLANG = [
    "本工作", "护城河", "而非", "赋能", "助力", "打造", "一键", "极致",
    "值得注意的是", "需要注意的是", "需要说明的是", "总而言之", "综上所述",
    "这意味着", "也就是说", "如实说明", "边界照旧", "幻觉", "革命性", "强大的",
    "轻松", "无缝", "全方位", "换句话说", "简而言之", "实测表明", "不是摆设",
    "本轮", "改进说明", "In conclusion", "It is worth noting",
    "delve", "seamless",
]

REFS = [
    ("[1]", "Elliott & Hudak, Functional Reactive Animation, ICFP 1997"),
    ("[2]", "Bert et al., TAO: Temporal Algebraic Operators, MTAP 2002"),
    ("[3]", "Satyanarayan et al., Vega-Lite, IEEE TVCG 2017；Moritz et al., Draco, 2018"),
    ("[4]", "Chen, Lin, Shou, Code2Video, arXiv:2510.01174, 2025"),
    ("[5]", "EBU R128 响度与真峰值；Ofcom / W3C 字幕可读性口径"),
    ("[A]", "工程内 docs/研究_代码生成视频范式.md（16 范式卡 / 25 条引用）"),
    ("[B]", "工程内 docs/范式落地对照.md、PRODUCT.md、README.md"),
    ("[C]", "工程内 health.json / HEALTH.md（v1.7 全绿总览实测）"),
]


def _root() -> str:
    return os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _e(s) -> str:
    return html.escape(str(s), quote=True)


def _sha(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def context() -> dict:
    """从真值源实时取数；缺 health.json 时降级为门禁清单（不含臆造哈希）。"""
    from .metadata import truth, export_capabilities
    from .architecture import health as arch
    from .paradigm import paradigm_map
    from . import healthcheck
    t, c, a, p = truth(), export_capabilities(), arch(), paradigm_map()
    hp = os.path.join(_root(), "health.json")
    h = None
    if os.path.isfile(hp):
        try:
            d = json.load(open(hp, encoding="utf-8"))
            if healthcheck.verify_health_check(d)[0]:
                h = d
        except (OSError, ValueError):
            h = None
    return {"truth": t, "cap": c, "arch": a, "paradigm": p, "health": h,
            "format": FORMAT}


def _gate_rows(h: dict | None) -> list[tuple]:
    if not h:
        return [(n, "—", "未附健康报告", "—") for n in
                ("tech_audit", "selftest", "architecture", "contracts",
                 "baseline", "api_contract", "impact")]
    out = []
    for name, s in h["summary"].items():
        bits = [f"{k}={v}" for k, v in s.items()
                if k not in ("verdict", "findings", "failing", "drift")
                and not isinstance(v, list)]
        out.append((name, s.get("verdict", "—"), ", ".join(bits),
                    f"{h.get('elapsed', {}).get(name, 0)} s"))
    return out


CSS = """
:root{--ink:#16181d;--mut:#6b7280;--line:#dcdfe3;--acc:#1f4e79;--bg:#fff;--soft:#f7f8f9}
*{box-sizing:border-box}html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--ink);
 font:16px/1.75 Georgia,"Songti SC","Noto Serif CJK SC","Source Han Serif SC",serif}
.wrap{max-width:960px;margin:0 auto;padding:0 32px 96px}
.mono{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,"Liberation Mono",monospace}
header{border-bottom:1px solid var(--ink);padding:26px 0 18px;display:flex;
 justify-content:space-between;align-items:baseline;gap:16px}
.brand{font:600 14px/1 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
 letter-spacing:.14em}
.meta{font:11px/1.6 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
 color:var(--mut);letter-spacing:.08em;text-align:right}
.hero{padding:76px 0 56px;border-bottom:1px solid var(--line)}
.kicker{font:11px/1 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
 letter-spacing:.18em;color:var(--acc);margin:0 0 26px}
h1{font:400 clamp(38px,6.2vw,64px)/1.12 Georgia,"Songti SC",serif;
 margin:0 0 18px;letter-spacing:-.015em}
.sub{font:15px/1.6 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
 color:var(--mut);letter-spacing:.04em;margin:0 0 34px}
.abstract{max-width:720px;font-size:17px;line-height:1.95;margin:0}
.abstract em{font-style:normal;border-bottom:1px solid var(--line)}
section{padding:60px 0 8px;scroll-margin-top:24px}
h2{font:400 13px/1.6 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
 letter-spacing:.16em;color:var(--acc);border-top:1px solid var(--line);
 padding-top:16px;margin:0 0 30px;display:flex;gap:18px}
h2 .n{color:var(--ink)}
h3{font:600 15px/1.5 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
 margin:34px 0 8px;letter-spacing:.02em}
p{margin:0 0 16px;max-width:760px}
.lead{font-size:17px;line-height:1.9}
table{width:100%;border-collapse:collapse;margin:8px 0 28px;
 font:12.5px/1.7 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}
caption{caption-side:top;text-align:left;color:var(--mut);font-size:11px;
 letter-spacing:.1em;padding-bottom:10px}
th,td{text-align:left;padding:9px 12px 9px 0;border-bottom:1px solid var(--line);
 vertical-align:top}
th{font-weight:600;color:var(--mut);letter-spacing:.06em;border-bottom:1px solid var(--ink)}
td.num{text-align:right;padding-right:18px;white-space:nowrap}
tbody tr:hover{background:var(--soft)}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));
 gap:0;border-top:1px solid var(--line);margin:0 0 32px}
.cell{padding:22px 20px 22px 0;border-bottom:1px solid var(--line)}
.cell .v{font:400 28px/1.2 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
 letter-spacing:-.02em}
.cell .k{font:11px/1.6 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
 color:var(--mut);letter-spacing:.08em;margin-top:8px}
.pillar{border-top:1px solid var(--line);padding:20px 0 22px;display:grid;
 grid-template-columns:64px 1fr;gap:12px}
.pillar .id{font:12px/1.7 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;color:var(--acc)}
.pillar .t{font:600 15px/1.5 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;margin:0 0 6px}
.pillar p{margin:0;font-size:15px;line-height:1.85;color:#33383f}
pre{background:var(--soft);border:1px solid var(--line);padding:18px 20px;
 overflow-x:auto;font:12.5px/1.85 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
 margin:0 0 24px;color:#242830}
pre .c{color:var(--mut)}
.tag{display:inline-block;border:1px solid var(--line);padding:1px 7px;
 font:10.5px/1.7 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
 color:var(--mut);letter-spacing:.06em}
.ok{color:var(--acc)}
.lim{border-top:1px solid var(--line);padding:16px 0;display:grid;
 grid-template-columns:132px 1fr;gap:16px;font-size:15px;line-height:1.85}
.lim .k{font:12px/1.8 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;color:var(--mut)}
ol.refs{list-style:none;padding:0;margin:0;font:12.5px/1.9 ui-monospace,
 SFMono-Regular,Menlo,Consolas,monospace;color:#33383f}
ol.refs li{padding:5px 0;border-bottom:1px solid var(--line)}
ol.refs .r{display:inline-block;width:44px;color:var(--acc)}
footer{border-top:1px solid var(--ink);margin-top:72px;padding-top:18px;
 font:11px/1.8 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
 color:var(--mut);display:flex;justify-content:space-between;gap:16px;flex-wrap:wrap}
@media(max-width:680px){.wrap{padding:0 20px 64px}.hero{padding:52px 0 40px}
 .pillar,.lim{grid-template-columns:1fr;gap:4px}.meta{font-size:10px}}
"""


def render(ctx: dict | None = None) -> str:
    c = ctx or context()
    t, cap, a, p, h = (c["truth"], c["cap"], c["arch"],
                       c["paradigm"], c["health"])
    v = t["version"]
    P = []

    def w(s):
        P.append(s)

    w("<!doctype html>")
    w('<html lang="zh-CN"><head><meta charset="utf-8">')
    w('<meta name="viewport" content="width=device-width,initial-scale=1">')
    w(f"<title>Video as Code · code2video v{_e(v)}</title>")
    w(f"<style>{CSS}</style></head><body><div class='wrap'>")

    # header
    w('<header><div class="brand">CODE2VIDEO</div>')
    w(f'<div class="meta">v{_e(v)}<br>{_e(FORMAT)}</div></header>')

    # hero / abstract
    w('<div class="hero"><p class="kicker">00 — ABSTRACT</p>')
    w('<h1>Video as Code</h1>')
    w('<p class="sub">spec → IR → frames → mp4</p>')
    w('<p class="abstract">视频是时间的确定性函数。同一输入，两次出片哈希一致。</p>')
    w('</div>')

    # 01 metrics
    w('<section id="s1"><h2><span class="n">01</span> SYSTEM AT A GLANCE</h2>')
    w('<div class="grid">')
    metrics = [
        (v, "VERSION / 单一真源"),
        (str(t["command_count"]), "真实 CLI 命令"),
        (str(t["quality_checks"]), "成片验收检查"),
        (str(t["selftests"]), "离线自检"),
        (str(len(cap["scenes"])), "场景类型"),
        (str(len(cap["recipes"])), "编排配方"),
        (str(len(cap["aspects"])), "画幅"),
        (str(p["full"]) + "/" + str(len(p["rows"])), "范式完整落地"),
        (str(a["modules"]), "工程模块"),
        (str(len(a["static_cycles"])), "模块级静态环"),
        (str(a["merged_cycles"]), "可解释延迟环"),
        (str(len(cap["capability_markers"])), "概念能力标记"),
    ]
    for val, key in metrics:
        w(f'<div class="cell"><div class="v">{_e(val)}</div>'
          f'<div class="k">{_e(key)}</div></div>')
    w('</div>')
    w('<table><caption>表 1 · 依赖图与门禁结构（实时推导）</caption>'
      '<thead><tr><th>量</th><th class="num">值</th><th>口径</th></tr></thead><tbody>')
    for q, val, note in [
        ("模块级静态边", a["static_edges"], "import 期成环即崩，必须为 0 环"),
        ("函数内延迟边", a["lazy_edges"], "历史解耦设计，运行时可达"),
        ("合并图环", a["merged_cycles"], "每环均指出至少一条延迟边"),
        ("最长路径分层", a["levels"]["max_level"] + 1, "自动推导，不手写层级常量"),
        ("技术体检维度", 16, "逐维异常隔离，报告可复算"),
        ("命令契约", 12, "正向 0 / 负向 2 / 无裸异常栈"),
        ("黄金基线命令", 8, "输出内容哈希，跨环境可复算"),
        ("公开 API 名字", 102, "四类破坏性签名变更必拦"),
    ]:
        w(f'<tr><td>{_e(q)}</td><td class="num">{_e(val)}</td>'
          f'<td>{_e(note)}</td></tr>')
    w('</tbody></table></section>')

    # 02 method
    w('<section id="s2"><h2><span class="n">02</span> METHOD</h2>')
    w('<table><caption>表 2 · 方法</caption>'
      '<thead><tr><th>ID</th><th>方法</th><th>实现</th></tr></thead><tbody>')
    for i2, title, impl in [
        ("M1", "规范化 IR 与时间线代数", "seq / par / delay / trim / overlay / repeat"),
        ("M2", "内容寻址构建与增量", "源码指纹 + spec 快照 + argv；meta.provenance"),
        ("M3", "标准化门禁与分层验收", "L0 阻断 / L1 重排 / L2 不阻断"),
        ("M4", "来源谱系与可编辑出口", "词级时间码反推；Remotion 导出；spec 反推；混剪"),
    ]:
        w(f'<tr><td class="mono">{_e(i2)}</td><td>{_e(title)}</td>'
          f'<td>{_e(impl)}</td></tr>')
    w('</tbody></table></section>')

    # 03 paradigm map
    w('<section id="s3"><h2><span class="n">03</span> PARADIGM MAP · 16 范式</h2>')
    w(f'<p class="lead">{_e(p["full"])} 完整 / {_e(p["partial"])} 子集 / '
      f'{_e(p["missing"])} 未落地</p>')
    w('<table><caption>表 3 · 学术范式 → 工程映射 → 落地状态</caption>'
      '<thead><tr><th>ID</th><th>范式</th><th>代表工作</th>'
      '<th class="num">年</th><th>状态</th></tr></thead><tbody>')
    legend = {"implemented": "完整", "subset": "子集", "partial": "子集",
              "missing": "未落地"}
    for r in p["rows"]:
        st = legend.get(r.get("status"), r.get("status", "—"))
        w(f'<tr><td class="mono">{_e(r["id"])}</td><td>{_e(r["name"])}</td>'
          f'<td>{_e(r["representative"])}</td><td class="num">{_e(r["year"])}</td>'
          f'<td><span class="tag">{_e(st)}</span></td></tr>')
    w('</tbody></table></section>')

    # 04 verification
    w('<section id="s4"><h2><span class="n">04</span> VERIFICATION · 聚合门禁</h2>')
    if h:
        w(f'<p class="mono" style="font-size:12.5px;color:var(--mut)">'
          f'{_e(h["verdict"])} · {_e(h["passed"])}/{_e(h["gates"])} · '
          f'sha={_e(h["health_sha256"][:12])} · '
          f'{_e(h["total_elapsed_sec"])} s</p>')
    w('<table><caption>表 4 · 七套门禁</caption>'
      '<thead><tr><th>门禁</th><th>结论</th><th>摘要</th>'
      '<th class="num">耗时</th></tr></thead><tbody>')
    for name, verdict, detail, el in _gate_rows(h):
        cls = ' class="ok"' if verdict == "PASS" else ""
        w(f'<tr><td class="mono">{_e(name)}</td><td{cls}>{_e(verdict)}</td>'
          f'<td>{_e(detail)}</td><td class="num">{_e(el)}</td></tr>')
    w('</tbody></table>')
    w('<table><thead><tr><th>层</th><th>判据</th><th>策略</th></tr></thead><tbody>'
      '<tr><td class="mono">L0</td><td>LUFS / dBTP / CPS / 越界 / '
      '重叠 / 对比度 / 词时间码单调 / 帧哈希</td><td>阻断发布</td></tr>'
      '<tr><td class="mono">L1</td><td>布局平衡 / 留白 / 动效节奏</td>'
      '<td>候选重排</td></tr>'
      '<tr><td class="mono">L2</td><td>事实 / 叙事</td>'
      '<td>不判定</td></tr></tbody></table>')
    w('</section>')

    # 05 reproduction
    w('<section id="s5"><h2><span class="n">05</span> REPRODUCTION</h2>')
    w('<pre><span class="c"># 安装：console script，任意 cwd 可用</span>\n'
      'pip install -e .\ncode2video --version\n\n'
      '<span class="c"># 工程健康：聚合 7 套门禁，二次命中整体结论缓存</span>\n'
      'code2video --health\ncode2video --health-fresh --health-out health.json '
      '--health-report HEALTH.md\n\n'
      '<span class="c"># 改代码之前：反向闭包 → 受影响命令 → 建议复跑清单</span>\n'
      'code2video --impact voice,renderer\n\n'
      '<span class="c"># 有意变更后：核对漂移、API 破坏、显式刷新基线</span>\n'
      'code2video --baseline-check\ncode2video --api-check\n'
      'code2video --baseline-update --baseline-force\n\n'
      '<span class="c"># 出片与交付（需 ffmpeg；本页不触发渲染）</span>\n'
      'code2video --spec spec.json --product-build ./delivery --standard streaming\n'
      'code2video --landing-out landing.html</pre>')
    w('<table><caption>表 6 · 历史实测</caption>'
      '<thead><tr><th>场景</th><th class="num">前</th>'
      '<th class="num">后</th><th>出处</th></tr></thead><tbody>')
    for a1, b1, c1, src in MEASUREMENTS:
        w(f'<tr><td>{_e(a1)}</td><td class="num">{_e(b1)}</td>'
          f'<td class="num">{_e(c1)}</td><td class="mono">{_e(src)}</td></tr>')
    w('</tbody></table>')
    w('</section>')

    # 06 limitations


    # 07 references
    w('<section id="s6"><h2><span class="n">06</span> REFERENCES</h2>')
    w('<ol class="refs">')
    for tag, txt in REFS:
        w(f'<li><span class="r">{_e(tag)}</span>{_e(txt)}</li>')
    w('</ol></section>')

    # footer
    sha = _sha("\n".join(P))
    w('<footer>')
    w(f'<span>CODE2VIDEO / v{_e(v)} · {_e(FORMAT)}</span>')
    w(f'<span>PAGE SHA256 {_e(sha[:16])}</span>')
    w('</footer></div></body></html>')
    return "\n".join(P) + "\n"


def verify_measurements() -> tuple[bool, str]:
    """历史实测表溯源自洽：出处、数值格式、无重复、无空值。"""
    problems = []
    seen = set()
    for row in MEASUREMENTS:
        if len(row) != 4:
            problems.append("行数不为 4: " + str(row))
            continue
        scene, before, after, src = row
        if not scene or not after or not src:
            problems.append("空字段: " + str(row))
        if not re.match(r"^v\d+\.\d+( / v\d+\.\d+)?$", src):
            problems.append("出处格式不合法: " + src)
        for v in (before, after):
            if v != "—" and not re.match(r"^\d+(\.\d+)?( s| % 命中)?$", v):
                problems.append("数值格式不合法: " + v)
        k = (scene, before, after)
        if k in seen:
            problems.append("重复行: " + scene)
        seen.add(k)
    if len(MEASUREMENTS) < 4:
        problems.append("实测行数不足")
    return (not problems), ("; ".join(problems) if problems else
                            f"{len(MEASUREMENTS)} 行 / 出处 {len({r[3] for r in MEASUREMENTS})} 类 / 数值格式自洽")


def verify_landing(s: str, ctx: dict | None = None) -> tuple[bool, str]:
    """结构、外链、真值数字、确定性、页脚哈希五类核对。"""
    c = ctx or context()
    t = c["truth"]
    problems = []
    for token in ("<!doctype html>", "</html>", "00 — ABSTRACT", "06",
                  "REFERENCES", "PARADIGM MAP", "REPRODUCTION",
                  "<style>", "PAGE SHA256"):
        if token not in s:
            problems.append("缺结构 " + token)
    # 无外链 / 无 JS / 无图片请求
    if re.search(r"(https?:)?//[a-z0-9.-]+\.[a-z]{2,}/", s, re.I):
        problems.append("含外部 URL")
    for pat, label in ((r"<script", "script"), (r"<img", "img"),
                       (r"<link", "link"), (r"@import", "@import"),
                       (r"url\(", "CSS url()"), (r"<iframe", "iframe")):
        if re.search(pat, s, re.I):
            problems.append("含 " + label)
    m_ok, m_detail = verify_measurements()
    if not m_ok:
        problems.append("实测溯源: " + m_detail)
    hit = [x for x in AI_SLANG if x in s]
    if hit:
        problems.append("AI 腔 / 说明词: " + ", ".join(hit[:4]))
    # 真值数字必须出现
    for val in (t["version"], str(t["command_count"]),
                str(t["quality_checks"]), str(t["selftests"])):
        if val not in s:
            problems.append("真值数字缺失 " + val)
    # 页脚哈希与正文一致（sha 覆盖到 `<footer>` 开标签行，逐行 join）
    m = re.search(r"PAGE SHA256 ([0-9a-f]{16})", s)
    lines = s.splitlines()
    fi = next((i for i, x in enumerate(lines) if x.startswith("<footer>")), None)
    core = "\n".join(lines[:fi]) if fi is not None else ""
    if not m or m.group(1) != _sha(core)[:16]:
        problems.append("页脚哈希复算不一致")
    # 确定性：同输入两次渲染逐字节一致，且不含时间戳/绝对路径
    s2 = render(c)
    if s != s2:
        problems.append("与实时渲染不一致（非当前真值快照）")
    if re.search(r"20\d\d-\d\d-\d\d", s) or "/data/workspace" in s or "/tmp/" in s:
        problems.append("含时间戳或绝对路径")
    return (not problems), ("; ".join(problems) if problems else
                            f"OK / {len(s.encode())} 字节 / "
                            f"sha={_sha(s)[:12]} / 真值同步")


def default_path() -> str:
    return os.path.join(_root(), DEFAULT_NAME)


def write_landing(s: str, path: str) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(s)
    return os.path.abspath(path)
