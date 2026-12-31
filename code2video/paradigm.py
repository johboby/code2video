"""学术范式注册表：把研究结论变成产品里可查询、可核对的一等公民。

依据《代码自动生成视频：学术论文谱系与可落地专业范式》：16 个范式卡，
每条含代表工作/年份/来源类型/核心思想/工程映射/落地状态/优先级/证据编号。
`--paradigms` 输出对照表，`--paradigms --paradigm-json` 可落盘。

落地状态（implemented）由本模块对照引擎实际能力计算，**不手写声称**：
每项给一个探测函数，探测为真才算「已落地」，避免文档与代码漂移。
"""

from __future__ import annotations

import json
import os

REPORT = "研究_代码生成视频范式.md"
FORMAT = "code2video.paradigm-map/1"

# (id, 名称, 代表工作, 年份, 来源类型, 核心思想, 工程映射, 优先级, 引用号)
CARDS = [
    ("P1", "行为/事件式反应式动画语义", "Elliott & Hudak, Functional Reactive Animation (ICFP)", 1997,
     "ACM 论文", "动画是 time→image 的 behavior，事件流与行为解耦，指称语义指导实现",
     "spec 即纯函数 (t,ctx)→frame；转场/逐词高亮为时间轴纯变换", "P1", [3, 4]),
    ("P2", "时间线组合代数", "Bert et al., TAO: Temporal Algebraic Operators (MTAP)", 2002,
     "Springer 论文", "以区间与因果关系的时序代数编译多媒体呈现，算子具代数律",
     "seq/par/delay/trim/overlay/repeat 显式代数 + 可测结合律/身份元", "P1", [5]),
    ("P3", "文法化程序化生成", "Grammar-based procedural animations (C&G)", 2019,
     "Elsevier 论文", "timeslice grammar 用少量规则换紧凑而多样的输出",
     "配方即文法；随机种子进缓存键实现可复现变体批量", "P1", [6]),
    ("P4", "声明式图形语法与设计知识形式化", "Vega-Lite (TVCG'17) / Draco (TVCG'18)", 2018,
     "IEEE 论文", "设计准则编码为硬约束+带权软约束，用求解器求最优",
     "硬软约束布局层；配色令牌/多画幅作约束参数", "P1", [7, 8]),
    ("P5", "两阶段规划—合成 + 可编辑 IR", "Code2Video (arXiv:2510.01174) / TheoremExplainAgent (ACL'25)", 2025,
     "arXiv / ACL 论文", "先产结构化可检查的布局 IR，再降低到可执行代码；视觉反馈回流",
     "Brief → Storyboard IR → Spec；Planner 只写 IR，Critic 用门禁报告", "P2", [1, 2, 9]),
    ("P6", "设计知识即约束（布局求解）", "Draco / Graph4GUI (CHI'24) / iPoster (CHI'26)", 2024,
     "IEEE / ACM 论文", "硬约束判定几何合法性，软约束排序方案优劣",
     "不越界/不重叠/最小字号/安全区/对比度 + 软约束评分", "P1", [8, 10]),
    ("P7", "视觉叙事与信息设计的规范来源", "FCC §79.1 / Ofcom / CTA-608 / EBU-TT-D / WebVTT", 2015,
     "监管准则与 W3C 标准", "可读性上限可被写成显式规则而非提示词",
     "字幕 CPS/行宽/行数/重叠/静默规则库，中文按全角重算", "P0", [11]),
    ("P8", "可复现构建 + 内容寻址 + 增量渲染", "Reproducible Builds / Bazel 工件化构建", 2017,
     "标准定义 / 官方工程文档", "工件以输入哈希寻址，缓存命中优于重算，环境须记录",
     "缓存键含 spec/引擎版本/字体/素材/编码参数/seed；构建 manifest", "P0", [12, 13, 14]),
    ("P9", "规范化 IR 作为能力交汇点", "LVD 布局 DSL / A-VI Composition Tree / Vega-Lite JSON", 2024,
     "项目页 / 论文 / 标准规格", "同一份数据结构可被机器推理、人类编辑、版本化、缓存",
     "IR schema + 版本迁移；所有路径经 IR，渲染器/导出器是后端", "P1", [9, 15, 7]),
    ("P10", "SSML/prosody 显式标注 + 强制对齐回读", "W3C SSML 1.1 / Montreal Forced Aligner / 词边界误差研究", 2017,
     "W3C 推荐标准 / Interspeech / arXiv", "韵律用标准标记，词时间码从已合成音频对齐回读",
     "SSML 中间层 + 对齐置信度 + 低置信降级整句高亮 + 音色特性表", "P0", [16, 17, 18, 19]),
    ("P11", "语音质量的客观多维指标", "TTS 评测研究 / 韵律解耦控制 / 可解释韵律评测", 2026,
     "期刊 / 项目页", "自然度、可懂度、韵律正确性、可控性不可被单一 MOS 覆盖",
     "响度、语速、对齐覆盖、F0 越界、静音分布多维门禁；MOS 仅抽检", "P0", [20, 21]),
    ("P12", "编辑历史为主体的版本化模型", "Zodiac ( edit history abstraction ) / VEIL (SRI)", 2000,
     "论文 / 机构项目", "编辑历史既支持分支导航，也可被解析出高层语义",
     "跨代谱系 → 内部 DAG；外部凭证用 sidecar 不改像素", "P3", [22, 23]),
    ("P13", "标准化内容凭证", "C2PA Technical Specification 2.2", 2025,
     "行业规范", "断言+签名+内容绑定清单，第三方可验证且跨工具存活",
     "内部谱系 + sidecar JSON 先行；C2PA 作对公可选导出", "P3", [24]),
    ("P14", "标准化客观门禁 + 视觉自省循环", "EBU R128/R128s1 / 字幕校验阈值 / Code2Video Critic", 2025,
     "EBU 标准 / 论文", "能判定的先判定，不能判定的才交给 VLM/人工；Critic 有效区是空间布局",
     "L0 确定性断言阻断 / L1 启发式评分 / L2 语义只建议", "P0", [25, 11, 1, 2]),
    ("P15", "可编辑 IR + 提案式编辑", "A-VI Composition Tree / Remotion Studio", 2024,
     "论文 / 官方工程文档", "AI 提交变更提案，人保有确认权；IR↔编辑器↔代码回环",
     "IR→Remotion 已单向；双向限定可表达子集，user_pinned 保护", "P2", [15, 26]),
    ("P16", "产品形态：模板化批量 + 提案式创作", "timeslice grammar / Draco / Remotion 批量渲染", 2019,
     "论文 / 官方工程文档", "专业用户价值在可复用、可参数化、可审计、可批量",
     "三层产品：确定性内核 / 配方批量+门禁报告 / 提案式编辑", "P0", [6, 8, 26]),
]


def _probe_map(root: str) -> dict:
    """能力探测：文件/CLI 参数存在且自检可导入才算落地。"""
    import importlib
    mods = ("standards", "buildgraph", "alignment", "ir", "timeline",
            "constraints", "remix", "provenance", "snapshot", "word_timing",
            "preflight", "autofix", "theme_tokens", "remotion_export")
    present = {}
    for m in mods:
        try:
            importlib.import_module("." + m, __package__)
            present[m] = True
        except Exception:  # noqa: BLE001
            present[m] = False
    cli = open(os.path.join(root, "code2video", "cli.py"), encoding="utf-8").read() \
        if os.path.isfile(os.path.join(root, "code2video", "cli.py")) else ""
    return {"mods": present, "cli": cli}


# 研究报告明确建议「限定可表达子集 / 延后投入」的范式：即便有可探测能力
# 也只标 partial，不把「接了个接口」写成「范式已完整实现」。
PARTIAL = {"P5", "P12", "P13", "P15"}

# 每个范式的「已落地」判定：全部依赖真实模块/CLI 标记
_PROBES = {
    "P1": lambda p: p["mods"].get("word_timing") and p["mods"].get("snapshot"),
    "P2": lambda p: p["mods"].get("timeline") and "--timeline-check" in p["cli"],
    "P3": lambda p: p["mods"].get("buildgraph") and "--batch" in p["cli"],
    "P4": lambda p: p["mods"].get("constraints") and p["mods"].get("theme_tokens"),
    "P5": lambda p: p["mods"].get("ir") and "--preflight" in p["cli"],
    "P6": lambda p: p["mods"].get("constraints") and "--layout-solve" in p["cli"],
    "P7": lambda p: p["mods"].get("standards") and "--gate" in p["cli"],
    "P8": lambda p: p["mods"].get("buildgraph") and "--build-manifest" in p["cli"],
    "P9": lambda p: p["mods"].get("ir") and "--emit-ir" in p["cli"],
    "P10": lambda p: p["mods"].get("alignment") and "--voice-list" in p["cli"],
    "P11": lambda p: p["mods"].get("standards"),
    "P12": lambda p: p["mods"].get("provenance") and p["mods"].get("remix"),
    "P13": lambda p: p["mods"].get("provenance") and "--provenance" in p["cli"],
    "P14": lambda p: p["mods"].get("standards") and "--gate" in p["cli"],
    "P15": lambda p: p["mods"].get("remotion_export") and "--emit-remotion" in p["cli"],
    "P16": lambda p: p["mods"].get("standards") and p["mods"].get("buildgraph") and "--product-build" in p["cli"],
}


def _default_root() -> str:
    """能力探测默认以包所在工程根为准，不随调用方 cwd 漂移。"""
    return os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def paradigm_map(root: str | None = None) -> dict:
    """范式 → 落地状态 → 证据，完整对照表（供 CLI / 产品文档 / 自检复用）。"""
    root = os.path.abspath(root if root is not None else _default_root())
    probe = _probe_map(root)
    rows = []
    for cid, name, work, year, kind, idea, mapping, prio, refs in CARDS:
        ok = False
        try:
            ok = bool(_PROBES[cid](probe))
        except Exception:  # noqa: BLE001
            ok = False
        status = "partial" if cid in PARTIAL else ("implemented" if ok else "missing")
        rows.append({"id": cid, "name": name, "representative": work,
                     "year": year, "source_type": kind, "idea": idea,
                     "engineering_mapping": mapping, "priority": prio,
                     "references": refs, "implemented": ok, "status": status})
    implemented = sum(1 for r in rows if r["implemented"])
    full = sum(1 for r in rows if r["status"] == "implemented")
    partial = sum(1 for r in rows if r["status"] == "partial")
    missing = sum(1 for r in rows if r["status"] == "missing")
    by_prio = {p: {"total": sum(1 for r in rows if r["priority"] == p),
                   "implemented": sum(1 for r in rows if r["priority"] == p
                                      and r["implemented"])}
               for p in ("P0", "P1", "P2", "P3")}
    return {"format": FORMAT, "report": REPORT, "cards": len(rows),
            "implemented": implemented, "full": full, "partial": partial,
            "missing": missing, "by_priority": by_prio,
            "rows": rows, "note": "落地状态由能力探测计算，非手写声称；"
                                  "P2/P3 部分范式按研究结论有意只做子集或部分落地",
            "status_legend": {"implemented": "完整落地", "partial": "子集/接口级落地",
                              "missing": "未落地"}}


def write_map(path: str, root: str | None = None) -> str:
    m = paradigm_map(root)
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(m, f, ensure_ascii=False, indent=2)
    return os.path.abspath(path)


def markdown_table(root: str | None = None) -> str:
    m = paradigm_map(root)
    lines = ["| 范式 | 代表工作 | 年份 | 优先级 | 落地 |",
             "| --- | --- | --- | --- | --- |"]
    for r in m["rows"]:
        mark = {"implemented": "✅ 完整", "partial": "◐ 子集",
                "missing": "○ 未落地"}[r["status"]]
        lines.append(f"| {r['id']} {r['name']} | {r['representative']} | "
                     f"{r['year']} | {r['priority']} | {mark} |")
    lines.append(f"\n合计 {m['implemented']}/{m['cards']} 项具备可探测的产品能力"
                 f"（完整 {m['full']} / 子集 {m['partial']} / 未落地 {m['missing']}），"
                 f"P0 {m['by_priority']['P0']['implemented']}/{m['by_priority']['P0']['total']}。")
    return "\n".join(lines)
