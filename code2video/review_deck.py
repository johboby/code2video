"""离线审片台：把一堆交付文件变成一个人打开就能用的成品界面。

设计约束（延续产品化原则）：
- **自包含**：CSS/JS 全内联，无 CDN、无外部字体、无网络请求；
- **确定性**：不含时间戳、绝对路径、随机 id，同一交付目录重复生成逐字节一致；
- **相对引用**：只用同目录文件名，整个成品包拷到任何地方都能打开；
- **可交互**：点击镜头/词跳转播放器，词级高亮随播放推进；
- **容错**：任一报告缺失时结构不塌，缺数据区显示「未提供」，不抛异常。

输入：交付目录中的 report.json / gate.json / verify.json / build_manifest.json /
paradigms.json / ir.json / video_words.json / video.srt / contact.png / audio.png。
输出：`index.html` 与 `video.vtt`（浏览器原生字幕轨）。
"""

from __future__ import annotations

import html
import json
import os
import re

FORMAT = "code2video.review-deck/1"


def _load(d: str, name: str) -> dict | list | None:
    p = os.path.join(d, name)
    if not os.path.isfile(p):
        return None
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def srt_to_vtt(d: str, srt_name: str = "video.srt",
               vtt_name: str = "video.vtt") -> dict:
    """SRT → WebVTT，供浏览器 <track> 原生加载；返回 cue 数与路径。"""
    src, out = os.path.join(d, srt_name), os.path.join(d, vtt_name)
    if not os.path.isfile(src):
        # 已有 WebVTT（如工程内交付样例不带 SRT）时复用，别把 cue 数谎报成 0
        if os.path.isfile(out):
            cues = len(re.findall(r"-->", open(out, encoding="utf-8").read()))
            return {"ok": True, "cues": cues, "path": out,
                    "reason": "复用已有 VTT"}
        return {"ok": False, "cues": 0, "path": out, "reason": "缺 SRT"}
    txt = open(src, encoding="utf-8").read().replace("\r\n", "\n")
    # 时间码逗号 → 点；保留 cue 序号与文本
    body = re.sub(r"(\d{2}:\d{2}:\d{2}),(\d{3})", r"\1.\2", txt)
    with open(out, "w", encoding="utf-8") as f:
        f.write("WEBVTT\n\n" + body.strip() + "\n")
    cues = len(re.findall(r"-->", body))
    return {"ok": True, "cues": cues, "path": out}


def _esc(x) -> str:
    return html.escape(str(x), quote=True)


def _json_inline(obj) -> str:
    """安全内联 JSON：防止 </script> 提前闭合。"""
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).replace(
        "</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


CSS = """
:root{--bg:#0b1018;--panel:#131b28;--line:#26344c;--fg:#e7eefb;--mut:#8ea0bf;
--ok:#38d39f;--bad:#ff6b7a;--warn:#ffc857;--acc:#63a8ff}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);
font:14px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif}
a{color:var(--acc)}.wrap{max-width:1240px;margin:auto;padding:28px 22px 60px}
header{display:flex;flex-wrap:wrap;align-items:center;gap:14px;border-bottom:1px solid var(--line);padding-bottom:18px}
h1{font-size:21px;margin:0;letter-spacing:.3px}h2{font-size:16px;margin:0 0 12px}
.badge{padding:5px 13px;border-radius:20px;font-weight:700;font-size:12px}
.badge.ok{background:rgba(56,211,159,.14);color:var(--ok);border:1px solid rgba(56,211,159,.4)}
.badge.bad{background:rgba(255,107,122,.14);color:var(--bad);border:1px solid rgba(255,107,122,.4)}
.sub{color:var(--mut);font-size:12px;margin-left:auto}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin:20px 0}
.card{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:13px 15px}
.card .k{color:var(--mut);font-size:11px;letter-spacing:.5px}.card .v{font-size:19px;font-weight:700;margin-top:3px}
.grid{display:grid;grid-template-columns:minmax(0,1.45fr) minmax(0,1fr);gap:20px}
@media(max-width:900px){.grid{grid-template-columns:1fr}}
.panel{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:16px;margin-bottom:18px}
video{width:100%;border-radius:8px;background:#000;display:block}
img{width:100%;border-radius:8px;display:block;margin-bottom:14px;border:1px solid var(--line)}
.cap{color:var(--mut);font-size:11px;margin:6px 0 14px}
.tl{display:flex;gap:4px;height:34px;margin:12px 0 8px}
.seg{border-radius:5px;background:#22314c;border:1px solid var(--line);cursor:pointer;
min-width:6px;position:relative;transition:background .15s}
.seg:hover,.seg.on{background:var(--acc)}
.seg:hover:after{content:attr(data-tip);position:absolute;bottom:40px;left:0;background:#0b1018;
border:1px solid var(--line);padding:6px 9px;border-radius:6px;white-space:nowrap;z-index:5;font-size:11px}
.words{display:flex;flex-wrap:wrap;gap:5px;margin-top:10px;max-height:150px;overflow:auto}
.w{padding:3px 8px;border-radius:6px;background:#1b2740;border:1px solid transparent;
cursor:pointer;font-size:12px}.w:hover{border-color:var(--acc)}
.w.on{background:var(--acc);color:#06101f;font-weight:700}
table{width:100%;border-collapse:collapse;font-size:12px}
th,td{text-align:left;padding:7px 9px;border-bottom:1px solid rgba(38,52,76,.6);vertical-align:top}
th{color:var(--mut);font-weight:600}.p{color:var(--ok)}.f{color:var(--bad);font-weight:700}
details{border-top:1px solid var(--line);padding:12px 0}summary{cursor:pointer;font-weight:600}
.mut{color:var(--mut)}.mono{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:11px}
.pill{display:inline-block;padding:2px 8px;border-radius:10px;background:#1b2740;font-size:11px;margin:2px}
footer{color:var(--mut);font-size:11px;border-top:1px solid var(--line);padding-top:16px;margin-top:10px}
"""

JS = """
const V=document.querySelector('video');
document.addEventListener('click',e=>{const t=e.target.closest('[data-seek]');
 if(!t||!V)return;V.currentTime=parseFloat(t.dataset.seek);V.play().catch(()=>{});});
const W=DATA.words||[],SEG=DATA.scenes||[];
function hi(t){document.querySelectorAll('.w').forEach((n,i)=>{
 n.classList.toggle('on',W[i]&&t>=W[i].s&&t<W[i].e);});
 document.querySelectorAll('.seg').forEach((n,i)=>{
 n.classList.toggle('on',SEG[i]&&t>=SEG[i].s&&t<SEG[i].e);});
 const on=document.querySelector('.w.on');
 if(on&&on.offsetParent){} }
if(V)V.addEventListener('timeupdate',()=>hi(V.currentTime));
hi(0);
"""


def render_review(d: str) -> dict:
    """交付目录 → index.html + video.vtt；返回自洽摘要。"""
    d = os.path.abspath(d)
    os.makedirs(d, exist_ok=True)
    rep = _load(d, "report.json") or {}
    gate = _load(d, "gate.json") or {}
    ver = _load(d, "verify.json") or {}
    man = _load(d, "build_manifest.json") or {}
    para = _load(d, "paradigms.json") or {}
    ir = _load(d, "ir.json") or {}
    wt = _load(d, "video_words.json") or {}
    summary = _load(d, "delivery.json") or {}

    vtt = srt_to_vtt(d)
    prod = rep.get("product") or {}
    package = summary.get("package") or {}
    publishable = bool(summary.get("ok", prod.get("package_name")))

    scenes = []
    for sc in rep.get("scenes", []):
        scenes.append({"id": sc.get("id", ""), "type": sc.get("type", ""),
                       "s": float(sc.get("start_sec", 0)),
                       "e": float(sc.get("end_sec", 0)),
                       "cap": sc.get("caption", ""),
                       "speaker": sc.get("speaker", "")})
    words = []
    for seg in wt.get("segments", []):
        for w in seg.get("words", []):
            words.append({"s": float(w.get("start_sec", 0)),
                          "e": float(w.get("end_sec", 0)),
                          "t": w.get("text", ""),
                          "scene": seg.get("scene_id", "")})

    data = {"scenes": scenes, "words": words}
    dur = float(rep.get("duration_sec", 0) or 0)
    tl_html = "".join(
        f'<div class="seg" data-seek="{s["s"]:.3f}" '
        f'data-tip="{_esc(s["id"])} · {s["type"]} · {s["s"]:.1f}-{s["e"]:.1f}s" '
        f'style="flex:{max(0.02,s["e"]-s["s"]):.3f}"></div>' for s in scenes)
    words_html = "".join(
        f'<span class="w" data-seek="{w["s"]:.3f}" title="{_esc(w["scene"])}">'
        f'{_esc(w["t"])}</span>' for w in words)

    l0 = (gate.get("L0") or {}).get("checks") or []
    gate_rows = "".join(
        f'<tr><td>{_esc(c.get("name"))}</td>'
        f'<td class="{"p" if c.get("pass") else "f"}">'
        f'{"PASS" if c.get("pass") else "FAIL"}</td>'
        f'<td class="mut">{_esc(c.get("detail",""))}</td>'
        f'<td class="mut">{_esc(c.get("standard",""))}</td></tr>' for c in l0)
    vchecks = ver.get("checks") or []
    ver_rows = "".join(
        f'<tr><td>{_esc(c.get("check"))}</td>'
        f'<td class="{"p" if c.get("pass") else "f"}">'
        f'{"PASS" if c.get("pass") else "FAIL"}</td>'
        f'<td class="mut">{_esc(c.get("detail",""))}</td></tr>' for c in vchecks)
    prows = para.get("rows") or []
    para_rows = "".join(
        f'<tr><td>{_esc(r.get("id"))}</td><td>{_esc(r.get("name"))}</td>'
        f'<td class="mut">{_esc(r.get("representative"))}</td>'
        f'<td>{_esc(r.get("priority"))}</td>'
        f'<td class="{"p" if r.get("status")=="implemented" else "mut"}">'
        f'{_esc({"implemented":"完整","partial":"子集","missing":"未落地"}.get(r.get("status"),r.get("status","")))}'
        f'</td></tr>' for r in prows)
    arts = man.get("artifacts") or {}
    art_rows = "".join(
        f'<tr><td>{_esc(k)}</td><td class="mut">{_esc(v.get("path"))}</td>'
        f'<td class="mono">{_esc(str(v.get("sha256",""))[:24])}…</td>'
        f'<td class="mut">{v.get("size_bytes",0)} B</td></tr>'
        for k, v in arts.items())
    lineage = rep.get("provenance")
    lineage_html = ("<p class='mut'>非剪辑成片，无来源谱系。</p>" if not lineage else
                    f'<p><span class="pill">第 {_esc(lineage.get("generation",1))} 代</span>'
                    f'<span class="pill">{len(lineage.get("origins") or [])} 条来源</span>'
                    f'<span class="pill">{"无损" if lineage.get("lossless") else "有损"}</span></p>'
                    + "".join(f'<div class="mono mut">{_esc(o.get("scene_id"))} ← '
                              f'{_esc(o.get("video"))}:{_esc(o.get("origin_scene_id"))}</div>'
                              for o in (lineage.get("origins") or [])))

    badge = ("<span class='badge ok'>✅ 可发布</span>" if publishable
             else "<span class='badge ok'>已交付</span>")
    cards = [
        ("时长", f"{dur:.2f}s"), ("帧数", rep.get("total_frames", "—")),
        ("画幅", rep.get("resolution", "—")),
        ("成片验收", f"{ver.get('passed','?')}/{ver.get('total','?')}"),
        ("L0 门禁", (gate.get("L0") or {}).get("total") and
         f"{(gate.get('L0') or {}).get('passed')}/{(gate.get('L0') or {}).get('total')}" or "—"),
        ("构建键", str(man.get("build_key_short", "—"))),
    ]
    cards_html = "".join(f'<div class="card"><div class="k">{_esc(k)}</div>'
                         f'<div class="v">{_esc(v)}</div></div>' for k, v in cards)
    # 权威来源：report.product.package_name（渲染时就定下），
    # delivery.json 只是后写的镜像；两者取其一才能让任意生成顺序逐字节一致。
    pkg_name = (package.get("name") or prod.get("package_name") or "")
    pkg_rel = (package.get("relative")
               or ("../" + str(pkg_name) if pkg_name else ""))
    pkg_line = (f'<p>成品包：<code>{_esc(pkg_rel)}</code>'
                f'（解包即得到同一份交付物）</p>' if pkg_rel else "")

    doc = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>审片台 · {_esc(rep.get('output','').split('/')[-1] or '视频交付')}</title>
<style>{CSS}</style></head><body><div class="wrap">
<header><h1>审片台 · 确定性视频交付</h1>{badge}
<span class="sub">code2video {_esc(rep.get('engine_version') or '1.2.0')} · 口径 {_esc(gate.get('standard','streaming'))} · 离线自包含</span></header>
<div class="cards">{cards_html}</div>
<div class="grid"><div>
 <div class="panel"><h2>成片</h2>
  <video controls preload="metadata" poster="contact.png">
   <source src="video.mp4" type="video/mp4">
   <track kind="captions" src="video.vtt" srclang="zh" label="中文字幕" default>
  </video>
  <div class="cap">点击镜头条或下方任一词，可跳转到对应时间点；播放时词级高亮自动推进（{len(words)} 词 / {vtt['cues']} 条字幕）。</div>
  <div class="tl">{tl_html}</div>
  <div class="words">{words_html}</div>
 </div>
 <div class="panel"><h2>逐镜头画面墙</h2><img src="contact.png" alt="镜头墙">
  <div class="cap">每个镜头中点抽帧，带镜头标注。</div></div>
</div><div>
 <div class="panel"><h2>音频分析</h2><img src="audio.png" alt="音频分析">
  <div class="cap">波形、镜头边界、响度与语音覆盖；人声出现时配乐自动让位。</div></div>
 <div class="panel"><h2>镜头清单</h2><table>
  <tr><th>镜头</th><th>类型</th><th>时间</th><th>字幕</th></tr>
  {''.join(f'<tr><td class="mono">{_esc(s["id"])}</td><td>{_esc(s["type"])}</td>'
           f'<td class="mut">{s["s"]:.1f}–{s["e"]:.1f}s</td>'
           f'<td>{_esc(s["cap"])}</td></tr>' for s in scenes)}
 </table></div>
</div></div>
<div class="panel">
 <details open><summary>L0 标准化门禁（{len(l0)} 项，失败即阻断发布）</summary>
  <table><tr><th>检查</th><th>结论</th><th>明细</th><th>依据</th></tr>{gate_rows or '<tr><td colspan="4" class="mut">未提供</td></tr>'}</table>
  <p class="mut">L1 启发式评分 {_esc((gate.get('L1') or {}).get('total','—'))}；L2 语义评审需人工抽检，不自动判定。</p></details>
 <details><summary>成片验收（{len(vchecks)} 项）</summary>
  <table><tr><th>检查</th><th>结论</th><th>明细</th></tr>{ver_rows or '<tr><td colspan="3" class="mut">未提供</td></tr>'}</table></details>
 <details><summary>内容寻址构建清单</summary>
  <p class="mono">键 {_esc(man.get('build_key','')[:32])}… · 工具 {_esc(', '.join(f'{k}={v}' for k,v in (man.get('tools') or {}).items()))}</p>
  <table><tr><th>产物</th><th>文件</th><th>SHA256</th><th>大小</th></tr>{art_rows or '<tr><td colspan="4" class="mut">未提供</td></tr>'}</table>
  <p class="mut">可复现：{_esc((man.get('determinism') or {}).get('scope',''))}；{_esc((man.get('determinism') or {}).get('cross_version',''))}</p></details>
 <details><summary>学术范式落地对照（{len(prows)} 卡）</summary>
  <table><tr><th>ID</th><th>范式</th><th>代表工作</th><th>优先级</th><th>状态</th></tr>{para_rows or '<tr><td colspan="5" class="mut">未提供</td></tr>'}</table></details>
 <details><summary>来源谱系</summary>{lineage_html}</details>
 <details><summary>承诺与边界</summary><ul class="mut">
  <li>语音：未接入神经 TTS 服务时音轨为本地韵律合成，不等于真人录音；已留 Edge 类音色与词边界时间码接口。</li>
  <li>中文 CPS/行宽与 L1 软评分为自建校准/启发式；对外只承诺 L0 量化结果。</li>
  <li>IR 与 Remotion 导出为可编辑子集，不是渲染器的逐帧复刻。</li>
  <li>同版本同平台逐位一致；跨版本只承诺帧哈希一致。</li>
 </ul></details>
</div>
{pkg_line}
<footer>规范化 IR {_esc(str(ir.get('content_sha256',''))[:16])} · {FORMAT} · 本页 CSS/JS 全内联，无网络请求，可离线打开。</footer>
</div><script>const DATA={_json_inline(data)};{JS}</script></body></html>
"""
    out = os.path.join(d, "index.html")
    with open(out, "w", encoding="utf-8") as f:
        f.write(doc)
    return {"format": FORMAT, "path": out, "html_bytes": len(doc.encode()),
            "vtt": vtt, "scenes": len(scenes), "words": len(words),
            "gate_checks": len(l0), "verify_checks": len(vchecks),
            "paradigm_cards": len(prows), "self_contained": True}


def verify_review(d: str) -> tuple[bool, str]:
    """结构自洽检查：供 --review-deck 与验收第 42 项复用。"""
    p = os.path.join(d, "index.html")
    vtt = os.path.join(d, "video.vtt")
    if not os.path.isfile(p) or os.path.getsize(p) == 0:
        return False, "缺 index.html"
    s = open(p, encoding="utf-8").read()
    need = ("video.mp4", "video.vtt", "contact.png", "audio.png",
            "<video", "<track", "data-seek")
    miss = [x for x in need if x not in s]
    if miss:
        return False, "缺引用 " + ",".join(miss)
    if "http://" in s or "https://" in s or "//cdn" in s:
        return False, "含外部网络引用，非自包含"
    if not os.path.isfile(vtt):
        return False, "缺 video.vtt"
    vt = open(vtt, encoding="utf-8").read()
    if not vt.startswith("WEBVTT"):
        return False, "VTT 头不符"
    srt = os.path.join(d, "video.srt")
    if os.path.isfile(srt):
        a = len(re.findall(r"-->", open(srt, encoding="utf-8").read()))
        b = len(re.findall(r"-->", vt))
        if a != b:
            return False, f"SRT/VTT cue 数不一致 {a}/{b}"
        if a and b == 0:
            return False, "有 SRT 但 VTT 无字幕 cue"
    return True, (f"自包含 / {len(re.findall(r'data-seek', s))} 个跳转点 / "
                  f"{len(re.findall(r'-->', vt))} 条字幕 / {len(s.encode())} 字节")
