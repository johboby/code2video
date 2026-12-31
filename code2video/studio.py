"""工作台：项目脚手架、批量编排、分镜导出。

让「自定义需求做视频」变成可复制的工程流程：init 建项目 → 写需求 →
plan 审分镜 → render 出片 → verify 体检；或一条 manifest 批量出多支视频。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil

from .brief import expand_brief, load_brief
from .encoder import render_video
from .planner import build_storyboard
from .presets import list_recipes
from .spec import validate_spec
from .themes import get_theme
from .verify import verify
from .voice import VoiceConfig

SCAFFOLD_BRIEF = {
    "title": "你的视频标题",
    "subtitle": "一句话说明",
    "tone": "专业",
    "audience": "开发者",
    "duration": 30,
    "recipe": "tutorial",
    "points": [
        "第一件想讲清楚的事",
        "第二件想讲清楚的事",
        "最后给一个结论",
    ],
    "metrics": [{"label": "效率", "value": 3.2, "suffix": " 倍"}],
}

NATURAL_BRIEF = """# 用三句话讲清缓存
副标题：给新同事的入门说明
时长：28秒
风格：轻快
受众：刚接手项目的工程师
意图：教程

要点：
- 缓存命中的帧不用重新画
- 改一个分镜只重渲一个镜头
- 整条片子由一份配置决定

指标：命中率 90%，加速 23 倍
"""

BUILD_PY = '''"""编程式编排示例：片段复用 + 批量要点 + 自定义参数。

    python build.py
"""
import os
import sys

# 引擎路径：先在本文件附近找（工程包可整体搬走），再退回 init 时记录的路径
_ENGINE_AT_INIT = "{engine_root}"
try:
    import code2video  # noqa: F401  （已 pip 安装时直接可用）
except ImportError:
    cands = []
    p = os.path.abspath(os.path.dirname(__file__))
    for _ in range(4):
        cands.append(p)
        p = os.path.dirname(p)
    cands += [os.environ.get("CODE2VIDEO_HOME", ""), _ENGINE_AT_INIT]
    for c in cands:
        if c and os.path.isfile(os.path.join(c, "code2video", "__init__.py")):
            sys.path.insert(0, c)
            break
    else:
        raise SystemExit("找不到 code2video 引擎：把本工程放回引擎目录附近，"
                         "或设置环境变量 CODE2VIDEO_HOME 指向引擎工程根目录")

from code2video.orchestrate import Composition

# 可复用片段：任何视频都能 include
intro = (Composition()
         .title("片段复用", subtitle="同一段开头，多处使用", kicker="REUSABLE")
         .text("画面是时间的函数"))

video = (Composition("我的第一支编排视频", theme="midnight", bpm=104)
         .include(intro)
         .each(["要点一", "要点二", "要点三"],
               lambda p, i: ("text", {"caption": p, "headline": p,
                                      "duration": 2.8 + 0.2 * i}))
         .chart(labels=["改前", "改后"], values=[135, 6], caption="出片快了很多")
         .recap(points=["可复用", "可编排", "可验收"]))

if __name__ == "__main__":
    video.save("spec.json")
    video.render("output/my_video.mp4", cache_dir=".cache", report="report.json")
    print(video.verify("output/my_video.mp4", "report.json")["verdict"])
'''

PLUGIN_PY = '''"""自定义画面类型示例：注册后即可在 brief/spec/编排 API 里使用。"""
from code2video.plugins import scene
from code2video.renderer_compat import load_font, put


@scene("quote", description="大字引言")
def draw_quote(scene, local, sb):
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (sb.width, sb.height), sb.theme.bg)
    d = ImageDraw.Draw(img)
    text = scene.props.get("quote", "")
    font = load_font(int(sb.height * 0.07), mono=False)
    tw = d.textlength(text, font=font)
    put(d, ((sb.width - tw) / 2, sb.height * 0.42), text, font, sb.theme.fg)
    return img
'''

MANIFEST = {
    "defaults": {"theme": "midnight", "cache_dir": ".cache", "verify": True},
    "jobs": [
        {"brief": "brief.json", "out": "output/a.mp4"},
        {"brief": "需求.txt", "out": "output/b.mp4", "recipe": "tutorial"},
    ],
}


def init_project(path: str, *, recipe: str = "tutorial", force: bool = False) -> dict:
    """生成一套可直接改的需求驱动视频工程。"""
    root = os.path.abspath(path)
    if os.path.exists(root) and os.listdir(root) and not force:
        raise FileExistsError(f"目录非空: {root}（加 --force 覆盖）")
    os.makedirs(root, exist_ok=True)
    os.makedirs(os.path.join(root, "custom_scenes"), exist_ok=True)
    os.makedirs(os.path.join(root, "output"), exist_ok=True)
    engine_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    b = dict(SCAFFOLD_BRIEF, recipe=recipe)
    files = {
        "brief.json": json.dumps(b, ensure_ascii=False, indent=2),
        "需求.txt": NATURAL_BRIEF,
        "build.py": BUILD_PY.replace("{engine_root}", engine_root),
        "custom_scenes/example.py": PLUGIN_PY,
        "manifest.json": json.dumps(MANIFEST, ensure_ascii=False, indent=2),
        "README.md": _project_readme(recipe, engine_root),
    }
    for name, content in files.items():
        with open(os.path.join(root, name), "w", encoding="utf-8") as f:
            f.write(content if content.endswith("\n") else content + "\n")
    return {"path": root, "files": list(files), "recipe": recipe}


def _project_readme(recipe: str, engine_root: str = "") -> str:
    env = (f"\n## 运行环境\n\n引擎工程根目录：`{engine_root}`\n\n"
           "`build.py` 会自动在附近查找引擎，无需手工配置。命令行用法若不在引擎目录运行，\n"
           f"先设置：`export PYTHONPATH={engine_root}`（或 `export CODE2VIDEO_HOME={engine_root}`）。\n"
           if engine_root else "")
    return f"""# 视频编排项目

需求驱动的视频工程。当前配方：`{recipe}`。
{env}
## 三种自定义方式

1. **改需求**：编辑 `brief.json`（结构化）或 `需求.txt`（自然语言），然后
   `python -m code2video --brief brief.json --out output/a.mp4 --plugins custom_scenes`
2. **看分镜**：`python -m code2video --brief brief.json --plan` 先看编排说明；
   `--emit-plan plan.json` 则导出展开后的完整 spec（先审再渲，避免出片后才发现节奏不对）
3. **写程序**：改 `build.py`，用 `Composition` 做片段复用、批量要点、条件编排。

## 常用命令

```bash
python -m code2video --presets                 # 看有哪些配方
python -m code2video --brief 需求.txt --plan   # 看编排说明
python -m code2video --brief 需求.txt --out output/b.mp4 --report report.json
python -m code2video --verify output/b.mp4 --report report.json
python -m code2video --contact-sheet --out output/b.mp4 --report report.json
python -m code2video --selftest
python build.py                                # 编程式编排
python -m code2video --batch manifest.json      # 批量出片
python -m code2video --batch manifest.json --only-changed
```

`custom_scenes/` 里放自定义画面类型；`manifest.json` 里列多个需求即批量出片。
所有产物确定性可复现，`--cache-dir` 让改一处只重做一处。
"""


def plan_from_brief(path: str, *, out: str | None = None) -> tuple[dict, dict]:
    b = load_brief(path)
    spec, info = expand_brief(b)
    if out:
        os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
        with open(out, "w", encoding="utf-8") as f:
            json.dump(spec, f, ensure_ascii=False, indent=2)
    return spec, info


def run_batch(manifest_path: str, *, dry_run: bool = False,
              only_changed: bool = False) -> dict:
    """一条 manifest 批量展开需求、渲染并验收，返回汇总。

    only_changed=True 时按展开后 spec 的内容哈希跳过未变化的任务：
    需求、素材、配方、画幅任一改动都会让对应任务重新出片。
    """
    m = json.load(open(manifest_path, encoding="utf-8"))
    base = os.path.dirname(os.path.abspath(manifest_path))
    resolve = lambda p: p if os.path.isabs(p) else os.path.join(base, p)
    defaults = m.get("defaults", {})
    jobs = m.get("jobs", [])
    results = []
    if m.get("plugins"):
        from .plugins import install_into_drawers, load_plugins
        from .scenes import DRAWERS
        ps = m["plugins"] if isinstance(m["plugins"], list) else [m["plugins"]]
        load_plugins([resolve(p) for p in ps])
        install_into_drawers(DRAWERS)

    for i, job in enumerate(jobs):
        j = {**defaults, **job}
        name = j.get("name") or f"job_{i:02d}"
        try:
            if j.get("spec"):
                spec = validate_spec(json.load(open(resolve(j["spec"]), encoding="utf-8")))
                info = {"recipe": "spec", "scene_count": len(spec["scenes"])}
            else:
                b = load_brief(resolve(j["brief"])) if j.get("brief") else \
                    {k: v for k, v in defaults.items()
                     if k in ("title", "subtitle", "tone", "music", "points",
                              "duration", "recipe", "chart", "metrics", "flow",
                              "compare", "images", "scenes")}
                b.setdefault("_base_dir", base)  # brief 自带所在目录，优先用它解析相对素材
                for k, v in defaults.items():
                    if k in ("music", "tone", "fps", "width", "height",
                             "voice_f0", "voice_rate", "bpm"):
                        b.setdefault(k, v)
                    elif k == "theme" and "tone" not in b:
                        # 需求写了 tone 时由 tone 决定主题，默认 theme 不覆盖
                        b.setdefault(k, v)
                if j.get("recipe"):
                    b["recipe"] = j["recipe"]
                spec, info = expand_brief(b)
            draft = bool(j.get("draft")) or j.get("quality") == "draft"
            if draft:
                mt = spec["meta"]
                mt["width"] = max(320, int(mt["width"] * 0.6) // 2 * 2)
                mt["height"] = max(180, int(mt["height"] * 0.6) // 2 * 2)
            out = resolve(j.get("out") or f"output/{name}.mp4")
            duration = sum(s.get("frames", round(s.get("duration", 3) * spec["meta"]["fps"]))
                           for s in spec["scenes"]) / spec["meta"]["fps"]
            rec = {"name": name, "out": out, "recipe": info["recipe"],
                   "scenes": info["scene_count"], "duration_sec": round(duration, 2),
                   "status": "planned"}
            # 出片前门禁：把预检/自动修复/音轨体检串进批量流水线。
            # 默认全关，不改变既有 manifest 行为；开启后按最终 spec 重建分镜，
            # 保证快照、增量哈希、Remotion 导出都用修复后的同一份输入。
            pf_mode = j.get("preflight")
            do_autofix = bool(j.get("autofix"))
            doctor = j.get("voice_doctor")
            if pf_mode or do_autofix or doctor:
                from .preflight import preflight
                from .voice import VoiceConfig as _VC
                pc = _VC(backend=spec["meta"].get("voice_backend", "auto"))
                p = preflight(spec, probe_cfg=pc)
                rec["preflight"] = {"verdict": p["verdict"],
                                   "passed": p["passed"], "total": p["total"],
                                   "predicted_verify_failures":
                                       p["predicted_verify_failures"]}
                if do_autofix and p["verdict"] == "FAIL":
                    from .autofix import autofix
                    fx = autofix(spec, probe_cfg=pc)
                    spec = fx["spec"]
                    rec["autofix"] = {"changes": len(fx["changes"]),
                                      "before": fx["before"]["verdict"],
                                      "after": fx["after"]["verdict"],
                                      "resolved": fx["resolved"],
                                      "skipped": len(fx["skipped"])}
                    p = preflight(spec, probe_cfg=pc)
                    rec["preflight"]["after_fix"] = p["verdict"]
                if doctor:
                    from .voice_plan import doctor_track
                    d = doctor_track(resolve(doctor), spec)
                    rec["voice_doctor"] = {"verdict": d["verdict"],
                                           "passed": d["passed"],
                                           "total": d["total"]}
                    if d["verdict"] != "PASS":
                        rec["status"] = "doctor_failed"
                        results.append(rec); continue
                if pf_mode in ("strict", True) and p["verdict"] == "FAIL":
                    rec["status"] = "preflight_failed"
                    rec["preflight"]["fixes"] = p["fixes"]
                    results.append(rec); continue
            rdir = resolve(j.get("remotion")) if j.get("remotion") else None
            sb = build_storyboard(spec, get_theme(spec["meta"]["theme"]))
            blob = json.dumps(spec, ensure_ascii=False, sort_keys=True, default=str)
            digest = hashlib.md5(blob.encode()).hexdigest()
            stamp = os.path.splitext(out)[0] + ".spec.md5"
            rec["spec_md5"] = digest[:10]
            verify_on = j.get("verify", True)
            verify_json = os.path.splitext(out)[0] + "_verify.json"

            def _export_remotion():
                from .remotion_export import export_remotion, validate_project
                audio = os.path.splitext(out)[0] + ".wav"
                e = export_remotion(sb, rdir,
                                    audio_path=audio if os.path.isfile(audio) else None,
                                    force=True)
                v = validate_project(rdir)
                rec["remotion"] = {"path": rdir, "ok": v["ok"],
                                   "scenes": e["scenes"], "files": e["files"]}
                if not v["ok"]:
                    rec["status"] = "remotion_failed"

            if rdir:
                _export_remotion()
            if dry_run:
                results.append(rec); continue
            if only_changed and os.path.isfile(out) and os.path.isfile(stamp) \
                    and open(stamp, encoding="utf-8").read().strip() == digest:
                ok_verify = True
                if verify_on:
                    try:
                        ok_verify = json.load(open(verify_json, encoding="utf-8"))["verdict"] == "PASS"
                    except Exception:  # noqa: BLE001
                        ok_verify = False
                if ok_verify:
                    rec.update(status="skipped", render_sec=0.0,
                               deterministic=True, audio_deterministic=True)
                    if verify_on:
                        rec["verify"] = "PASS (cached)"
                    results.append(rec); continue

            cfg = VoiceConfig(
                backend=spec["meta"].get("voice_backend", "auto"),
                voice=spec["meta"].get("voice_id", "zh-CN-YunxiNeural"),
                f0=float(spec["meta"].get("voice_f0", 132.0)),
                rate=float(spec["meta"].get("voice_rate", 1.0)),
                style=spec["meta"].get("voice_style", "narration"),
            )
            rep = render_video(sb, out, workers=int(j.get("workers", 4)),
                               cache_dir=resolve(j["cache_dir"]) if j.get("cache_dir") else None,
                               voice_cfg=cfg, crf=26 if draft else 20,
                               preset="ultrafast" if draft else "veryfast",
                               karaoke=bool(j.get("karaoke")) or None)
            rep_path = os.path.splitext(out)[0] + "_report.json"
            from .encoder import save_report
            save_report(rep, rep_path)
            rec.update(status="rendered", render_sec=rep["render_sec"],
                       deterministic=rep["deterministic"],
                       audio_deterministic=rep.get("audio_deterministic"))
            if verify_on:
                v = verify(out, rep_path)
                with open(verify_json, "w", encoding="utf-8") as f:
                    json.dump(v, f, ensure_ascii=False, indent=2)
                rec["verify"] = v["verdict"]
                rec["checks"] = f"{v['passed']}/{v['total']}"
                if v["verdict"] != "PASS":
                    rec["status"] = "verify_failed"
            if rec["status"] != "verify_failed":
                os.makedirs(os.path.dirname(os.path.abspath(stamp)) or ".", exist_ok=True)
                with open(stamp, "w", encoding="utf-8") as f:
                    f.write(digest)
            results.append(rec)
        except Exception as exc:  # noqa: BLE001
            results.append({"name": name, "status": "error",
                            "error": f"{type(exc).__name__}: {exc}"})
    passed = sum(1 for r in results if r["status"] in ("rendered", "planned", "skipped"))
    return {"manifest": manifest_path, "total": len(jobs), "ok": passed,
            "results": results, "recipes": list_recipes()}
