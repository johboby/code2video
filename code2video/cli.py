from __future__ import annotations

import argparse
import copy
import json
import os
import sys

from .critic import check_layout
from .encoder import render_video, save_report
from .planner import build_storyboard, storyboard_summary
from .renderer import render_still
from .spec import (AUDIO_STYLES, ASPECT_PRESETS, SCENE_TYPES,
                   default_spec, load_spec, template_spec)
from .themes import get_theme
from .voice import VoiceConfig


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="code2video",
        description="Video as Code：声明式分镜 -> 逐帧确定性渲染 -> MP4 + 配乐 + 字幕",
    )
    src = p.add_mutually_exclusive_group()
    src.add_argument("--spec", help="声明式分镜 JSON")
    src.add_argument("--brief", help="需求简写（.json / .yaml / .txt 自然语言）")
    src.add_argument("--code", nargs="+", help="兼容用法：直接给源码文件，自动生成分镜")

    p.add_argument("--recipe", default=None, help="场景配方名，--presets 查看全部")
    p.add_argument("--plan", action="store_true", help="只输出需求展开后的编排说明，不渲染")
    p.add_argument("--emit-plan", default=None, help="把需求展开成的 spec 写到文件后退出")
    p.add_argument("--presets", action="store_true", help="列出场景配方后退出")
    p.add_argument("--plugins", nargs="*", default=[],
                   help="自定义场景插件目录或 .py 文件（可多个）")
    p.add_argument("--init", metavar="DIR", default=None, help="生成需求驱动的视频工程脚手架")
    p.add_argument("--force", action="store_true", help="--init 时允许覆盖非空目录")
    p.add_argument("--batch", metavar="MANIFEST", default=None, help="按 manifest 批量编排出片")
    p.add_argument("--batch-dry-run", action="store_true", help="批量只规划不渲染")
    p.add_argument("--only-changed", action="store_true",
                   help="批量时按需求内容哈希跳过未变化的任务（配合 --batch）")

    p.add_argument("--out", default="output/demo.mp4")
    p.add_argument("--report", default="render_report.json")
    p.add_argument("--title", default=None)
    p.add_argument("--subtitle", default=None)
    p.add_argument("--points", default=None, help="回顾要点，用 | 分隔")
    p.add_argument("--theme", default=None,
                   help="主题名：内置 midnight / paper，或 --theme-tokens 注册的自定义名")
    p.add_argument("--language", default=None)
    p.add_argument("--aspect", choices=list(ASPECT_PRESETS), default=None,
                   help="画幅预设：16:9 横屏 / 9:16 竖屏短视频 / 1:1 / 4:5 / 4:3")
    p.add_argument("--width", type=int, default=None)
    p.add_argument("--height", type=int, default=None)
    p.add_argument("--fps", type=int, default=None)
    p.add_argument("--bpm", type=float, default=None)
    p.add_argument("--audio-style", choices=list(AUDIO_STYLES), default=None)
    p.add_argument("--voice", dest="voice", action="store_true", default=None)
    p.add_argument("--no-voice", dest="voice", action="store_false")
    p.add_argument("--voice-backend", default=None,
                   choices=["auto", "local", "edge", "piper", "sherpa",
                            "neural", "segments", "external", "none"])
    p.add_argument("--require-natural-voice", action="store_true",
                   help="硬性要求真人级朗读：无神经音色/真人音轨时直接失败，不静默降级机械音")
    p.add_argument("--voice-segments-dir", default=None,
                   help="逐句真人/神经音频目录（<镜头 id>.wav），配合 --voice-backend segments")
    p.add_argument("--voice-id", default=None, help="edge-tts 音色，如 zh-CN-XiaoxiaoNeural")
    p.add_argument("--voice-style", default=None,
                   help="Edge 神经音色表达风格，如 narration-relaxed / newscast / documentary / calm")
    p.add_argument("--voice-role", default=None,
                   help="Edge express-as role（可选，如 YoungAdultFemale）")
    p.add_argument("--voice-f0", type=float, default=None, help="本地韵律合成基频 Hz（男 ~125 / 女 ~210）")
    p.add_argument("--voice-rate", type=float, default=None)
    p.add_argument("--voice-track", default=None,
                   help="外部旁白音轨（CosyVoice/ChatTTS 等生成），配合 --voice-backend external")
    p.add_argument("--duck-db", type=float, default=None, help="旁白时配乐压低的分贝数，默认 -9")
    p.add_argument("--voice-list", action="store_true",
                   help="列出中文 Edge 神经音色（在线核对或内置清单）")
    p.add_argument("--no-auto-voice-roles", action="store_true",
                   help="关闭神经后端下多说话人自动分配不同音色")
    p.add_argument("--voice-probe", action="store_true", help="列出可用语音后端后退出")
    p.add_argument("--audio-forensics", nargs="?", const="auto", default=None,
                   metavar="MP4", help="从波形诊断旁白音源（是否本地共振峰合成），不信任报告声明")
    p.add_argument("--voice-preview", nargs="?", const="auto", default=None,
                   metavar="TEXT", help="用指定 Edge 音色合成一句试听样音（服务可达时）")
    p.add_argument("--preview-out", default=None,
                   help="--voice-preview 的 wav 输出路径（默认 output/voice_preview_<音色>.wav）")
    p.add_argument("--voice-plan", nargs="?", const="auto", default=None,
                   metavar="FILE", help="导出逐句配音清单（auto = 成片同名 _voice_plan.json）")
    p.add_argument("--voice-plan-format", default="json",
                   choices=["json", "csv", "md"], help="配音清单格式，默认 json")
    p.add_argument("--voice-doctor", default=None, metavar="DIR",
                   help="出片前体检逐句音轨目录（缺段/裁切风险/词边界错配/声学预警）")
    p.add_argument("--preflight", nargs="?", const="auto", default=None,
                   metavar="FILE", help="出片前预检 spec：把可从需求推算的验收项前移，"
                   "给可执行修复建议；FILE 为可选 JSON 输出路径，FAIL 返回退出码 2")
    p.add_argument("--strict-preflight", action="store_true",
                   help="预检有 error 级问题时直接拒绝渲染（配合 --preflight 或渲染前门禁）")
    p.add_argument("--autofix", default=None, metavar="FILE",
                   help="自动修复 spec 的预检 error 项，写出修好的 spec 与审计报告后退出")
    p.add_argument("--fix-then-render", action="store_true",
                   help="自动修复后直接用修好的 spec 继续出片（不覆盖原文件）")
    p.add_argument("--attach-snapshot", nargs="?", const="auto", default=None,
                   metavar="MP4", help="配合 --spec 给老成片补挂输入快照，"
                   "把有损反推升级为无损（会核对帧数与镜头 id）")
    p.add_argument("--remix", metavar="MANIFEST", default=None,
                   help="成片剪辑清单：跨片抽镜头、重排、复用，组合成新片")
    p.add_argument("--remix-plan", action="store_true",
                   help="--remix 只输出剪辑审计与来源映射，不渲染")
    p.add_argument("--remix-spec", metavar="FILE", default=None,
                   help="--remix 把组合出的完整 spec 落盘，便于继续手工编辑")
    p.add_argument("--provenance", nargs="?", const="auto", default=None,
                   metavar="MP4", help="展开成片的来源谱系树（跨代剪辑可一路追到原始素材）")
    p.add_argument("--standard", default="streaming",
                   choices=["streaming", "streaming-strict", "ebu-r128"],
                   help="标准门禁口径：流媒体中文 / Ofcom 严格字幕 / EBU R128 广播")
    p.add_argument("--paradigms", action="store_true",
                   help="列出学术范式与引擎能力的落地对照")
    p.add_argument("--paradigm-json", metavar="FILE", default=None,
                   help="把范式对照表写成 JSON")
    p.add_argument("--gate", nargs="?", const="auto", default=None,
                   metavar="MP4", help="对成片跑 L0/L1/L2 标准化门禁")
    p.add_argument("--build-manifest", metavar="FILE", default=None,
                   help="为成片生成内容寻址构建清单（缓存键/输入/工具/产物哈希）")
    p.add_argument("--timeline-check", action="store_true",
                   help="实测时间线组合代数的 11 条代数律")
    p.add_argument("--emit-ir", metavar="FILE", default=None,
                   help="把 spec 编译为规范化 IR 后落盘退出")
    p.add_argument("--layout-solve", action="store_true",
                   help="输出硬/软约束布局报告后退出")
    p.add_argument("--voice-features", action="store_true",
                   help="列出音色的 SSML 支持特性表与风格")
    p.add_argument("--alignment-check", action="store_true",
                   help="自检对齐回读契约（单调/置信度/低置信降级）")
    p.add_argument("--product-build", metavar="DIR", default=None,
                   help="一键产品构建：IR→约束→渲染→验收→门禁→构建清单→交付目录")
    p.add_argument("--product-batch", metavar="MANIFEST", default=None,
                   help="批量产品交付：清单→多支成品目录+zip+离线总览台")
    p.add_argument("--product-batch-dry-run", action="store_true",
                   help="批量产品交付只规划不渲染")
    p.add_argument("--batch-out", metavar="DIR", default=None,
                   help="--product-batch 的输出根目录（默认清单同级的 product_batch/）")
    p.add_argument("--review-deck", metavar="DIR", default=None,
                   help="为已有交付目录补/刷新离线审片台 index.html 与 video.vtt")
    p.add_argument("--tech-audit", action="store_true",
                   help="工程质量体检：导入/静态卫生/元数据真值/清单诚实性/文档/格式/依赖/API")
    p.add_argument("--tech-audit-out", metavar="FILE", default=None,
                   help="把技术体检报告写成 JSON")
    p.add_argument("--health", action="store_true",
                   help="工程健康总览：聚合 7 套门禁为单一结论（默认 quick 模式）")
    p.add_argument("--health-full", action="store_true",
                   help="总览跑完整契约与基线（慢，CI 用）")
    p.add_argument("--health-fresh", action="store_true",
                   help="强制重跑 7 套门禁，忽略整体结论缓存")
    p.add_argument("--no-cache", action="store_true",
                   help="关闭内容寻址命令缓存（诊断时排除缓存干扰）")
    p.add_argument("--cache-stats", action="store_true",
                   help="查看门禁缓存命中/失效/节省时间统计")
    p.add_argument("--gate-cache-clear", action="store_true",
                   help="清空命令缓存与整体结论缓存")
    p.add_argument("--version", action="store_true",
                   help="输出版本号与运行依赖摘要")
    p.add_argument("--landing", action="store_true",
                   help="输出科研极简落地页 HTML 到 stdout（单文件、无外链、确定性）")
    p.add_argument("--landing-out", metavar="FILE", default=None,
                   help="生成科研极简落地页并落盘")
    p.add_argument("--landing-check", action="store_true",
                   help="核对落地页与工程真值、结构与确定性")
    p.add_argument("--site-out", metavar="DIR", default=None,
                   help="生成可部署静态发布源目录（index.html + .nojekyll + health.json）")
    p.add_argument("--site-check", metavar="DIR", default=None,
                   help="核对发布源目录契约")
    p.add_argument("--site-zip", metavar="FILE", default=None,
                   help="把发布源目录打成可直接上传的 zip")
    p.add_argument("--ci-scaffold", metavar="FILE", default=None,
                   help="生成 GitHub Actions workflow 文件")
    p.add_argument("--ci-check", metavar="FILE", default=None,
                   help="核对 workflow 结构与命令名真实性")
    p.add_argument("--ci-plan", action="store_true",
                   help="输出 CI 步骤与命令名核对结果")
    p.add_argument("--pages-scaffold", metavar="FILE", default=None,
                   help="生成 GitHub Pages 发布 workflow")
    p.add_argument("--pages-check", metavar="FILE", default=None,
                   help="核对发布 workflow 的 needs / 权限 / 环境 / 产物契约")
    p.add_argument("--pages-plan", action="store_true",
                   help="输出发布 workflow 的 job、步骤与命令名核对结果")
    p.add_argument("--site-tar", metavar="FILE", default=None,
                   help="产出与 upload-pages-artifact 等价的 tar 归档")
    p.add_argument("--deploy-sim", metavar="FILE", default=None,
                   help="本地模拟部署：解包归档并核对发布源契约")
    p.add_argument("--serve", action="store_true",
                   help="启动产品 MVP 本地 Web 工作台")
    p.add_argument("--host", default="127.0.0.1", help="工作台监听地址")
    p.add_argument("--port", type=int, default=8765, help="工作台监听端口")
    p.add_argument("--data-dir", metavar="DIR", default=None,
                   help="MVP 任务与产物目录")
    p.add_argument("--no-render", action="store_true",
                   help="工作台只做规划，不调用渲染（用于验证）")
    p.add_argument("--mvp-selftest", action="store_true",
                   help="MVP 无渲染自检：状态机 / 白名单 / 恢复 / UI")
    p.add_argument("--health-out", metavar="FILE", default=None,
                   help="把健康总览写成 JSON")
    p.add_argument("--health-report", metavar="FILE", default=None,
                   help="同时写 Markdown 人类可读总览")
    p.add_argument("--contracts", action="store_true",
                   help="跑完整命令契约矩阵（无渲染，正向/负向退出码与异常栈检查）")
    p.add_argument("--contracts-out", metavar="FILE", default=None,
                   help="把命令契约报告写成 JSON")
    p.add_argument("--architecture", action="store_true",
                   help="输出架构依赖图健康报告（静态环/延迟环/自动分层）")
    p.add_argument("--architecture-out", metavar="FILE", default=None,
                   help="把架构依赖图报告写成 JSON")
    p.add_argument("--baseline", action="store_true",
                   help="捕获黄金基线（8 条无渲染命令的输出哈希快照）")
    p.add_argument("--baseline-check", nargs="?", const="auto", metavar="FILE",
                   help="对比当前输出与黄金基线，列漂移项")
    p.add_argument("--baseline-update", nargs="?", const="auto", metavar="FILE",
                   help="刷新黄金基线文件")
    p.add_argument("--baseline-force", action="store_true",
                   help="显式承认基线漂移并强制刷新（记录被忽略的非零退出项供审计）")
    p.add_argument("--impact", metavar="MODULES", default=None,
                   help="变更影响分析：逗号分隔的模块名（如 voice,renderer）")
    p.add_argument("--impact-out", metavar="FILE", default=None,
                   help="把影响分析写成 JSON")
    p.add_argument("--api-snapshot", action="store_true",
                   help="公开 API 签名快照")
    p.add_argument("--api-check", nargs="?", const="auto", metavar="FILE",
                   help="检查 API 破坏性变更")
    p.add_argument("--api-update", nargs="?", const="auto", metavar="FILE",
                   help="刷新 API 签名快照")
    p.add_argument("--verify", nargs="?", const="auto", default=None,
                   metavar="MP4", help="对成片执行质量验收（auto = 用 --out 指定的文件）")
    p.add_argument("--verify-out", default=None, help="验收结果 JSON 路径")
    p.add_argument("--audio-chart", nargs="?", const="auto", default=None,
                   metavar="PNG", help="生成音频质量仪表盘（auto = 成片同名 _audio.png）")
    p.add_argument("--contact-sheet", nargs="?", const="auto", default=None,
                   metavar="PNG", help="按分镜抽帧生成联系表（auto = 成片同名 _contact.png）")
    p.add_argument("--sheet-cols", type=int, default=3, help="联系表列数")
    p.add_argument("--selftest", action="store_true",
                   help="离线自检核心纯函数与编排契约（秒级，不渲染视频）")
    p.add_argument("--karaoke", action="store_true",
                   help="按词级时间码在画面内逐词高亮字幕（不重渲也能补算）")
    p.add_argument("--export-timings", nargs="?", const="auto", default=None,
                   metavar="MP4", help="给已有成片补词级时间码（ASS/JSON）并回填报告")
    p.add_argument("--emit-remotion", metavar="DIR", default=None,
                   help="导出可编辑的 Remotion 工程（React/TSX + 时间线 JSON）到目录后退出")
    p.add_argument("--reverse-video", nargs="?", const="auto", default=None,
                   metavar="MP4", help="从成片反推可编辑 spec / brief / 镜头参考帧")
    p.add_argument("--reverse-dir", metavar="DIR", default=None,
                   help="--reverse-video 的产出目录（默认 <成片名>_reversed/）")
    p.add_argument("--theme-tokens", metavar="JSON", default=None,
                   help="加载自定义配色令牌并注册为可用主题")
    p.add_argument("--theme-export", metavar="JSON", default=None,
                   help="导出一份可改的配色令牌模板后退出")
    p.add_argument("--diff", metavar="OLD_SPEC", default=None,
                   help="与当前 spec/brief 对比，输出变更影响分析与时间轴图后退出")
    p.add_argument("--diff-out", metavar="JSON", default=None,
                   help="--diff 的结构化报告路径")
    p.add_argument("--diff-chart", metavar="PNG", default=None,
                   help="--diff 的时间轴对比图路径")
    p.add_argument("--frames-per-line", type=int, default=14)
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--crf", type=int, default=20)
    p.add_argument("--preset", default=None,
                   help="FFmpeg x264 preset，如 ultrafast / veryfast / medium")
    p.add_argument("--quality", choices=["draft", "standard", "high"], default="standard",
                   help="画质预设：draft 半分辨率快速预览，high 更慢的编码")
    p.add_argument("--scale", type=float, default=1.0,
                   help="画幅缩放系数，迭代时可用 0.5 快速预览")
    p.add_argument("--cache-dir", default=None, help="场景级帧缓存目录，二次渲染可跳过未改动分镜")
    p.add_argument("--srt", default=None)
    p.add_argument("--wav", default=None)
    p.add_argument("--no-exec", action="store_true", help="不真实执行源码")
    p.add_argument("--audio", dest="audio", action="store_true", default=None)
    p.add_argument("--no-audio", dest="audio", action="store_false")
    p.add_argument("--captions", dest="captions", action="store_true", default=None)
    p.add_argument("--no-captions", dest="captions", action="store_false")
    p.add_argument("--dry-run", action="store_true", help="只输出分镜摘要，不渲染")
    p.add_argument("--still", type=int, default=None, help="导出指定帧为 PNG")
    p.add_argument("--emit-spec", nargs="?", const="-", default=None,
                   help="输出覆盖全部场景/转场的模板 spec（- 表示 stdout）")
    p.add_argument("--capabilities", action="store_true", help="列出场景类型、转场、主题后退出")
    return p


def apply_overrides(spec: dict, args) -> dict:
    m = spec["meta"]
    if getattr(args, "aspect", None):
        from .spec import aspect_meta
        am = aspect_meta(args.aspect)
        m.update(aspect_label=args.aspect,
                 caption_reserve=am["caption_reserve"], safe_margin=am["safe_margin"])
        if args.width is None:
            m["width"] = am["width"]
        if args.height is None:
            m["height"] = am["height"]
    for key, val in (("title", args.title), ("subtitle", args.subtitle),
                     ("theme", args.theme), ("width", args.width),
                     ("height", args.height), ("fps", args.fps), ("bpm", args.bpm),
                     ("audio_style", args.audio_style)):
        if val is not None:
            m[key] = val
    if args.audio is not None:
        m["audio"] = args.audio
    if args.voice is not None:
        m["voice"] = args.voice
    for key, val in (("voice_backend", args.voice_backend),
                     ("voice_id", args.voice_id), ("voice_f0", args.voice_f0),
                     ("voice_rate", args.voice_rate), ("duck_db", args.duck_db),
                     ("voice_style", args.voice_style), ("voice_role", args.voice_role),
                     ("auto_voice_roles", False if args.no_auto_voice_roles else None),
                     ("require_neural", args.require_natural_voice or None)):
        if val is not None:
            m[key] = val
    if args.captions is not None:
        m["burn_captions"] = args.captions
    if args.points:
        for s in spec["scenes"]:
            if s["type"] == "recap":
                s["props"]["points"] = args.points.split("|")
    if args.no_exec:
        for c in spec["sources"].values():
            c["execute"] = False
    return spec


def main(argv=None) -> int:
    """包一层：把「要求真人朗读但环境不具备」变成清晰的中文指引，而不是栈回溯。"""
    from .voice import NeuralVoiceUnavailable
    try:
        return _main(argv)
    except NeuralVoiceUnavailable as e:
        print(f"[voice] {e}", file=sys.stderr)
        return 2


def _dry_preflight(spec: dict, args) -> dict:
    """dry-run 里附带轻量预检摘要，不改变原有输出结构与退出码。"""
    try:
        from .preflight import preflight
        pc = VoiceConfig(backend=spec["meta"].get("voice_backend", "auto"),
                         segments_dir=args.voice_segments_dir,
                         external_track=args.voice_track)
        r = preflight(spec, probe_cfg=pc)
        return {"verdict": r["verdict"], "passed": r["passed"],
                "total": r["total"],
                "predicted_verify_failures": r["predicted_verify_failures"],
                "fixes": r["fixes"],
                "estimated_coverage_pct": r["summary"]["estimated_coverage_pct"]}
    except Exception as e:  # noqa: BLE001 - 摘要失败不影响 dry-run
        return {"error": f"{type(e).__name__}: {e}"}


def _main(argv=None) -> int:
    args = build_parser().parse_args(argv)

    # 插件最先加载：capabilities / init / batch / brief / spec 都能看到自定义场景
    if args.plugins:
        from .plugins import install_into_drawers, load_plugins
        loaded = load_plugins(args.plugins)
        from .scenes import DRAWERS
        install_into_drawers(DRAWERS)
        print(f"[plugins] {len(loaded)} 个文件，注册场景: "
              f"{sorted(set(DRAWERS) - set(SCENE_TYPES))}", file=sys.stderr)

    # 主题令牌要在任何 build_storyboard 之前注册
    token_info = None
    if args.theme_tokens:
        from .theme_tokens import register_tokens
        token_info = register_tokens(args.theme_tokens)
        print(f"[theme] {token_info['name']} <- {token_info['path']} "
              f"hash={token_info['hash']} contrast=OK", file=sys.stderr)
    if args.theme_export:
        from .theme_tokens import write_tokens
        from . import themes as _themes
        base = args.theme if args.theme else "midnight"
        _themes.get_theme(base)
        name = os.path.splitext(os.path.basename(args.theme_export))[0] or "custom"
        print("[ok] tokens -> " + write_tokens(args.theme_export, name, base=base))
        return 0

    if args.landing or args.landing_out or args.landing_check:
        from .landing import (render, verify_landing, write_landing,
                              default_path, FORMAT)
        s = render()
        ok, detail = verify_landing(s)
        if args.landing_check:
            p2 = default_path()
            disk_ok, disk_detail = True, "包内无落地页"
            if os.path.isfile(p2):
                disk = open(p2, encoding="utf-8").read()
                disk_ok = disk == s
                disk_detail = ("包内页面与实时渲染逐字节一致" if disk_ok
                               else "包内页面已过期，需 --landing-out landing.html")
            print(json.dumps({"verdict": "PASS" if ok and disk_ok else "FAIL",
                              "format": FORMAT, "detail": detail,
                              "disk_check": disk_ok, "disk_detail": disk_detail,
                              "bytes": len(s.encode())}, ensure_ascii=False, indent=2))
            return 0 if ok and disk_ok else 2
        if args.landing_out:
            write_landing(s, args.landing_out)
            print(json.dumps({"verdict": "PASS" if ok else "FAIL",
                              "format": FORMAT, "detail": detail,
                              "path": os.path.abspath(args.landing_out),
                              "bytes": len(s.encode())},
                             ensure_ascii=False, indent=2))
        else:
            print(s, end="")
        return 0 if ok else 2

    if (args.site_out or args.site_check or args.site_zip or args.site_tar
            or args.deploy_sim or args.ci_scaffold or args.ci_check
            or args.ci_plan or args.pages_scaffold or args.pages_check
            or args.pages_plan):
        from . import deploy
        if args.ci_plan:
            print(json.dumps(deploy.ci_plan(), ensure_ascii=False, indent=2))
            return 0 if not deploy.ci_plan()["unknown"] else 2
        if args.pages_plan:
            pl = deploy.pages_plan()
            print(json.dumps(pl, ensure_ascii=False, indent=2))
            return 0 if not pl["unknown"] else 2
        out = {}
        if args.site_out:
            r = deploy.build_site(args.site_out)
            out["site_build"] = r
            if args.site_zip:
                out["site_zip"] = deploy.site_zip(args.site_zip, args.site_out)
            if args.site_tar:
                out["site_tar"] = deploy.site_tar(args.site_tar, args.site_out)
        elif args.site_tar:
            out["site_tar"] = deploy.site_tar(args.site_tar, "site")
        if args.deploy_sim:
            out["deploy_sim"] = deploy.deploy_sim(args.deploy_sim)
        if args.site_check:
            out["site_check"] = deploy.verify_site(args.site_check)
        if args.ci_scaffold:
            out["ci_scaffold"] = {"path": deploy.write_ci(args.ci_scaffold),
                                  "bytes": len(deploy.ci_yaml().encode())}
        if args.pages_scaffold:
            out["pages_scaffold"] = {
                "path": deploy.write_pages(args.pages_scaffold),
                "bytes": len(deploy.pages_yaml().encode())}
        if args.ci_check:
            p2 = args.ci_check
            txt = open(p2, encoding="utf-8").read() if os.path.isfile(p2) else ""
            out["ci_check"] = deploy.verify_ci(txt)
        if args.pages_check:
            p2 = args.pages_check
            txt = open(p2, encoding="utf-8").read() if os.path.isfile(p2) else ""
            out["pages_check"] = deploy.verify_pages(txt)
        bad = []
        for k, v in out.items():
            if isinstance(v, dict) and v.get("verdict") == "FAIL":
                bad.append(k)
            if isinstance(v, str):
                continue
        print(json.dumps({"verdict": "FAIL" if bad else "PASS",
                          "failing": bad, **out},
                         ensure_ascii=False, indent=2))
        return 2 if bad else 0

    if args.mvp_selftest:
        from .mvp import selftest_mvp
        d = selftest_mvp(args.data_dir)
        print(json.dumps(d, ensure_ascii=False, indent=2))
        return 0 if d["verdict"] == "PASS" else 2

    if args.serve:
        from .mvp import serve
        srv, store = serve(args.host, args.port, args.data_dir,
                           render=not args.no_render)
        print(f"[mvp] http://{args.host}:{args.port} / data={store.root} / "
              f"render={not args.no_render}", file=sys.stderr)
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            srv.server_close()
        return 0

    if args.version:
        from .metadata import truth
        t = truth()
        print(json.dumps({"package": "code2video", "version": t["version"],
                          "derived_by": t["derived_by"],
                          "quality_checks": t["quality_checks"],
                          "selftests": t["selftests"],
                          "commands": t["command_count"]},
                         ensure_ascii=False, indent=2))
        return 0
    if args.no_cache:
        from . import gate_cache
        gate_cache.set_enabled(False)
    if args.cache_stats:
        from . import gate_cache
        cp = gate_cache._cache_path()
        disk = json.load(open(cp, encoding="utf-8")) if os.path.isfile(cp) else {}
        st = gate_cache.stats()
        ok, detail = gate_cache.verify_cache(disk)
        print(json.dumps({"stats": st, "self_check": ok, "detail": detail},
                         ensure_ascii=False, indent=2))
        return 0 if ok else 2
    if args.gate_cache_clear:
        from . import gate_cache, healthcheck
        a, b = gate_cache.clear(), healthcheck.clear_health_cache()
        print(json.dumps({"verdict": "PASS", "command_cache": a,
                          "health_cache": b}, ensure_ascii=False, indent=2))
        return 0

    if (args.health or args.health_out or args.health_report
            or args.health_full or args.health_fresh):
        from .healthcheck import (run_health, verify_health_check, write_health)
        h = run_health(quick=not args.health_full,
                       use_cache=not args.health_fresh)
        ok, detail = verify_health_check(h)
        if args.health_out or args.health_report:
            jp = args.health_out or os.path.abspath("health.json")
            write_health(h, jp, args.health_report)
            print(json.dumps({"verdict": h["verdict"],
                              "passed": h["passed"], "gates": h["gates"],
                              "first_failure": h["first_failure"],
                              "self_check": ok, "detail": detail,
                              "total_elapsed_sec": h["total_elapsed_sec"],
                              "path": os.path.abspath(jp),
                              "report": os.path.abspath(args.health_report)
                              if args.health_report else None},
                             ensure_ascii=False, indent=2))
        elif args.health_full:
            print(json.dumps({"verdict": h["verdict"],
                              "passed": h["passed"], "gates": h["gates"],
                              "self_check": ok, "detail": detail},
                             ensure_ascii=False, indent=2))
        else:
            print(json.dumps(h, ensure_ascii=False, indent=2))
        return 0 if h["verdict"] == "PASS" and ok else 2

    if args.baseline or args.baseline_check or args.baseline_update:
        from .baseline import (capture, compare, verify_baseline, write_baseline,
                               default_path)
        path = (default_path() if (args.baseline_update or args.baseline_check) == "auto"
                else (args.baseline_update or args.baseline_check))
        if args.baseline_update:
            b = capture()
            # 绝不把门禁坏状态固化成「黄金」基线，否则后续恢复正常反被判漂移
            bad = [{"name": r["name"], "exit": r["exit"]}
                   for r in b["rows"] if r["exit"] != 0]
            if bad and not args.baseline_force:
                # 有意变更（新增命令/版本）会让 capabilities 漂移，下游门禁
                # 因旧基线而 FAIL；此时守卫与刷新形成死锁，需显式 force 打破。
                print(json.dumps({"verdict": "FAIL",
                                  "reason": "待固化命令存在非零退出，拒绝刷新基线",
                                  "bad": bad,
                                  "hint": "先修复失败命令；若是有意变更导致的基线漂移，"
                                          "用 --baseline-force 显式刷新并审计"},
                                 ensure_ascii=False, indent=2))
                return 2
            ok, detail = verify_baseline(b)
            backup = (open(path, encoding="utf-8").read()
                      if os.path.isfile(path) else None)
            write_baseline(b, path)
            # 两阶段稳定化：第一轮若含「因旧基线漂移而失败」的自指坏状态，
            # 写盘后下游门禁即恢复；再捕获一次，只固化稳定态，绝不把
            # FAIL 状态写成黄金基线。否则回滚并明确报错。
            rounds, stabilized, final_bad = 1, False, bad
            if bad and args.baseline_force:
                b2 = capture()
                final_bad = [{"name": r["name"], "exit": r["exit"]}
                             for r in b2["rows"] if r["exit"] != 0]
                rounds = 2
                if not final_bad:
                    b, ok, detail = b2, *verify_baseline(b2)
                    write_baseline(b, path)
                    stabilized = True
                else:
                    if backup is not None:
                        open(path, "w", encoding="utf-8").write(backup)
                    else:
                        os.remove(path)
                    print(json.dumps({"verdict": "FAIL",
                                      "reason": "稳定化第二轮仍有非零退出，基线已回滚",
                                      "bad": final_bad, "rounds": rounds},
                                     ensure_ascii=False, indent=2))
                    return 2
            print(json.dumps({"verdict": "PASS" if ok else "FAIL",
                              "detail": detail, "path": os.path.abspath(path),
                              "cases": b["cases"], "forced": bool(bad),
                              "forced_bad": bad if bad else [],
                              "rounds": rounds, "stabilized": stabilized,
                              "final_bad": final_bad},
                             ensure_ascii=False, indent=2))
            return 0 if ok else 2
        if args.baseline_check:
            if not os.path.isfile(path):
                print(json.dumps({"verdict": "FAIL", "reason": "缺基线文件",
                                  "path": os.path.abspath(path),
                                  "hint": "先跑 --baseline-update"},
                                 ensure_ascii=False, indent=2))
                return 2
            base = json.load(open(path, encoding="utf-8"))
            ok, detail = verify_baseline(base)
            cur = capture()
            r = compare(cur, base)
            r["baseline_self_check"] = ok
            r["baseline_detail"] = detail
            if not args.baseline:
                r = {k: v for k, v in r.items()
                     if k in ("format", "verdict", "cases", "drift",
                              "missing_cases", "extra_cases",
                              "baseline_self_check")}
            print(json.dumps(r, ensure_ascii=False, indent=2))
            return 0 if r["verdict"] == "PASS" and ok else 2
        print(json.dumps(capture(), ensure_ascii=False, indent=2))
        return 0
    if args.impact or args.impact_out:
        from .impact import analyze, verify_impact, write_impact
        mods = [x.strip() for x in (args.impact or "metadata").split(",") if x.strip()]
        a = analyze(mods)
        ok, detail = verify_impact(a)
        if args.impact_out:
            write_impact(a, args.impact_out)
        print(json.dumps(a if not args.impact_out else
                         {"verdict": "PASS" if ok else "FAIL", "detail": detail,
                          "changed": mods, "affected_count": a["affected_count"],
                          "command_count": a["command_count"]},
                         ensure_ascii=False, indent=2))
        return 0 if ok else 2
    if args.api_snapshot or args.api_check or args.api_update:
        from .api_contract import (snapshot, compare, verify_snapshot,
                                  write_snapshot, default_path)
        path = (default_path() if (args.api_update or args.api_check) == "auto"
                else (args.api_update or args.api_check))
        if args.api_update:
            s = snapshot()
            ok, detail = verify_snapshot(s)
            write_snapshot(s, path)
            print(json.dumps({"verdict": "PASS" if ok else "FAIL",
                              "detail": detail, "path": os.path.abspath(path),
                              "names": s["names"]}, ensure_ascii=False, indent=2))
            return 0 if ok else 2
        if args.api_check:
            if not os.path.isfile(path):
                print(json.dumps({"verdict": "FAIL", "reason": "缺 API 快照",
                                  "path": os.path.abspath(path)},
                                 ensure_ascii=False, indent=2))
                return 2
            base = json.load(open(path, encoding="utf-8"))
            ok, detail = verify_snapshot(base)
            r = compare(snapshot(), base)
            r["snapshot_self_check"] = ok
            r["snapshot_detail"] = detail
            print(json.dumps(r, ensure_ascii=False, indent=2))
            return 0 if r["verdict"] == "PASS" and ok else 2
        print(json.dumps(snapshot(), ensure_ascii=False, indent=2))
        return 0

    if args.architecture or args.architecture_out:
        try:
            from .architecture import health, write_graph
            h = health()
        except Exception as exc:  # noqa: BLE001
            # 静态环会让 import 期失败；架构命令也要给结构化结论而非 traceback
            print(json.dumps({"verdict": "FAIL", "reason": "依赖图构建失败",
                              "error": f"{type(exc).__name__}: {exc}"},
                             ensure_ascii=False, indent=2))
            return 2
        if args.architecture_out:
            h["path"] = write_graph(h, args.architecture_out)
        if args.architecture and not args.architecture_out:
            print(json.dumps(h, ensure_ascii=False, indent=2))
        else:
            print(json.dumps({"verdict": h["verdict"],
                              "modules": h["modules"],
                              "static_edges": h["static_edges"],
                              "lazy_edges": h["lazy_edges"],
                              "static_cycles": len(h["static_cycles"]),
                              "merged_cycles": h["merged_cycles"],
                              "graph_sha256": h["graph_sha256"],
                              "path": h.get("path")}, ensure_ascii=False, indent=2))
        return 0 if h["verdict"] == "PASS" else 2
    if args.contracts or args.contracts_out:
        from .contracts import run_contracts, verify_contracts, write_contracts
        c = run_contracts()
        ok, detail = verify_contracts(c)
        if args.contracts_out:
            write_contracts(c, args.contracts_out)
        if args.contracts and not args.contracts_out:
            print(json.dumps(c, ensure_ascii=False, indent=2))
        else:
            print(json.dumps({"verdict": c["verdict"],
                              "passed": c["passed"], "cases": c["cases"],
                              "self_check": ok, "detail": detail},
                             ensure_ascii=False, indent=2))
        return 0 if c["verdict"] == "PASS" and ok else 2

    if args.tech_audit or args.tech_audit_out:
        from .tech_audit import audit, verify_audit, write_audit
        a = audit()
        ok, detail = verify_audit(a)
        out_path = None
        if args.tech_audit_out:
            # 不把 path 塞进报告：否则落盘内容多一个字段，哈希复算会不一致
            out_path = write_audit(a, args.tech_audit_out)
            ok2, detail2 = verify_audit(json.load(open(out_path, encoding="utf-8")))
            ok = ok and ok2
            detail += f" / 落盘复算 {detail2}"
        if args.tech_audit and not args.tech_audit_out:
            print(json.dumps(a, ensure_ascii=False, indent=2))
        else:
            print(json.dumps({"verdict": a["verdict"],
                              "passed": a["passed"], "total": a["total"],
                              "audit_sha256": a["audit_sha256"],
                              "self_check": ok, "detail": detail,
                              "path": out_path}, ensure_ascii=False, indent=2))
        return 0 if a["verdict"] == "PASS" and ok else 2

    if args.review_deck is not None:
        from .review_deck import render_review, verify_review
        dd = os.path.abspath(args.review_deck)
        r = render_review(dd)
        ok, detail = verify_review(dd)
        print(json.dumps({"ok": ok, "detail": detail, "path": r["path"],
                          "scenes": r["scenes"], "words": r["words"],
                          "vtt_cues": r["vtt"]["cues"]},
                         ensure_ascii=False, indent=2))
        return 0 if ok else 2
    if args.product_batch is not None:
        from .product_batch import run as run_pbatch, plan as pbatch_plan
        mp = os.path.abspath(args.product_batch)
        out = os.path.abspath(args.batch_out) if args.batch_out else \
            os.path.join(os.path.dirname(mp), "product_batch")
        r = run_pbatch(mp, out, dry_run=args.product_batch_dry_run,
                       only_changed=args.only_changed)
        print(json.dumps({k: v for k, v in r.items() if k != "results"}
                         | {"results": [{kk: vv for kk, vv in x.items()
                                        if kk != "delivery"}
                                       | ({"verify": (x.get("delivery") or {})
                                           .get("verify", {}).get("verdict")}
                                          if x.get("delivery") else {})
                                       for x in r["results"]]},
                        ensure_ascii=False, indent=2))
        return 0 if r["ok"] else 2

    if args.paradigms or args.paradigm_json:
        from .paradigm import paradigm_map, write_map, markdown_table
        root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        m = paradigm_map(root)
        if args.paradigm_json:
            m["path"] = write_map(args.paradigm_json, root)
        if args.paradigms and not args.paradigm_json:
            print(markdown_table(root))
        else:
            print(json.dumps(m, ensure_ascii=False, indent=2))
        return 0
    if args.voice_features:
        from .alignment import feature_table
        print(json.dumps(feature_table(), ensure_ascii=False, indent=2))
        return 0
    if args.alignment_check:
        from .alignment import verify_contract
        ok, detail = verify_contract()
        print(json.dumps({"verdict": "PASS" if ok else "FAIL", "detail": detail},
                         ensure_ascii=False, indent=2))
        return 0 if ok else 1
    if args.timeline_check:
        from .timeline import check_laws
        r = check_laws()
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0 if r["verdict"] == "PASS" else 1
    if args.gate is not None:
        from .standards import gate_from_files, write_gate
        mp4 = os.path.abspath(args.out if args.gate == "auto" else args.gate)
        g = gate_from_files(mp4, args.report, standard=args.standard, srt=args.srt)
        out = os.path.splitext(mp4)[0] + "_gate.json"
        write_gate(g, out)
        print(json.dumps({"verdict": g["verdict"],
                          "L0": f"{g['L0']['passed']}/{g['L0']['total']}",
                          "failed": g["L0"]["failed"], "L1": g["L1"]["total"],
                          "path": out}, ensure_ascii=False, indent=2))
        return 0 if g["verdict"] == "PASS" else 2
    if args.build_manifest is not None:
        from .buildgraph import build_manifest, verify_manifest, write_manifest
        from .snapshot import read_snapshot
        rp = args.report
        if rp and os.path.isfile(rp):
            rep = json.load(open(rp, encoding="utf-8"))
        else:
            mp4 = args.out
            rp = os.path.splitext(mp4)[0] + "_report.json"
            rep = json.load(open(rp, encoding="utf-8"))
        spec = read_snapshot(rep)
        if spec is None and args.spec:
            from .spec import load_spec as _load_spec
            spec = _load_spec(args.spec)
        if spec is None:
            print("[FAIL] 需要 --spec 或报告内含 spec_snapshot 才能生成构建清单",
                  file=sys.stderr)
            return 2
        out = rep.get("output") or args.out
        m = build_manifest(spec, out=out, report=rep)
        ok, detail = verify_manifest(m, spec)
        path = write_manifest(m, args.build_manifest)
        print(json.dumps({"ok": ok, "detail": detail, "key": m["build_key_short"],
                          "path": path}, ensure_ascii=False, indent=2))
        return 0 if ok else 2

    if args.provenance is not None:
        from .provenance import find_report, lineage_tree
        mp4 = os.path.abspath(args.out if args.provenance == "auto"
                              else args.provenance)
        rp = find_report(mp4, args.report)
        rep = json.load(open(rp, encoding="utf-8"))
        t = lineage_tree(rep)
        print(json.dumps({"video": os.path.basename(mp4), "report": rp,
                          **t}, ensure_ascii=False, indent=2))
        return 0 if t["ok"] else 2

    # 成片剪辑编排：清单 -> 组合 spec -> 复用后续预检/门禁/渲染/验收主流程
    remix_state = None
    if args.remix is not None:
        from .remix import load_manifest, remix, write_spec
        mf, mbase = load_manifest(args.remix)
        remix_state = remix(mf, base_dir=mbase)
        public = {k: v for k, v in remix_state.items() if k != "spec"}
        if remix_state["ok"] and args.remix_spec:
            public["spec_path"] = write_spec(remix_state["spec"], args.remix_spec)
        if args.remix_plan or not remix_state["ok"]:
            print(json.dumps(public, ensure_ascii=False, indent=2))
            return 0 if remix_state["ok"] else 2
        if mf.get("out") and args.out == "output/demo.mp4":
            # 显式 --out 优先于清单里的 out
            args.out = mf["out"] if os.path.isabs(mf["out"]) \
                else os.path.join(mbase, mf["out"])
        if args.report == "render_report.json":  # 未显式指定时跟随成片名
            args.report = os.path.splitext(args.out)[0] + "_report.json"
        print(f"[remix] {remix_state['scenes']} 镜头 / "
              f"{remix_state['duration_sec']}s / "
              f"素材 {len(remix_state['clips'])} 支 / "
              f"无损={remix_state['lossless']}", file=sys.stderr)
        for w in remix_state["warnings"]:
            print(f"[remix] warning: {w}", file=sys.stderr)

    if args.reverse_video is not None:
        from .reverse import reverse_video, validate_reverse
        mp4 = args.out if args.reverse_video == "auto" else args.reverse_video
        mp4 = os.path.abspath(mp4)
        target = args.reverse_dir or (os.path.splitext(mp4)[0] + "_reversed")
        r = reverse_video(mp4, target, report=args.report, force=args.force)
        v = validate_reverse(target)
        print(json.dumps({"reverse": r, "validate": v}, ensure_ascii=False, indent=2))
        return 0 if v["ok"] else 1
    if args.export_timings is not None:
        from .timing_export import export_word_timings
        mp4 = args.out if args.export_timings == "auto" else args.export_timings
        r = export_word_timings(mp4, args.report)
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0
    if args.selftest:
        from .selftest import run_selftest
        r = run_selftest()
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0 if r["verdict"] == "PASS" else 1
    if args.contact_sheet is not None:
        from .contact_sheet import render_contact_sheet
        mp4 = args.out if args.contact_sheet == "auto" else args.contact_sheet
        path = os.path.splitext(mp4)[0] + "_contact.png"
        print("[ok] contact sheet -> " + render_contact_sheet(
            mp4, args.report, path, cols=max(1, args.sheet_cols)))
        return 0
    if args.capabilities:
        # 全部元数据由 metadata.truth() 从 AST 与 parser 推导，不再手写计数
        from .metadata import export_capabilities
        from .plugins import describe
        print(json.dumps(export_capabilities(describe()["plugins"]),
                         ensure_ascii=False, indent=2))
        return 0
    if args.presets:
        from .presets import list_recipes
        print(json.dumps(list_recipes(), ensure_ascii=False, indent=2))
        return 0
    if args.init:
        from .studio import init_project
        r = init_project(args.init, recipe=args.recipe or "tutorial", force=args.force)
        print(f"[ok] 工程 -> {r['path']}（配方 {r['recipe']}）")
        for f in r["files"]:
            print("  -", f)
        return 0
    if args.batch:
        from .studio import run_batch
        r = run_batch(args.batch, dry_run=args.batch_dry_run,
                      only_changed=args.only_changed)
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0 if r["ok"] == r["total"] else 1
    if args.voice_list:
        from .voice import EDGE_ZH_VOICES
        online, err = [], ""
        try:
            import asyncio, ssl
            import edge_tts
            import edge_tts.voices as ev
            import edge_tts.communicate as ec
            ca = os.environ.get("SSL_CERT_FILE")
            if ca and os.path.isfile(ca):
                ctx = ssl.create_default_context(cafile=ca)
                ev.SSL_CTX = ec.SSL_CTX = ctx
            voices = asyncio.run(edge_tts.list_voices())
            online = [{"name": v["ShortName"], "gender": v["Gender"],
                       "locale": v["Locale"]}
                      for v in voices if str(v.get("Locale", "")).startswith("zh-")]
        except Exception as e:  # noqa: BLE001
            err = f"{type(e).__name__}: {str(e)[:100]}"
        print(json.dumps({
            "online_zh_voices": online,
            "online_error": err or None,
            "builtin_zh_voices": EDGE_ZH_VOICES,
            "note": "在线列表不可达时用内置清单；--voice-id / voice_roles[].voice 指定音色",
        }, ensure_ascii=False, indent=2))
        return 0
    if args.voice_probe:
        from .voice import probe_backends
        cfg = VoiceConfig(external_track=args.voice_track,
                          segments_dir=args.voice_segments_dir)
        print(json.dumps({"backends": probe_backends(cfg),
                          "note": "neural = 真人级（edge-tts / sherpa-onnx / piper-onnx / "
                                  "外部音轨）；local-prosody 是共振峰合成，不是真人朗读；"
                                  "用 --require-natural-voice 禁止静默降级"},
                         ensure_ascii=False, indent=2))
        return 0
    if args.audio_forensics:
        from .audio_forensics import voice_forensics, speaker_timbre
        from .verify import _decode
        mp4 = args.out if args.audio_forensics == "auto" else args.audio_forensics
        rp = args.report or os.path.splitext(mp4)[0] + "_report.json"
        if not os.path.isfile(rp):
            rp = os.path.splitext(mp4)[0] + "_report.json"
        rep = json.load(open(rp, encoding="utf-8")) if os.path.isfile(rp) else {}
        q = rep.get("audio_master", {})
        pcm = _decode(mp4)
        f = voice_forensics(pcm, q.get("segments", []), q)
        t = speaker_timbre(pcm, q.get("segments", []))
        print(json.dumps({"file": os.path.abspath(mp4), "report": rp,
                          "declared_neural": bool(q.get("require_neural")),
                          "forensics": f, "speaker_timbre": t},
                         ensure_ascii=False, indent=2))
        return 0
    if args.voice_preview is not None:
        from .audio_forensics import preview_text
        from .voice import (EdgeTTSBackend, probe_backends, EDGE_ZH_VOICES)
        from .mix import write_wav_f32
        text = preview_text("" if args.voice_preview == "auto" else args.voice_preview)
        vid = args.voice_id or m.get("voice_id", "zh-CN-XiaoxiaoNeural")
        cfg = VoiceConfig(backend="edge", voice=vid,
                          style=args.voice_style or "narration",
                          voice_role=args.voice_role or "")
        if not probe_backends(cfg)["edge-tts"] or not probe_backends(cfg)["neural_ready"]:
            print(json.dumps({"error": "Edge 朗读服务不可达，无法生成试听样音",
                              "text": text, "voice": vid,
                              "builtin_zh_voices": EDGE_ZH_VOICES,
                              "hint": "服务可达的机器上重试；或先逐句生成音轨目录"
                                      "（tools/make_neural_track.py）再出片"},
                             ensure_ascii=False, indent=2))
            return 2
        wav = EdgeTTSBackend().synth(text, cfg)
        out = args.preview_out or os.path.join("output", f"voice_preview_{vid}.wav")
        os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
        write_wav_f32(out, wav)
        print(json.dumps({"ok": True, "out": os.path.abspath(out),
                          "text": text, "voice": vid, "style": cfg.style,
                          "duration_sec": round(len(wav) / 44100, 2)},
                         ensure_ascii=False, indent=2))
        return 0
    if args.verify is not None:
        from .verify import verify
        mp4 = args.out if args.verify == "auto" else args.verify
        r = verify(mp4, args.report, args.srt, args.wav)
        target = args.verify_out or (os.path.splitext(mp4)[0] + "_verify.json")
        os.makedirs(os.path.dirname(os.path.abspath(target)) or ".", exist_ok=True)
        with open(target, "w", encoding="utf-8") as f:
            json.dump(r, f, ensure_ascii=False, indent=2)
        for c in r["checks"]:
            if not c["pass"]:
                print(f"[FAIL] {c['check']}: {c['detail']}")
        print(f"[{r['verdict']}] {r['passed']}/{r['total']} checks -> {target}")
        return 0 if r["verdict"] == "PASS" else 1
    if args.audio_chart is not None:
        from .audio_report import render_chart
        mp4 = args.out if args.audio_chart == "auto" else args.audio_chart
        path = os.path.splitext(mp4)[0] + "_audio.png"
        print("[ok] chart -> " + render_chart(mp4, args.report, path, args.wav))
        return 0
    if args.emit_spec is not None:
        spec = template_spec(os.getcwd())
        spec.pop("_base_dir", None)
        text = json.dumps(spec, ensure_ascii=False, indent=2)
        if args.emit_spec == "-":
            print(text)
        else:
            with open(args.emit_spec, "w", encoding="utf-8") as f:
                f.write(text + "\n")
            print(f"[ok] spec -> {args.emit_spec}")
        return 0
    if not args.spec and not args.code and not args.brief and args.remix is None:
        print("需要 --brief / --spec / --code / --remix；用 --init 建工程，"
              "--presets 看配方，--capabilities 看能力清单", file=sys.stderr)
        return 2

    if args.remix is not None:
        spec = copy.deepcopy(remix_state["spec"])
    elif args.brief:
        from .brief import expand_brief, load_brief
        b = load_brief(args.brief)
        if args.recipe:
            b["recipe"] = args.recipe
        if args.aspect:
            b["aspect"] = args.aspect
        # 命令行覆盖常用需求参数
        for key, val in (("title", args.title), ("subtitle", args.subtitle),
                         ("theme", args.theme), ("music", args.audio_style),
                         ("width", args.width), ("height", args.height),
                         ("fps", args.fps), ("bpm", args.bpm)):
            if val is not None:
                b[key] = val
        if args.points:
            b["points"] = args.points.split("|")
        spec, plan_info = expand_brief(b)
        if args.emit_plan:
            os.makedirs(os.path.dirname(os.path.abspath(args.emit_plan)) or ".", exist_ok=True)
            with open(args.emit_plan, "w", encoding="utf-8") as f:
                json.dump(spec, f, ensure_ascii=False, indent=2)
            print(f"[ok] 展开后的 spec -> {args.emit_plan}（配方 {plan_info['recipe']}，"
                  f"{plan_info['scene_count']} 镜头）")
            return 0
        if args.plan:
            sb = build_storyboard(spec, get_theme(spec["meta"]["theme"]))
            print(json.dumps({"plan": plan_info, "meta": spec["meta"],
                              "scenes": storyboard_summary(sb),
                              "layout_check": check_layout(sb)},
                             ensure_ascii=False, indent=2))
            return 0
        print(f"[brief] 配方={plan_info['recipe']} / {plan_info['scene_count']} 镜头 / "
              f"目标 {plan_info['target_duration_sec']}s -> "
              f"实排 {plan_info['planned_duration_sec']}s / "
              f"自动旁白 {plan_info['narration_auto_generated']} 段", file=sys.stderr)
    elif args.spec:
        spec = load_spec(args.spec)
    else:
        paths = args.code
        for path in paths:
            if not os.path.isfile(path):
                print(f"[skip] 文件不存在: {path}", file=sys.stderr)
                return 2
        spec = default_spec(
            paths, title=args.title or "代码讲解",
            subtitle=args.subtitle or "Video as Code · 本地确定性渲染",
            points=args.points.split("|") if args.points else None,
            execute=not args.no_exec, language=args.language,
            theme=args.theme or "midnight", width=args.width or 960,
            height=args.height or 540, fps=args.fps or 24,
            frames_per_line=args.frames_per_line,
        )
    if args.emit_ir:
        from .ir import ir_from_spec, write_ir, verify_ir
        ir = ir_from_spec(spec)
        ok, detail = verify_ir(ir, spec)
        path = write_ir(ir, args.emit_ir)
        print(json.dumps({"ok": ok, "detail": detail, "path": path,
                          "sha256": ir["content_sha256"]}, ensure_ascii=False, indent=2))
        return 0 if ok else 2
    if args.layout_solve:
        from .constraints import solve
        # build_storyboard / get_theme 用模块顶部导入，勿在分支内重复导入（会遮蔽全局名）
        sb = build_storyboard(spec, get_theme(spec["meta"]["theme"]))
        r = solve(sb, sb.theme)
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0 if r["verdict"] == "PASS" else 2

    spec = apply_overrides(spec, args)
    if token_info:
        m = spec["meta"]
        m["theme"] = args.theme or token_info["name"]
        m["theme_tokens_hash"] = token_info["hash"]
        m["theme_tokens_norm"] = token_info["tokens"]

    if args.product_build is not None:
        from .product_build import deliver
        r = deliver(spec, args.product_build, standard=args.standard,
                    workers=args.workers)
        print(json.dumps(r, ensure_ascii=False, indent=2))
        print(f"[product] {'可发布' if r['ok'] else '阻断发布'} -> "
              f"{r['delivery_dir']}", file=sys.stderr)
        return 0 if r["ok"] else 2

    if args.voice_plan is not None:
        from .voice_plan import voice_plan, write_voice_plan
        plan = voice_plan(spec)
        out = args.voice_plan
        if out == "auto":
            stem = os.path.splitext(args.out)[0]
            out = stem + "_voice_plan." + ("csv" if args.voice_plan_format == "csv"
                                           else "md" if args.voice_plan_format == "md"
                                           else "json")
        path = write_voice_plan(plan, out, args.voice_plan_format)
        print(json.dumps({"ok": True, "out": path, "format": args.voice_plan_format,
                          "segments": plan["segment_count"],
                          "total_target_speech_sec": plan["total_target_speech_sec"],
                          "usage": plan["usage"]}, ensure_ascii=False, indent=2))
        return 0
    if args.voice_doctor:
        from .voice_plan import doctor_track
        r = doctor_track(args.voice_doctor, spec)
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0 if r["verdict"] == "PASS" else 2

    if args.attach_snapshot is not None:
        from .snapshot import attach_snapshot
        mp4 = args.out if args.attach_snapshot == "auto" else args.attach_snapshot
        r = attach_snapshot(mp4, spec, args.report)
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0 if r["ok"] else 2

    if args.autofix or args.fix_then_render:
        from .autofix import autofix, write_autofix
        pc = VoiceConfig(backend=spec["meta"].get("voice_backend", "auto"),
                         segments_dir=args.voice_segments_dir,
                         external_track=args.voice_track)
        fix = autofix(spec, probe_cfg=pc)
        audit = {"before": fix["before"], "after": fix["after"],
                 "changes": fix["changes"], "skipped": fix["skipped"],
                 "rounds": fix["rounds"], "errors_left": fix["errors_left"],
                 "resolved": fix["resolved"], "idempotent": fix["idempotent"],
                 "spec_sha256": fix["spec_sha256"], "note": fix["note"]}
        if args.autofix:
            paths = write_autofix(fix, args.autofix)
            print(json.dumps({**audit, **paths}, ensure_ascii=False, indent=2))
            return 0 if fix["resolved"] else 2
        # 修完继续渲染：spec 就地替换，审计写到成片同名文件
        rp = os.path.splitext(args.out)[0] + "_autofix.json"
        with open(rp, "w", encoding="utf-8") as f:
            json.dump(audit, f, ensure_ascii=False, indent=2)
        if not fix["resolved"]:
            print(json.dumps({**audit, "report": os.path.abspath(rp)},
                             ensure_ascii=False, indent=2))
            print("[autofix] 仍有无法自动修复的 error 项，已停止出片", file=sys.stderr)
            return 2
        spec = fix["spec"]
        if args.preflight is not None or args.strict_preflight:
            pass  # 后续预检分支会用修好的 spec 复核
        else:
            print(f"[autofix] {len(fix['changes'])} 处改动，预检 "
                  f"{fix['after']['verdict']}，审计 -> {os.path.abspath(rp)}",
                  file=sys.stderr)

    if args.preflight is not None or args.strict_preflight:
        from .preflight import preflight, write_preflight
        pc = VoiceConfig(backend=spec["meta"].get("voice_backend", "auto"),
                         segments_dir=args.voice_segments_dir,
                         external_track=args.voice_track)
        pf = preflight(spec, probe_cfg=pc)
        out = None
        if args.preflight and args.preflight != "auto":
            out = write_preflight(pf, args.preflight)
        if args.preflight is not None:
            print(json.dumps({**({"out": out} if out else {}), **pf},
                             ensure_ascii=False, indent=2))
            return 0 if pf["verdict"] != "FAIL" else 2
        if args.strict_preflight and pf["verdict"] == "FAIL":
            print(json.dumps(pf, ensure_ascii=False, indent=2))
            print("[preflight] 已拒绝渲染；修复上述 error 项或去掉 --strict-preflight",
                  file=sys.stderr)
            return 2

    if args.diff:
        from .diff import diff_specs, diff_chart, write_diff
        from .spec import load_spec as _load
        old = _load(args.diff)
        d = diff_specs(old, spec)
        stem = os.path.splitext(args.out)[0]
        jp = args.diff_out or stem + "_diff.json"
        cp = args.diff_chart or stem + "_diff.png"
        write_diff(d, jp)
        diff_chart(d, cp)
        print(json.dumps({"diff": d["summary"], "counts": d["counts"],
                          "verdict": d["verdict"],
                          "report": os.path.abspath(jp),
                          "chart": os.path.abspath(cp)},
                         ensure_ascii=False, indent=2))
        return 0

    if args.emit_remotion:
        from .remotion_export import export_remotion, validate_project
        sb0 = build_storyboard(spec, get_theme(spec["meta"]["theme"]))
        audio = args.wav or (os.path.splitext(args.out)[0] + ".wav")
        r = export_remotion(sb0, args.emit_remotion,
                            audio_path=audio if os.path.isfile(audio) else None,
                            force=args.force)
        v = validate_project(args.emit_remotion)
        print(json.dumps({"export": r, "validate": v}, ensure_ascii=False, indent=2))
        return 0 if v["ok"] else 1

    m = spec["meta"]
    voice_cfg = VoiceConfig(
        backend=m.get("voice_backend", "auto") if m.get("voice", True) else "none",
        voice=m.get("voice_id", "zh-CN-YunxiNeural"),
        f0=float(m.get("voice_f0", 132.0)),
        rate=float(m.get("voice_rate", 1.0)),
        style=m.get("voice_style", "narration"),
        voice_role=m.get("voice_role", ""),
        auto_voice_roles=bool(m.get("auto_voice_roles", True)),
        volume=float(m.get("voice_volume", 1.0)),
        external_track=args.voice_track,
        segments_dir=args.voice_segments_dir,
        require_neural=bool(m.get("require_neural", False)),
    )
    scale = args.scale * (0.6 if args.quality == "draft" else 1.0)
    if scale != 1.0:
        m["width"] = max(320, int(m["width"] * scale) // 2 * 2)
        m["height"] = max(180, int(m["height"] * scale) // 2 * 2)
    preset = args.preset or ("ultrafast" if args.quality == "draft"
                             else "medium" if args.quality == "high" else "veryfast")
    crf = args.crf if args.preset else (26 if args.quality == "draft"
                                        else min(args.crf, 18) if args.quality == "high" else args.crf)

    sb = build_storyboard(spec, get_theme(m["theme"]))
    print(f"[spec] {len(sb.scenes)} scenes / {sb.total_frames} frames / "
          f"{sb.total_frames / sb.fps:.2f}s / {sb.width}x{sb.height}@{sb.fps} / "
          f"theme={sb.theme.name} / bpm={sb.bpm:g}", file=sys.stderr)

    if args.dry_run:
        print(json.dumps({
            "meta": sb.meta, "total_frames": sb.total_frames,
            "duration_sec": round(sb.total_frames / sb.fps, 2),
            "scenes": storyboard_summary(sb),
            "sources": {k: {"filename": v["filename"], "language": v["language"],
                            "status": v["status"]} for k, v in sb.sources.items()},
            "layout_check": check_layout(sb),
            "preflight": _dry_preflight(spec, args),
        }, ensure_ascii=False, indent=2))
        return 0

    if args.still is not None:
        still = os.path.splitext(args.out)[0] + f"_f{args.still:04d}.png"
        print(render_still(min(args.still, sb.total_frames - 1), sb, still))
        return 0

    report = render_video(
        sb, args.out, workers=args.workers, crf=crf,
        cache_dir=args.cache_dir, srt_path=args.srt, audio_path=args.wav,
        preset=preset, voice_cfg=voice_cfg, karaoke=args.karaoke or None,
    )
    # 输入快照已由 render_video 下沉注入，此处无需重复处理
    if remix_state is not None:
        report["remix"] = {k: v for k, v in remix_state.items()
                           if k != "spec"}
    prov = spec["meta"].get("provenance")
    if isinstance(prov, dict):
        report["provenance"] = copy.deepcopy(prov)
    save_report(report, args.report)
    print(f"[ok] {args.out}  {report['duration_sec']}s / {report['total_frames']}f / "
          f"{report['render_sec']}s / deterministic={report['deterministic']} / "
          f"cache_hits={report['cache_hits']} / audio={bool(report['audio'])}")
    print(f"[ok] report -> {args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
