"""把 code2video 的分镜导出成可编辑的 Remotion 工程。

本地引擎负责「确定性出片」，Remotion 负责「在 React 生态里继续改」。
两者共享同一份时间线数据：镜头起止、props、字幕、旁白、词级时间码、
主题色全部序列化成 JSON，TSX 组件只负责把数据画成 React 元素。

生成物不依赖网络、不依赖 npm install，可直接 `npm i && npx remotion studio`。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil

FORMAT = "code2video.timeline/1"


def _hex(c) -> str:
    return "#%02x%02x%02x" % tuple(int(x) for x in c[:3])


def _theme(t) -> dict:
    return {k: _hex(getattr(t, k)) for k in
            ("bg", "panel", "panel2", "fg", "dim", "accent", "accent2",
             "keyword", "string", "number", "comment", "func", "builtin",
             "operator", "border", "good")}


def _camel(name: str) -> str:
    return "".join(p.capitalize() for p in name.replace("-", "_").split("_"))


def timeline_data(sb, *, audio_file: str | None = None,
                  word_timings: list | None = None) -> dict:
    """Storyboard -> 通用时间线（Remotion 与别的工具链都能读）。"""
    m = sb.meta
    return {
        "format": FORMAT,
        "engine_version": m.get("engine_version", ""),
        "meta": {"title": m.get("title", ""), "subtitle": m.get("subtitle", ""),
                 "theme": sb.theme.name, "bpm": sb.bpm,
                 "aspect_label": m.get("aspect_label", "")},
        "theme": _theme(sb.theme),
        "fps": sb.fps, "width": sb.width, "height": sb.height,
        "durationInFrames": sb.total_frames,
        "audio": audio_file,
        "scenes": [{
            "id": s.id, "type": s.type,
            "from": s.start, "durationInFrames": s.frames,
            "transitionIn": s.transition_in,
            "transitionFrames": s.transition_frames,
            "caption": s.caption, "narration": s.narration,
            "speaker": s.speaker,
            "props": json.loads(json.dumps(s.props, ensure_ascii=False, default=str)),
        } for s in sb.scenes],
        "captions": [{"from": s.start, "durationInFrames": s.frames,
                      "text": s.caption} for s in sb.scenes if s.caption],
        "wordTimings": word_timings or [],
    }


# ---------------------------------------------------------------- 模板

PKG = {
    "name": "code2video-remotion",
    "version": "1.0.0",
    "private": True,
    "scripts": {
        "studio": "remotion studio src/index.ts",
        "build": "remotion render src/index.ts Main out/video.mp4",
        "upgrade": "remotion versions upgrade",
    },
    "dependencies": {
        "remotion": "4.0.290",
        "@remotion/cli": "4.0.290",
        "react": "18.3.1",
        "react-dom": "18.3.1",
    },
    "devDependencies": {"@types/react": "18.3.12", "typescript": "5.6.3"},
}

TSCONFIG = {
    "compilerOptions": {
        "target": "ES2020", "module": "ESNext",
        "moduleResolution": "Bundler", "jsx": "react-jsx",
        "strict": True, "esModuleInterop": True, "skipLibCheck": True,
        "noEmit": True, "lib": ["ES2020", "DOM"],
    },
    "include": ["src"],
}

INDEX_TS = '''import {registerRoot} from "remotion";
import {RemotionRoot} from "./Root";

registerRoot(RemotionRoot);
'''

ROOT_TSX = '''import React from "react";
import {Composition} from "remotion";
import timeline from "./data/timeline.json";
import {MainVideo} from "./Video";

export const RemotionRoot: React.FC = () => (
  <Composition
    id="Main"
    component={MainVideo}
    durationInFrames={timeline.durationInFrames}
    fps={timeline.fps}
    width={timeline.width}
    height={timeline.height}
  />
);
'''

STYLES_TS = '''import timeline from "./data/timeline.json";

export const C = timeline.theme as Record<string, string>;
export const FPS = timeline.fps;
export const W = timeline.width;
export const H = timeline.height;

export const f = (ratio: number) => Math.max(8, Math.round(Math.min(W, H) * ratio));
export const font: React.CSSProperties = {
  fontFamily: '"WenQuanYi Micro Hei", "PingFang SC", "Microsoft YaHei", sans-serif',
};
export const mono: React.CSSProperties = {
  fontFamily: '"DejaVu Sans Mono", Menlo, Consolas, monospace',
};
'''


def _video_tsx(types: list[str], has_audio: bool) -> str:
    imports = "\n".join(
        f'import {{{_camel(t)}Scene}} from "./scenes/{_camel(t)}Scene";'
        for t in types)
    cases = "\n".join(f'      case "{t}": return <{_camel(t)}Scene p={{p}} />;'
                      for t in types)
    audio_import = 'import {Audio} from "remotion";\n' if has_audio else ""
    audio_el = ('      {timeline.audio ? <Audio src={staticFile(timeline.audio)} /> : null}\n'
                if has_audio else "")
    static_import = 'import {Audio, staticFile} from "remotion";\n' if has_audio else ""
    return f'''import React from "react";
import {{AbsoluteFill, Sequence, useCurrentFrame, interpolate}} from "remotion";
{static_import or audio_import}import timeline from "./data/timeline.json";
import {{C, font, H, f}} from "./styles";
import {{GenericScene}} from "./scenes/GenericScene";
{imports}

const SceneBody: React.FC<{{type: string; p: Record<string, any>}}> = ({{type, p}}) => {{
  switch (type) {{
{cases}
      default: return <GenericScene p={{p}} />;
  }}
}};

const FadeIn: React.FC<{{frames: number; children: React.ReactNode}}> =
  ({{frames, children}}) => {{
    const frame = useCurrentFrame();
    const opacity = frames > 0
      ? interpolate(frame, [0, frames], [0, 1], {{extrapolateRight: "clamp"}})
      : 1;
    return <AbsoluteFill style={{{{opacity}}}}>{{children}}</AbsoluteFill>;
  }};

export const MainVideo: React.FC = () => (
    <AbsoluteFill style={{{{backgroundColor: C.bg, ...font, color: C.fg}}}}>
{audio_el}      {{timeline.scenes.map((s) => (
        <Sequence key={{s.id}} from={{s.from}} durationInFrames={{s.durationInFrames}}>
          <FadeIn frames={{s.transitionFrames}}>
            <SceneBody type={{s.type}} p={{s.props}} />
          </FadeIn>
          <Caption text={{s.caption}} />
        </Sequence>
      ))}}
    </AbsoluteFill>
  );

const Caption: React.FC<{{text: string}}> = ({{text}}) => {{
  if (!text) return null;
  return (
    <AbsoluteFill style={{{{
      justifyContent: "flex-end", alignItems: "center",
      paddingBottom: Math.round(H * 0.06), pointerEvents: "none",
    }}}}>
      <div style={{{{
        background: C.bg + "d8", color: C.fg, borderRadius: 8,
        padding: "6px 18px", fontSize: f(0.033), maxWidth: "86%",
        textAlign: "center",
      }}}}>{{text}}</div>
    </AbsoluteFill>
  );
}};
'''


def _scene_tsx(name: str) -> str:
    """每种场景一个可直接编辑的组件；共用 useCurrentFrame 做入场动画。"""
    body = {
        "title": '''  return <AbsoluteFill style={{backgroundColor: C.bg, padding: W * 0.08,
    justifyContent: "center"}}>
    <div style={{color: C.accent, fontSize: f(0.026), letterSpacing: 2}}>
      {p.kicker ?? "VIDEO AS CODE"}</div>
    <div style={{color: C.fg, fontSize: f(0.095), marginTop: H * 0.05,
      opacity}}>{p.title ?? timeline.meta.title}</div>
    <div style={{color: C.dim, fontSize: f(0.036), marginTop: H * 0.04}}>
      {p.subtitle ?? timeline.meta.subtitle}</div>
  </AbsoluteFill>;''',
        "text": '''  return <AbsoluteFill style={{backgroundColor: C.bg, padding: W * 0.09,
    justifyContent: "center", opacity}}>
    <div style={{color: C.fg, fontSize: f(0.085), lineHeight: 1.35}}>
      {p.headline ?? p.caption ?? ""}</div>
    {p.sub ? <div style={{color: C.dim, fontSize: f(0.034), marginTop: H * 0.06}}>
      {p.sub}</div> : null}
  </AbsoluteFill>;''',
        "code": '''  return <AbsoluteFill style={{backgroundColor: C.bg, padding: W * 0.08,
    justifyContent: "center", opacity}}>
    <div style={{backgroundColor: C.panel, border: "1px solid " + C.border,
      borderRadius: 14, padding: 24, ...mono, fontSize: f(0.03), color: C.fg}}>
      {(p.lines ?? []).map((ln: string, i: number) =>
        <div key={i} style={{color: i % 4 === 0 ? C.accent : C.fg}}>{ln}</div>)}
    </div>
  </AbsoluteFill>;''',
        "terminal": '''  return <AbsoluteFill style={{backgroundColor: C.bg, padding: W * 0.12,
    justifyContent: "center", opacity}}>
    <div style={{backgroundColor: C.panel, borderRadius: 14, padding: 24,
      ...mono, fontSize: f(0.028), color: C.good}}>
      {(p.lines ?? []).map((ln: string, i: number) => <div key={i}>{ln}</div>)}
    </div>
  </AbsoluteFill>;''',
        "chart": '''  const values: number[] = p.values ?? [];
  const mx = Math.max(1, ...values);
  return <AbsoluteFill style={{backgroundColor: C.bg, padding: W * 0.1,
    justifyContent: "center", opacity}}>
    <div style={{display: "flex", alignItems: "flex-end", gap: 32, height: H * 0.45}}>
      {values.map((v, i) => <div key={i} style={{flex: 1, textAlign: "center"}}>
        <div style={{backgroundColor: C.accent, height: Math.round(H * 0.4 * v / mx),
          borderRadius: "6px 6px 0 0"}} />
        <div style={{color: C.dim, fontSize: f(0.024), marginTop: 8}}>
          {(p.labels ?? [])[i]}</div>
      </div>)}
    </div>
  </AbsoluteFill>;''',
        "metric": '''  const items: any[] = p.metrics ?? [];
  return <AbsoluteFill style={{backgroundColor: C.bg, padding: W * 0.08,
    justifyContent: "center", opacity}}>
    <div style={{color: C.dim, fontSize: f(0.026)}}>{p.heading ?? "METRICS"}</div>
    <div style={{display: "flex", gap: 28, marginTop: H * 0.08}}>
      {items.map((m, i) => <div key={i} style={{backgroundColor: C.panel,
        borderRadius: 14, padding: 28, flex: 1}}>
        <div style={{color: C.accent, fontSize: f(0.11)}}>
          {m.value}{m.suffix ?? ""}</div>
        <div style={{color: C.dim, fontSize: f(0.028), marginTop: 12}}>{m.label}</div>
      </div>)}
    </div>
  </AbsoluteFill>;''',
        "recap": '''  return <AbsoluteFill style={{backgroundColor: C.bg, padding: W * 0.09,
    justifyContent: "center", opacity}}>
    <div style={{color: C.fg, fontSize: f(0.068)}}>{p.heading ?? "要点回顾"}</div>
    {(p.points ?? []).map((x: string, i: number) =>
      <div key={i} style={{color: C.fg, fontSize: f(0.034), marginTop: H * 0.04}}>
        <span style={{color: C.accent}}>{String(i + 1).padStart(2, "0")}  </span>{x}</div>)}
  </AbsoluteFill>;''',
        "flow": '''  const nodes: any[] = p.nodes ?? [];
  return <AbsoluteFill style={{backgroundColor: C.bg, padding: W * 0.08,
    justifyContent: "center", opacity}}>
    <div style={{display: "flex", flexWrap: "wrap", gap: 20}}>
      {nodes.map((n, i) => <div key={i} style={{backgroundColor: C.panel,
        border: "1px solid " + C.border, borderRadius: 12, padding: 20,
        fontSize: f(0.028), color: C.fg}}>{n.label ?? n.text ?? ""}</div>)}
    </div>
  </AbsoluteFill>;''',
        "compare": '''  return <AbsoluteFill style={{backgroundColor: C.bg, padding: W * 0.08,
    justifyContent: "center", display: "flex", gap: 28, opacity}}>
    {[p.before, p.after].map((x, i) => <div key={i} style={{flex: 1,
      backgroundColor: C.panel, borderRadius: 14, padding: 24, fontSize: f(0.03)}}>
      <div style={{color: i === 0 ? C.dim : C.accent}}>{i === 0 ? "BEFORE" : "AFTER"}</div>
      <div style={{marginTop: 16}}>{x ?? ""}</div></div>)}
  </AbsoluteFill>;''',
        "image": '''  return <AbsoluteFill style={{backgroundColor: C.bg, alignItems: "center",
    justifyContent: "center", opacity}}>
    {p.path ? <img src={p.path} style={{maxWidth: "84%", maxHeight: "72%",
      objectFit: "contain"}} /> : null}
  </AbsoluteFill>;''',
    }.get(name, '''  return <AbsoluteFill style={{backgroundColor: C.bg, padding: W * 0.09,
    justifyContent: "center", opacity}}>
    <div style={{color: C.fg, fontSize: f(0.06)}}>{p.caption ?? p.headline ?? p.text ?? ""}</div>
  </AbsoluteFill>;''')
    return f'''import React from "react";
import {{AbsoluteFill, useCurrentFrame, interpolate}} from "remotion";
import timeline from "../data/timeline.json";
import {{C, W, H, f, font, mono}} from "../styles";

export const {_camel(name)}Scene: React.FC<{{p: Record<string, any>}}> = ({{p}}) => {{
  const frame = useCurrentFrame();
  const opacity = interpolate(frame, [0, 18], [0, 1], {{extrapolateRight: "clamp"}});
{body}
}};
'''


PROJECT_README = '''# 由 code2video 导出的 Remotion 工程

`src/data/timeline.json` 是唯一数据源：镜头起止、props、字幕、旁白、
词级时间码、主题色全部来自本地编排引擎，改它就能改片子。
`src/scenes/*.tsx` 是每种镜头的 React 实现，可自由替换成你自己的组件。

```bash
npm install
npm run studio             # 打开 Remotion Studio 实时预览
npm run build               # 渲染 out/video.mp4
```

- `durationInFrames` / `fps` / `width` / `height` 与本地引擎完全一致
- `transitionFrames` 用 opacity 淡入近似（本地引擎有 7 种转场）
- `public/audio.wav` 为本地引擎生成的母带（若导出时存在）
- `public/words.json` 为词级时间码，可用于逐词高亮组件

这是**可编辑的前端工程**，不是本地渲染器的逐帧复刻；
要逐像素确定性的成片仍用 `python -m code2video`。
'''


def export_remotion(sb, out_dir: str, *, audio_path: str | None = None,
                    word_timings: list | None = None,
                    force: bool = False) -> dict:
    """导出一整套 Remotion 工程；返回结构摘要（可直接写进报告）。"""
    root = os.path.abspath(out_dir)
    if os.path.exists(root) and os.listdir(root) and not force:
        raise FileExistsError(f"目录非空: {root}（--force 覆盖）")
    os.makedirs(os.path.join(root, "src", "scenes"), exist_ok=True)
    os.makedirs(os.path.join(root, "src", "data"), exist_ok=True)
    os.makedirs(os.path.join(root, "public"), exist_ok=True)

    audio_file = None
    if audio_path and os.path.isfile(audio_path):
        audio_file = "audio.wav"
        shutil.copyfile(audio_path, os.path.join(root, "public", audio_file))

    timings = word_timings or []
    data = timeline_data(sb, audio_file=audio_file, word_timings=timings)
    types = sorted({s["type"] for s in data["scenes"]})

    files: dict[str, str] = {
        "package.json": json.dumps(PKG, ensure_ascii=False, indent=2) + "\n",
        "tsconfig.json": json.dumps(TSCONFIG, ensure_ascii=False, indent=2) + "\n",
        "remotion.config.ts": ('import {Config} from "@remotion/cli/config";\n'
                               'Config.setVideoImageFormat("jpeg");\n'
                               'Config.setOverwriteOutput(true);\n'),
        "README.md": PROJECT_README,
        "src/index.ts": INDEX_TS,
        "src/Root.tsx": ROOT_TSX,
        "src/styles.ts": STYLES_TS,
        "src/Video.tsx": _video_tsx(types, audio_file is not None),
        "src/data/timeline.json": json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        "public/words.json": json.dumps({"format": "code2video.word-timings/1",
                                         "segments": timings},
                                        ensure_ascii=False, indent=2) + "\n",
    }
    for t in types + ["Generic"]:
        files[f"src/scenes/{_camel(t)}Scene.tsx"] = _scene_tsx(
            "generic" if t == "Generic" else t)
    # GenericScene 组件名要固定
    files["src/scenes/GenericScene.tsx"] = files["src/scenes/GenericScene.tsx"].replace(
        "GenericSceneScene", "GenericScene")

    for name, content in files.items():
        p = os.path.join(root, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(content)

    digest = hashlib.md5(
        "".join(f"{k}:{hashlib.md5(v.encode()).hexdigest()};"
                for k, v in sorted(files.items())).encode()).hexdigest()
    return {"path": root, "format": FORMAT,
            "scenes": len(data["scenes"]), "scene_types": types,
            "duration_in_frames": data["durationInFrames"],
            "fps": data["fps"], "resolution": f"{sb.width}x{sb.height}",
            "audio": audio_file, "words": sum(len(t.get("words", [])) for t in timings),
            "files": len(files), "md5": digest}


def validate_project(path: str) -> dict:
    """不装 npm 也能检查导出工程的结构完整性。"""
    issues: list[str] = []
    def need(p: str):
        if not os.path.isfile(os.path.join(path, p)):
            issues.append(f"缺少 {p}")
    for p in ("package.json", "tsconfig.json", "remotion.config.ts", "README.md",
              "src/index.ts", "src/Root.tsx", "src/Video.tsx", "src/styles.ts",
              "src/data/timeline.json", "public/words.json",
              "src/scenes/GenericScene.tsx"):
        need(p)
    try:
        d = json.load(open(os.path.join(path, "src", "data", "timeline.json"),
                           encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "issues": issues + [f"timeline.json 不可读: {e}"]}
    if d.get("format") != FORMAT:
        issues.append("timeline 格式不匹配")
    types = sorted({s["type"] for s in d.get("scenes", [])})
    for t in types:
        need(f"src/scenes/{_camel(t)}Scene.tsx")
    video = open(os.path.join(path, "src", "Video.tsx"), encoding="utf-8").read() \
        if os.path.isfile(os.path.join(path, "src", "Video.tsx")) else ""
    for t in types:
        if f'case "{t}"' not in video:
            issues.append(f"Video.tsx 未注册 {t}")
    if "registerRoot" not in open(os.path.join(path, "src", "index.ts"),
                                  encoding="utf-8").read():
        issues.append("index.ts 未 registerRoot")
    total = sum(s["durationInFrames"] for s in d["scenes"])
    if total != d["durationInFrames"]:
        issues.append(f"镜头总帧数 {total} != {d['durationInFrames']}")
    if d.get("audio"):
        need("public/" + d["audio"])
    try:
        pkg = json.load(open(os.path.join(path, "package.json"), encoding="utf-8"))
        if pkg.get("dependencies", {}).get("remotion") != \
           pkg.get("dependencies", {}).get("@remotion/cli"):
            issues.append("remotion 与 @remotion/cli 版本不一致")
    except Exception as e:  # noqa: BLE001
        issues.append(f"package.json 不可读: {e}")

    # 静态检查所有 TS/TSX：相对 import 必须能解析、括号必须平衡、组件名与文件名一致
    for base, _, names in os.walk(os.path.join(path, "src")):
        for fn in names:
            if not fn.endswith((".ts", ".tsx")):
                continue
            fp = os.path.join(base, fn)
            src = open(fp, encoding="utf-8").read()
            rel = os.path.relpath(fp, path).replace(os.sep, "/")
            import re
            for target in re.findall(r'from\s+"(\.[^"]+)"', src):
                cand = os.path.normpath(os.path.join(base, target))
                if not any(os.path.isfile(cand + ext)
                           for ext in ("", ".ts", ".tsx", ".json")):
                    issues.append(f"{rel} 引用不存在: {target}")
            if _unbalanced(src):
                issues.append(f"{rel} 括号不平衡")
            leaks = _template_leaks(src)
            if leaks:
                issues.append(f"{rel} 疑似模板残留/未定义标识符: {','.join(leaks[:5])}")
            if fn.endswith("Scene.tsx"):
                want = fn[:-4]  # 去掉 .tsx
                if f"export const {want}" not in src:
                    issues.append(f"{rel} 未导出 {want}")
    return {"ok": not issues, "issues": issues,
            "scenes": len(d["scenes"]), "types": types,
            "duration_in_frames": d["durationInFrames"], "fps": d["fps"]}


def _template_leaks(src: str) -> list[str]:
    """抓出 `{name}` 形式但从未声明/导入的标识符。

    真实踩过的坑：f-string 里把 `{audio_el}` 误写成 `{{audio_el}}`，
    生成的 TSX 出现了一个叫 audio_el 的未定义变量。`tsc --noEmit` 能抓到，
    但用户不会在每台机器上装 npm；这条轻量检查让纯 Python 侧也能抓到同类问题。
    """
    import re
    clean = re.sub(r'//[^\n]*', '', src)
    clean = re.sub(r'"(?:[^"\\]|\\.)*"', '""', clean)
    clean = re.sub(r"'(?:[^'\\]|\\.)*'", "''", clean)
    # 声明 / 导入 / 参数里出现的名字都算已定义
    declared = set()
    for pat in (r'(?:const|let|var|function|class|interface|type|enum)\s+([A-Za-z_$][\w$]*)',
                r'import\s+(?:\{([^}]*)\}|([A-Za-z_$][\w$]*))',
                r'\b([A-Za-z_$][\w$]*)\s*[=:]\s*\([^)]*\)\s*=>',
                r'\(\s*\{?([A-Za-z_$][\w$]*)\}?\s*(?:,|\))',
                r',\s*([A-Za-z_$][\w$]*)\s*(?:\)|=>|,)',
                r'\(\s*([A-Za-z_$][\w$]*)\s*:\s*[^,)]*[,)]',
                r',\s*([A-Za-z_$][\w$]*)\s*:\s*[^,)]*[,)]',
                r':\s*Record<[^>]*>\s*\}\s*=\s*\(\{\s*([A-Za-z_$][\w$]*)'):
        for m in re.finditer(pat, clean):
            for g in m.groups():
                if g:
                    declared.update(re.findall(r'[A-Za-z_$][\w$]*', g))
    builtins = {"React", "true", "false", "null", "undefined", "s", "p", "i",
                "x", "n", "m", "v", "frame", "opacity", "children", "type"}
    out = []
    for name in re.findall(r'(?<![\{\w$])\{([A-Za-z_$][\w$]*)\}(?![\}])', clean):
        if name not in declared and name not in builtins:
            out.append(name)
    return out


def _unbalanced(src: str) -> bool:
    """粗略括号平衡检查（跳过字符串与注释文本），足以抓模板拼接错误。"""
    import re
    clean = re.sub(r'//[^\n]*', '', src)
    clean = re.sub(r'"(?:[^"\\]|\\.)*"', '""', clean)
    clean = re.sub(r"'(?:[^'\\]|\\.)*'", "''", clean)
    clean = re.sub(r'`(?:[^`\\]|\\.)*`', '``', clean)
    stack, pairs = [], {"}": "{", ")": "(", "]": "["}
    for c in clean:
        if c in "({[":
            stack.append(c)
        elif c in ")}]" and (not stack or stack.pop() != pairs[c]):
            return True
    return bool(stack)
