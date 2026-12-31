"""批量产品交付：把工作台层的批量编排与成品层的一键交付打通。

v1.1 的 `--batch` 与 `--product-build` 是两条独立路径：批量只出 MP4，
成品交付只做单支。研究报告指出商业价值集中在「批量变体 + 品牌令牌锁定 +
质量门禁」（范式 16），因此这里把两者合成一条：

    清单 → 逐支 deliver() → 独立成品目录 + 独立 zip → 离线总览台

设计约束：
- 路径基准取**清单文件所在目录**（沿用 v0.5 修过的坑教训），相对 spec 不被 cwd 覆盖；
- `--product-batch-dry-run` 只规划不渲染；`--only-changed` 按规范化 spec 哈希跳过；
- 总览台同样离线自包含、相对引用、确定性；
- 单支失败不阻断其余任务，总览如实标红并记原因。
"""

from __future__ import annotations

import hashlib
import html
import json
import os

FORMAT = "code2video.product-batch/1"


def _esc(x) -> str:
    return html.escape(str(x), quote=True)


def _load_manifest(path: str) -> dict:
    path = os.path.abspath(path)
    base = os.path.dirname(path)
    m = json.load(open(path, encoding="utf-8"))
    if not isinstance(m.get("jobs"), list) or not m["jobs"]:
        raise ValueError("清单缺 jobs 或为空")
    m["_path"], m["_base"] = path, base
    return m


def _resolve(base: str, p: str) -> str:
    return p if os.path.isabs(p) else os.path.abspath(os.path.join(base, p))


def plan(manifest: str) -> dict:
    """只规划：展开 job id / spec 路径 / 口径，绝不渲染。"""
    m = _load_manifest(manifest)
    dft = m.get("defaults") or {}
    jobs = []
    for i, j in enumerate(m["jobs"]):
        jid = str(j.get("id") or j.get("name") or f"job{i+1:02d}")
        sp = j.get("spec")
        if not sp:
            raise ValueError(f"job[{i}] 缺 spec；批量成品需要确定性 spec 输入")
        jobs.append({"id": jid, "spec": _resolve(m["_base"], str(sp)),
                     "standard": j.get("standard", dft.get("standard", "streaming")),
                     "workers": int(j.get("workers", dft.get("workers", 4))),
                     "theme_tokens": (j.get("theme_tokens")
                                      or dft.get("theme_tokens")),
                     "exists": os.path.isfile(_resolve(m["_base"], str(sp)))})
    ids = [j["id"] for j in jobs]
    if len(set(ids)) != len(ids):
        raise ValueError("job id 重复，会导致交付目录互相覆盖")
    return {"format": FORMAT, "manifest": m["_path"], "base": m["_base"],
            "total": len(jobs), "jobs": jobs,
            "ok": all(j["exists"] for j in jobs)}


CSS = """
:root{--bg:#0b1018;--panel:#131b28;--line:#26344c;--fg:#e7eefb;--mut:#8ea0bf;
--ok:#38d39f;--bad:#ff6b7a;--acc:#63a8ff}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);
font:14px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC",sans-serif}
a{color:var(--acc);text-decoration:none}a:hover{text-decoration:underline}
.wrap{max-width:1100px;margin:auto;padding:28px 22px 60px}
header{border-bottom:1px solid var(--line);padding-bottom:16px}
h1{font-size:21px;margin:0 0 5px}.mut{color:var(--mut);font-size:12px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:16px;margin-top:20px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:16px}
.card h2{font-size:16px;margin:0 0 8px}.badge{padding:3px 10px;border-radius:16px;font-size:11px;font-weight:700}
.ok{background:rgba(56,211,159,.14);color:var(--ok)}.bad{background:rgba(255,107,122,.14);color:var(--bad)}
table{width:100%;border-collapse:collapse;font-size:12px;margin-top:10px}
td{padding:5px 7px;border-bottom:1px solid rgba(38,52,76,.6)}td:first-child{color:var(--mut)}
.links{margin-top:12px;display:flex;gap:14px;flex-wrap:wrap}
.stat{display:flex;gap:22px;flex-wrap:wrap;margin-top:16px}
.stat div{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:11px 15px}
.stat b{font-size:19px;display:block}.stat span{color:var(--mut);font-size:11px}
footer{margin-top:26px;border-top:1px solid var(--line);padding-top:14px;color:var(--mut);font-size:11px}
"""


def render_overview(out_dir: str, result: dict) -> dict:
    """离线总览台：逐个成品的链接、指标与结论，无网络依赖。"""
    rows = []
    for r in result["results"]:
        jid = r["id"]
        d = r.get("delivery") or {}
        # skipped 表示增量命中、成品仍在目录里，必须照样给链接
        ready = r.get("status") in ("delivered", "skipped") and bool(r.get("delivery"))
        badge = ('<span class="badge ok">'
                 + ('可发布' if r.get("status") == "delivered" else '已缓存 · 可发布')
                 + '</span>' if ready
                 else '<span class="badge bad">' + _esc(r.get("status", "")) + '</span>')
        if ready:
            table = (
                f'<table><tr><td>成片</td><td>{d.get("render",{}).get("duration_sec","—")}s / '
                f'{d.get("render",{}).get("frames","—")} 帧</td></tr>'
                f'<tr><td>验收</td><td>{d.get("verify",{}).get("passed","—")}/'
                f'{d.get("verify",{}).get("total","—")}</td></tr>'
                f'<tr><td>门禁</td><td>{d.get("gate",{}).get("verdict","—")} · L0 '
                f'{d.get("gate",{}).get("L0","—")}</td></tr>'
                f'<tr><td>构建键</td><td class="mut">{_esc(d.get("build",{}).get("key","—"))}</td></tr>'
                f'<tr><td>审片台</td><td>{d.get("review",{}).get("words","—")} 词 / '
                f'{d.get("review",{}).get("vtt_cues","—")} 条字幕</td></tr></table>'
                f'<div class="links"><a href="{_esc(jid)}/index.html">打开审片台 ↗</a>'
                f'<a href="{_esc(jid)}.zip">下载成品包 ↓</a>'
                f'<a href="{_esc(jid)}/DELIVERY.md">交付说明</a></div>')
        else:
            table = f'<p class="mut">{_esc(r.get("error") or r.get("reason") or "未交付")}</p>'
        rows.append(f'<div class="card"><h2>{_esc(jid)} {badge}</h2>'
                    f'<div class="mut">口径 {_esc(r.get("standard",""))} · '
                    f'spec {_esc(os.path.basename(r.get("spec","")))}</div>{table}</div>')
    stats = [
        ("任务", result["total"]), ("交付", result["delivered"]),
        ("跳过", result["skipped"]), ("失败", result["failed"]),
        ("验收全绿", result["all_pass"]),
    ]
    stat = "".join(f'<div><b>{_esc(v)}</b><span>{_esc(k)}</span></div>'
                   for k, v in stats)
    doc = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>批量成品总览</title><style>{CSS}</style></head><body><div class="wrap">
<header><h1>批量成品总览</h1><div class="mut">{FORMAT} · 离线自包含 · 相对引用，整体拷走仍可用</div></header>
<div class="stat">{stat}</div><div class="grid">{''.join(rows)}</div>
<footer>每支成品自带审片台、41+ 项验收、L0/L1/L2 门禁、内容寻址构建清单与规范 IR；
报告结论由确定性流水线复算，非人工声明。</footer></div></body></html>"""
    out = os.path.join(out_dir, "总览.html")
    with open(out, "w", encoding="utf-8") as f:
        f.write(doc)
    return {"path": out, "bytes": len(doc.encode())}


def run(manifest: str, out_dir: str, *, dry_run: bool = False,
        only_changed: bool = False) -> dict:
    p = plan(manifest)
    out_dir = os.path.abspath(out_dir)
    if not dry_run:
        os.makedirs(out_dir, exist_ok=True)
    results = []
    for j in p["jobs"]:
        jid = j["id"]
        rec = {"id": jid, "spec": j["spec"], "standard": j["standard"]}
        if not j["exists"]:
            rec.update({"status": "error", "error": "spec 文件不存在"})
            results.append(rec)
            continue
        if dry_run:
            rec.update({"status": "planned",
                        "target": os.path.join(out_dir, jid)})
            results.append(rec)
            continue
        try:
            from .spec import load_spec
            spec = load_spec(j["spec"])
            if j["theme_tokens"]:
                from .theme_tokens import register_tokens
                register_tokens(_resolve(p["base"], str(j["theme_tokens"])))
            d = os.path.join(out_dir, jid)
            digest = hashlib.sha256(json.dumps(
                spec, ensure_ascii=False, sort_keys=True,
                default=str).encode()).hexdigest()[:16]
            stamp = os.path.join(d, ".product_spec_sha")
            if (only_changed and os.path.isfile(os.path.join(d, "delivery.json"))
                    and os.path.isfile(stamp)
                    and open(stamp, encoding="utf-8").read().strip() == digest):
                rec.update({"status": "skipped",
                            "delivery": json.load(open(os.path.join(d, "delivery.json"),
                                                      encoding="utf-8"))})
                results.append(rec)
                continue
            from .product_build import deliver
            s = deliver(spec, d, standard=j["standard"], workers=j["workers"])
            with open(stamp, "w", encoding="utf-8") as f:
                f.write(digest)
            rec.update({"status": "delivered" if s["ok"] else "blocked",
                        "delivery": s})
        except Exception as exc:  # noqa: BLE001
            rec.update({"status": "error",
                        "error": f"{type(exc).__name__}: {exc}"})
        results.append(rec)
    counts = {k: sum(1 for r in results if r["status"] == k)
              for k in ("planned", "skipped", "delivered", "blocked", "error")}
    all_pass = sum(1 for r in results
                   if (r.get("delivery") or {}).get("verify", {}).get("verdict")
                   == "PASS")
    result = {"format": FORMAT, "manifest": p["manifest"], "out_dir": out_dir,
              "dry_run": dry_run, "only_changed": only_changed,
              "total": p["total"], "results": results,
              "delivered": counts["delivered"], "skipped": counts["skipped"],
              "planned": counts["planned"],
              "failed": counts["error"] + counts["blocked"],
              "all_pass": all_pass,
              "ok": counts["error"] + counts["blocked"] == 0}
    if not dry_run:
        with open(os.path.join(out_dir, "总览.json"), "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        result["overview"] = render_overview(out_dir, result)
    return result
