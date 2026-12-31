"""产品 MVP：本地零依赖 Web 工作台，把引擎能力变成「填需求 → 出片」的产品闭环。

设计依据：
- 生产级视频系统普遍是「异步 task_id + 轮询」而非同步阻塞，任务显式建模
  CREATED → QUEUED → PLANNING → RENDERING → COMPLETED / FAILED / CANCELED，
  每次迁移写事件日志；接入层做参数归一化与白名单校验。
- 开发者工具产品化的硬约束：Web 界面与 CLI 复用同一套命令服务，
  不复制业务逻辑。本模块的 PLANNING 调 `brief.expand_brief`，RENDERING 调
  `product_build.deliver`，与 `code2video --brief` / `--product-build` 同源。
- 本地 Web UI 默认只读、单进程、无鉴权、无数据库；任务与产物落盘可恢复。

零新增依赖：仅 Python 标准库 http.server + 现有引擎。不发网络请求。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
import traceback
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

FORMAT = "code2video.mvp/1"
VOICE_BACKENDS = ("auto", "local", "edge", "piper", "sherpa", "neural",
                  "segments", "external", "none")
VOICE_STYLES = ("narration-relaxed", "narration", "newscast", "documentary",
                "calm", "cheerful", "bright")
MAX_REMIX_SOURCES = 4
# 已进入 worker 的状态：取消无法真正中止渲染，必须明确拒绝而非假装取消
RUNNING_STATES = ("PLANNING", "PREFLIGHT", "VOICE", "RENDERING")

STATES = ("CREATED", "QUEUED", "PLANNING", "PREFLIGHT", "VOICE",
          "RENDERING", "COMPLETED", "BLOCKED", "FAILED", "CANCELED")
TERMINAL = ("COMPLETED", "BLOCKED", "FAILED", "CANCELED")
NEXT = {"CREATED": "QUEUED", "QUEUED": "PLANNING",
        "PLANNING": "PREFLIGHT", "PREFLIGHT": "VOICE",
        "VOICE": "RENDERING", "RENDERING": "COMPLETED"}


def _root() -> str:
    return os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def capabilities() -> dict:
    """能力清单直接取引擎真值，不手写枚举。"""
    from .metadata import export_capabilities, truth
    c = export_capabilities()
    t = truth()
    return {"format": FORMAT, "version": t["version"],
            "recipes": c["recipes"], "aspects": c["aspects"],
            "themes": c.get("themes", []), "scenes": c["scenes"],
            "quality_checks": t["quality_checks"],
            "voice_backends": list(VOICE_BACKENDS),
            "voice_styles": list(VOICE_STYLES),
            "voices": list(__import__(
                "code2video.voice", fromlist=["EDGE_ZH_VOICES"]).EDGE_ZH_VOICES),
            "states": list(STATES)}


def validate_request(r: dict) -> tuple[dict | None, str]:
    """接入层：白名单 + 长度上限 + 兜底，降低渲染期失败率。"""
    if not isinstance(r, dict):
        return None, "请求体必须是 JSON 对象"
    cap = capabilities()
    title = str(r.get("title") or "").strip()
    if not title:
        return None, "缺 title"
    if len(title) > 80:
        return None, "title 超过 80 字"
    points = r.get("points") or []
    if isinstance(points, str):
        points = [x.strip() for x in re.split(r"[\n|；;]", points) if x.strip()]
    if not isinstance(points, list):
        return None, "points 必须是数组或换行分隔文本"
    points = [str(x).strip()[:120] for x in points if str(x).strip()][:8]
    recipe = str(r.get("recipe") or "tutorial")
    if recipe not in cap["recipes"]:
        return None, "非法配方 " + recipe
    aspect = str(r.get("aspect") or "16:9")
    if aspect not in cap["aspects"]:
        return None, "非法画幅 " + aspect
    theme = str(r.get("theme") or "midnight")
    if cap["themes"] and theme not in cap["themes"]:
        return None, "非法主题 " + theme
    try:
        duration = float(r.get("duration") or 20)
    except (TypeError, ValueError):
        return None, "duration 必须是数字"
    if not (8 <= duration <= 90):
        return None, "duration 需在 8–90 秒"
    tone = str(r.get("tone") or "")[:40]
    plan_only = bool(r.get("plan_only"))
    autofix = bool(r.get("autofix"))
    # --- 语音工作台：后端/音色/风格白名单，路径类只收已存在的本地目录或文件 ---
    from .voice import EDGE_ZH_VOICES
    backend = str(r.get("voice_backend") or "auto")
    if backend not in VOICE_BACKENDS:
        return None, "非法语音后端 " + backend
    voice_id = str(r.get("voice_id") or "zh-CN-YunxiNeural")
    if voice_id not in EDGE_ZH_VOICES:
        return None, "非法音色 " + voice_id
    voice_style = str(r.get("voice_style") or "narration-relaxed")
    if voice_style not in VOICE_STYLES:
        return None, "非法语音风格 " + voice_style
    require_natural = bool(r.get("require_natural_voice"))
    seg_dir = r.get("voice_segments_dir")
    if seg_dir is not None:
        seg_dir = os.path.realpath(str(seg_dir))
        if not os.path.isdir(seg_dir):
            return None, "逐句音轨目录不存在 " + seg_dir
    track = r.get("voice_track")
    if track is not None:
        track = os.path.realpath(str(track))
        if not os.path.isfile(track):
            return None, "音轨文件不存在 " + track
    if backend == "segments" and not seg_dir:
        return None, "segments 后端需要 voice_segments_dir"
    if backend == "external" and not track:
        return None, "external 后端需要 voice_track"
    # --- 从已有成片改一版：只收任务 id，不接受任意视频路径，避免任意文件读 ---
    remix_from = r.get("remix_from")
    if remix_from is not None:
        remix_from = str(remix_from).strip()
        if not re.fullmatch(r"[0-9a-f]{12}", remix_from):
            return None, "remix_from 必须是 12 位任务 id"
    pick = r.get("remix_pick")
    if pick is not None:
        pick = str(pick).strip() or None
        if pick and len(pick) > 500:
            return None, "remix_pick 过长"
    sources = r.get("remix_sources")
    if sources is not None:
        if isinstance(sources, str):
            sources = [x.strip() for x in re.split(r"[,\n]", sources)
                       if x.strip()]
        if not isinstance(sources, list):
            return None, "remix_sources 必须是数组或逗号分隔文本"
        sources = [str(x).strip() for x in sources if str(x).strip()]
        if len(sources) > MAX_REMIX_SOURCES:
            return None, f"remix_sources 最多 {MAX_REMIX_SOURCES} 支"
        for x in sources:
            if not re.fullmatch(r"[0-9a-f]{12}", x):
                return None, "remix_sources 含非法任务 id " + x
        if len(set(sources)) != len(sources):
            return None, "remix_sources 有重复任务"
        sources = sources or None
    picks = r.get("remix_picks")
    if picks is not None:
        if not isinstance(picks, dict):
            return None, "remix_picks 必须是 {任务id: 镜头id串} 对象"
        picks = {str(k): str(v)[:500] for k, v in picks.items()}
    try:
        repeat = int(r.get("remix_repeat") or 1)
    except (TypeError, ValueError):
        return None, "remix_repeat 必须是整数"
    if not (1 <= repeat <= 20):
        return None, "remix_repeat 需在 1–20"
    if sources and remix_from and remix_from not in sources:
        return None, "remix_from 必须包含在 remix_sources 中"
    if picks and not (sources or remix_from):
        return None, "remix_picks 需要配合 remix_sources / remix_from"
    # 重混内容全部来自源片，不要求用户再给要点；新建片仍必须给
    if not points and not (sources or remix_from):
        return None, "至少给一个要点"
    return {"title": title, "subtitle": str(r.get("subtitle") or "")[:100],
            "points": points, "recipe": recipe, "aspect": aspect,
            "theme": theme, "duration": duration, "tone": tone,
            "plan_only": plan_only, "autofix": autofix,
            "voice_backend": backend, "voice_id": voice_id,
            "voice_style": voice_style, "require_natural_voice": require_natural,
            "voice_segments_dir": seg_dir, "voice_track": track,
            "remix_from": remix_from, "remix_pick": pick,
            "remix_sources": sources, "remix_picks": picks,
            "remix_repeat": repeat,
            "engine": "code2video"}, ""


class JobStore:
    """文件型任务仓：状态机、事件日志、崩溃恢复。"""

    def __init__(self, data_dir: str):
        self.root = os.path.abspath(data_dir)
        os.makedirs(self.root, exist_ok=True)
        self._lock = threading.Lock()
        self._queue: list[str] = []
        self._cv = threading.Condition()
        self._worker = None
        self._recover()

    def path(self, jid: str) -> str:
        return os.path.join(self.root, jid + ".json")

    def dir(self, jid: str) -> str:
        d = os.path.join(self.root, "artifacts", jid)
        os.makedirs(d, exist_ok=True)
        return d

    def _read(self, jid: str) -> dict:
        return json.load(open(self.path(jid), encoding="utf-8"))

    def _write(self, j: dict):
        p = self.path(j["id"])
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(j, f, ensure_ascii=False, indent=2)
        os.replace(tmp, p)

    def _recover(self):
        """进程内中断的渲染任务不假装完成，标 FAILED 并给出可重试提示。"""
        for fn in sorted(os.listdir(self.root)):
            if not fn.endswith(".json"):
                continue
            try:
                j = json.load(open(os.path.join(self.root, fn), encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if j.get("state") in ("QUEUED", "PLANNING", "PREFLIGHT",
                                  "VOICE", "RENDERING"):
                self._event(j, "RECOVERED", "进程重启，中断任务需重新提交")
                j["state"] = "FAILED"
                j["error"] = "进程中断；请重新提交"
                self._write(j)

    @staticmethod
    def _event(j: dict, state: str, detail: str):
        j.setdefault("events", []).append(
            {"at": _now(), "state": state, "detail": detail[:300]})
        j["state"] = state
        j["updated_at"] = _now()

    def source_jobs(self, req: dict) -> list[dict]:
        """多源重混：解析、校验并返回源任务对象列表（按用户给定顺序）。"""
        ids = req.get("remix_sources") or (
            [req["remix_from"]] if req.get("remix_from") else [])
        if not ids:
            return []
        out = []
        for src in ids:
            sj = self.get(src)
            if not sj or sj["state"] != "COMPLETED":
                raise ValueError("源任务不存在或未完成 " + src)
            sa = sj.get("artifacts") or {}
            if not (os.path.isfile(sa.get("video", ""))
                    and os.path.isfile(sa.get("report", ""))
                    and os.path.isfile(sa.get("spec", ""))):
                raise ValueError("源任务成片/报告/spec 不齐 " + src)
            # 必须与 remix._load_clip / _pick 的 id 口径一致：
            # 源 spec.json 的 s00... 只是出片输入，报告反推后可能是 c0_cover...
            pick = (req.get("remix_picks") or {}).get(src)
            if pick is None and len(ids) == 1:
                pick = req.get("remix_pick")
            if pick:
                from .reverse import spec_from_report
                rep = json.load(open(sa["report"], encoding="utf-8"))
                rspec = spec_from_report(rep)
                valid = {str(x.get("id")) for x in rspec["scenes"]}
                want = [x.strip() for x in str(pick).split(",") if x.strip()]
                bad = [x for x in want if x not in valid]
                if bad:
                    raise ValueError(f"源片 {src} 无这些镜头: " +
                                     ", ".join(bad[:8]))
            out.append(sj)
        return out

    def assets(self) -> list[dict]:
        """素材库索引：已交付成片的脱敏元数据，供跨片重混挑选。"""
        out = []
        for fn in sorted(os.listdir(self.root)):
            if not fn.endswith(".json"):
                continue
            try:
                j = self._read(fn[:-5])
            except (OSError, ValueError):
                continue
            if j.get("state") != "COMPLETED":
                continue
            a = j.get("artifacts") or {}
            if not (os.path.isfile(a.get("video", ""))
                    and os.path.isfile(a.get("report", ""))
                    and os.path.isfile(a.get("spec", ""))):
                continue
            try:
                rep = json.load(open(a["report"], encoding="utf-8"))
                spec = json.load(open(a["spec"], encoding="utf-8"))
            except (OSError, ValueError):
                continue
            prov = rep.get("provenance")
            out.append({
                "id": j["id"], "title": (j.get("request") or {}).get("title", ""),
                "recipe": (j.get("plan") or {}).get("recipe", ""),
                "scenes": len(spec.get("scenes") or []),
                "duration_sec": (j.get("result") or {}).get("duration_sec"),
                "resolution": rep.get("resolution"), "fps": rep.get("fps"),
                "theme": rep.get("theme"),
                "generation": (prov or {}).get("generation", 1),
                "lossless": bool((spec.get("meta") or {}).get("lossless", True)),
                "verify": (j.get("result") or {}).get("verify"),
                "created_at": j.get("created_at"),
            })
        return sorted(out, key=lambda x: x["created_at"] or "", reverse=True)

    def create(self, req: dict) -> dict:
        self.source_jobs(req)
        jid = uuid.uuid5(uuid.NAMESPACE_URL,
                         "code2video:" + json.dumps(req, ensure_ascii=False,
                                                    sort_keys=True)).hex[:12]
        p = self.path(jid)
        if os.path.isfile(p):
            j = self._read(jid)
            if j["state"] not in TERMINAL:
                return j  # 幂等：相同需求不重复排队
        j = {"format": FORMAT, "id": jid, "state": "CREATED",
             "created_at": _now(), "updated_at": _now(),
             "request": req, "events": [], "plan": None, "result": None,
             "error": "", "artifacts": {}}
        self._event(j, "CREATED", "需求已接收")
        self._write(j)
        with self._cv:
            self._queue.append(jid)
            self._cv.notify()
        return j

    def get(self, jid: str) -> dict | None:
        return self._read(jid) if os.path.isfile(self.path(jid)) else None

    def list(self) -> list[dict]:
        out = []
        for fn in sorted(os.listdir(self.root)):
            if fn.endswith(".json"):
                try:
                    j = self._read(fn[:-5])
                except (OSError, ValueError):
                    continue
                out.append({k: j.get(k) for k in
                            ("id", "state", "created_at", "updated_at",
                             "plan", "result", "error")})
        return sorted(out, key=lambda x: x["created_at"], reverse=True)

    def cancel(self, jid: str) -> dict | None:
        with self._lock:
            j = self.get(jid)
            if not j:
                return None
            if j["state"] in TERMINAL:
                return j
            # 已进 worker 的任务无法真正中止：标记 CANCELED 会与 worker 继续写盘矛盾。
            # 明确拒绝，让调用方知道取消未生效，而不是给一个假的 CANCELED 状态。
            if j["state"] in RUNNING_STATES:
                j["cancel_rejected"] = ("任务已进入 " + j["state"] +
                                        "，单 worker 串行执行不支持中途取消")
                self._event(j, j["state"], "收到取消请求，但渲染中不可取消")
                self._write(j)
                return j
            self._event(j, "CANCELED", "用户取消")
            self._write(j)
        with self._cv:
            if jid in self._queue:
                self._queue.remove(jid)
        return j

    def start_worker(self, *, render: bool = True):
        if self._worker and self._worker.is_alive():
            return self._worker
        self._worker = threading.Thread(
            target=self._loop, args=(render,), daemon=True,
            name="code2video-mvp-worker")
        self._worker.start()
        return self._worker

    def _loop(self, render: bool):
        while True:
            with self._cv:
                while not self._queue:
                    self._cv.wait()
                jid = self._queue.pop(0)
            j = self.get(jid)
            if not j or j["state"] in TERMINAL:
                continue
            self._event(j, "QUEUED", "进入串行渲染队列")
            self._write(j)
            try:
                self._run(j, render)
            except Exception as e:  # noqa: BLE001
                self._event(j, "FAILED", f"{type(e).__name__}: {e}")
                j["error"] = f"{type(e).__name__}: {e}"
                j["traceback"] = traceback.format_exc()[-2000:]
                self._write(j)

    def _run(self, j: dict, render: bool):
        from .brief import expand_brief
        self._event(j, "PLANNING", "需求展开为声明式分镜")
        self._write(j)
        req = j["request"]
        brief = {"title": req.get("title", "未命名"),
                 "subtitle": req.get("subtitle", ""),
                 "points": req.get("points", []),
                 "recipe": req.get("recipe", "tutorial"),
                 "aspect": req.get("aspect", "16:9"),
                 "theme": req.get("theme", "midnight"),
                 "duration": req.get("duration", 20),
                 "tone": req.get("tone", "")}
        d = self.dir(j["id"])
        sp = os.path.join(d, "spec.json")
        srcs = self.source_jobs(req)
        if srcs:
            # 源任务由接入层校验过；manifest 由服务端生成，不接受用户给的视频路径
            picks = req.get("remix_picks") or {}
            clips = []
            for sj in srcs:
                sa = sj["artifacts"]
                c = {"video": sa["video"], "report": sa["report"],
                     "repeat": req.get("remix_repeat", 1)}
                pick = picks.get(sj["id"])
                if pick is None and len(srcs) == 1:
                    pick = req.get("remix_pick")
                if pick:
                    c["scenes"] = [x.strip() for x in str(pick).split(",")
                                   if x.strip()]
                clips.append(c)
            manifest = {"format": "code2video.remix-manifest/1",
                        "clips": clips, "meta": {"title": req.get("title", "")}}
            mp = os.path.join(d, "remix_manifest.json")
            with open(mp, "w", encoding="utf-8") as f:
                json.dump(manifest, f, ensure_ascii=False, indent=2)
            j["artifacts"]["remix_manifest"] = mp
            from .remix import remix
            # base_dir 取首个源片目录；清单里的 video/report 均为绝对路径
            rx = remix(manifest, base_dir=os.path.dirname(
                srcs[0]["artifacts"]["video"]))
            ap = os.path.join(d, "remix_audit.json")
            audit = {k: v for k, v in rx.items() if k != "spec"}
            with open(ap, "w", encoding="utf-8") as f:
                json.dump(audit, f, ensure_ascii=False, indent=2)
            j["artifacts"]["remix_audit"] = ap
            if not rx["ok"]:
                self._event(j, "FAILED", "重混清单无法组合成 spec")
                j["error"] = "重混失败：" + "; ".join(rx["issues"])
                j["result"] = {"blocked": True, "verify": None}
                self._write(j)
                return
            spec = rx["spec"]
            with open(sp, "w", encoding="utf-8") as f:
                json.dump(spec, f, ensure_ascii=False, indent=2)
            prov = spec["meta"].get("provenance") or {}
            lp = os.path.join(d, "lineage.json")
            with open(lp, "w", encoding="utf-8") as f:
                json.dump(prov, f, ensure_ascii=False, indent=2)
            j["artifacts"]["lineage"] = lp
            plan = {"recipe": "remix", "scene_count": rx["scenes"],
                    "target_duration_sec": rx["duration_sec"],
                    "planned_duration_sec": rx["duration_sec"],
                    "narration_auto_generated": 0}
            j["remix"] = {"source_job": srcs[0]["id"],
                          "source_jobs": [x["id"] for x in srcs],
                          "sources": len(srcs),
                          "generation": prov.get("generation"),
                          "scenes": rx["scenes"], "duration_sec": rx["duration_sec"],
                          "lossless": rx["lossless"],
                          "warnings": rx["warnings"],
                          "origins": len(rx.get("origins") or []),
                          "spec_sha256": rx.get("spec_sha256"),
                          "lineage_sha256": prov.get("lineage_sha256")}
            self._event(j, "PLANNING",
                        f"重混 {rx['scenes']} 镜头 / {rx['duration_sec']}s / "
                        f"第 {prov.get('generation')} 代")
            self._write(j)
        else:
            spec, plan = expand_brief(dict(brief))
            with open(sp, "w", encoding="utf-8") as f:
                json.dump(spec, f, ensure_ascii=False, indent=2)
        j["plan"] = {"recipe": plan["recipe"], "scenes": plan["scene_count"],
                     "target_duration_sec": plan["target_duration_sec"],
                     "planned_duration_sec": plan["planned_duration_sec"],
                     "spec": os.path.relpath(sp, self.root)}
        j["artifacts"]["spec"] = sp
        self._event(j, "PLANNING", f"{plan['scene_count']} 镜头 / "
                    f"{plan['planned_duration_sec']}s 已排定")
        self._write(j)
        self._event(j, "PREFLIGHT", "出片前预检 spec（布局 / 文案 / 语音口径）")
        self._write(j)
        from .preflight import preflight
        pf = preflight(spec)
        pp = os.path.join(d, "preflight.json")
        with open(pp, "w", encoding="utf-8") as f:
            json.dump(pf, f, ensure_ascii=False, indent=2)
        j["artifacts"]["preflight"] = pp
        fixed = None
        if req.get("autofix") and pf["verdict"] == "FAIL":
            from .autofix import autofix
            fixed = autofix(spec)
            ap = os.path.join(d, "autofix.json")
            with open(ap, "w", encoding="utf-8") as f:
                json.dump(fixed, f, ensure_ascii=False, indent=2)
            j["artifacts"]["autofix"] = ap
            j["autofix_report"] = {
                "changes": len(fixed["changes"]),
                "resolved": fixed["resolved"],
                "errors_left": fixed["errors_left"],
                "skipped": fixed["skipped"],
                "before": fixed["before"]["verdict"],
                "after": fixed["after"]["verdict"]}
            if fixed["resolved"]:
                spec = fixed["spec"]
                with open(sp, "w", encoding="utf-8") as f:
                    json.dump(spec, f, ensure_ascii=False, indent=2)
                pf = preflight(spec)
                with open(pp, "w", encoding="utf-8") as f:
                    json.dump(pf, f, ensure_ascii=False, indent=2)
            self._event(j, "PREFLIGHT",
                        f"autofix {len(fixed['changes'])} 处改动 / "
                        f"{fixed['before']['verdict']}→{fixed['after']['verdict']}"
                        + ("" if fixed["resolved"] else " / 仍有不可修项"))
            self._write(j)
        j["preflight"] = {"verdict": pf["verdict"], "passed": pf["passed"],
                         "total": pf["total"],
                         "predicted": pf["predicted_verify_failures"],
                         "fixes": pf["fixes"],
                         "note": pf["note"]}
        j["fixes"] = pf["fixes"]
        if pf["verdict"] == "FAIL":
            self._event(j, "BLOCKED",
                        f"预检 {pf['passed']}/{pf['total']}，拦下 "
                        f"{len(pf['predicted_verify_failures'])} 类预测失败项")
            j["error"] = ("预检未通过（" + str(pf["passed"]) + "/" +
                          str(pf["total"]) + "）；预测验收失败项 " +
                          ", ".join(pf["predicted_verify_failures"]) +
                          "；修复建议见产物区")
            j["result"] = {"blocked": True, "plan_only": bool(
                req.get("plan_only")), "verify": None}
            self._write(j)
            return  # 不浪费一次渲染
        self._event(j, "PREFLIGHT",
                    f"预检 {pf['verdict']} {pf['passed']}/{pf['total']}，放行")
        self._write(j)
        # --- VOICE：配音清单 + 逐句音轨体检，路径类字段不写进 spec 快照 ---
        self._event(j, "VOICE", "导出配音清单并体检音轨资产")
        self._write(j)
        vb = req.get("voice_backend", "auto")
        for key, val in (("voice_backend", vb),
                         ("voice_id", req.get("voice_id")),
                         ("voice_style", req.get("voice_style")),
                         ("require_neural", req.get("require_natural_voice"))):
            if val is not None:
                spec["meta"][key] = val
        from .voice_plan import voice_plan, write_voice_plan, doctor_track
        vp = voice_plan(spec)
        vp_json = os.path.join(d, "voice_plan.json")
        vp_md = os.path.join(d, "voice_plan.md")
        write_voice_plan(vp, vp_json, "json")
        write_voice_plan(vp, vp_md, "md")
        j["artifacts"]["voice_plan"] = vp_json
        j["artifacts"]["voice_plan_md"] = vp_md
        j["voice"] = {"backend": vb, "voice_id": req.get("voice_id"),
                      "style": req.get("voice_style"),
                      "require_natural": req.get("require_natural_voice"),
                      "segments": vp["segment_count"],
                      "total_target_speech_sec": vp["total_target_speech_sec"],
                      "available_voices": vp["available_voices"]}
        voice_overrides = {"require_neural": bool(
            req.get("require_natural_voice"))}
        seg = req.get("voice_segments_dir")
        track = req.get("voice_track")
        if seg:
            voice_overrides["segments_dir"] = seg
        if track:
            voice_overrides["external_track"] = track
        if seg and vb in ("segments", "neural", "auto"):
            doc = doctor_track(seg, spec)
            dp = os.path.join(d, "voice_doctor.json")
            with open(dp, "w", encoding="utf-8") as f:
                json.dump(doc, f, ensure_ascii=False, indent=2)
            j["artifacts"]["voice_doctor"] = dp
            j["voice"]["doctor"] = {
                "verdict": doc["verdict"], "passed": doc["passed"],
                "total": doc["total"],
                "failed": [c["check"] for c in doc["checks"] if not c["pass"]],
                "hint": doc["hint"], "advisory": doc.get("advisory", {})}
            self._event(j, "VOICE",
                        f"音轨体检 {doc['verdict']} {doc['passed']}/{doc['total']}")
            self._write(j)
            if doc["verdict"] == "FAIL":
                self._event(j, "BLOCKED", "音轨体检未通过，拦下出片")
                j["error"] = ("音轨体检未通过（" + str(doc["passed"]) + "/" +
                              str(doc["total"]) + "）：" +
                              ", ".join(c["check"] for c in doc["checks"]
                                        if not c["pass"]) +
                              "；" + doc["hint"])
                j["result"] = {"blocked": True, "plan_only": bool(
                    req.get("plan_only")), "verify": None}
                self._write(j)
                return  # 音轨缺段/裁切/词边界错配，不浪费一次渲染
        # 硬开关「必须真人级」：在 VOICE 阶段探测音源，缺音源直接拦下，
        # 不让 NeuralVoiceUnavailable 浪费到 RENDERING 才抛。
        # SegmentsDirBackend.available() 只判目录存在，须用 doctor 结论收紧，
        # 否则「空目录」会被误判为已有真人音源。
        if req.get("require_natural_voice"):
            from .voice import (VoiceConfig as _VC, EdgeTTSBackend,
                                SherpaOnnxBackend, PiperBackend,
                                ExternalTrackBackend, probe_backends)
            pcfg = _VC(backend=vb, voice=req.get("voice_id"),
                       style=req.get("voice_style"),
                       segments_dir=seg, external_track=track,
                       require_neural=True)
            probe = probe_backends(pcfg)
            seg_ok = bool(seg and j["voice"].get("doctor", {}).get(
                "verdict") == "PASS")
            probe["segments_dir_verified"] = seg_ok
            if seg and not seg_ok:
                alternatives = [EdgeTTSBackend().available(),
                                SherpaOnnxBackend().available(),
                                PiperBackend().available(),
                                ExternalTrackBackend(track).available()]
                probe["neural_ready"] = any(alternatives)
            j["voice"]["probe"] = probe
            if not probe.get("neural_ready"):
                self._event(j, "BLOCKED", "要求真人级朗读但无可用音源")
                j["error"] = ("要求真人级朗读，但当前环境没有可用的真人级音源；"
                              "不静默降级到机械音。提供方式：① 逐句真人/神经音频"
                              "放进目录并选 segments 后端；② voice_track 给整条音轨"
                              "并选 external；③ 服务可达的机器上选 edge；"
                              "④ 配置 sherpa / piper 本地模型。")
                j["result"] = {"blocked": True, "plan_only": bool(
                    req.get("plan_only")), "verify": None}
                self._write(j)
                return
        self._event(j, "VOICE",
                    f"{vp['segment_count']} 句配音清单 / 累计可用朗读 "
                    f"{vp['total_target_speech_sec']}s")
        self._write(j)
        if req.get("plan_only") or not render:
            j["result"] = {"plan_only": True, "verify": None}
            self._event(j, "COMPLETED", "仅规划，未渲染（plan_only）")
            self._write(j)
            return
        self._event(j, "RENDERING", "调用 product_build.deliver 出片")
        self._write(j)
        from .product_build import deliver
        out = os.path.join(d, "delivery")
        summary = deliver(spec, out, title=req["title"],
                          engine_root=_root(), voice_overrides=voice_overrides)
        mp4 = os.path.join(out, "video.mp4")
        j["artifacts"].update({
            "delivery": out, "video": mp4,
            "report": os.path.join(out, "report.json"),
            "verify": os.path.join(out, "verify.json"),
            "review": os.path.join(out, "index.html"),
            "package": summary["package"]["path"],
        })
        j["result"] = {"plan_only": False,
                       "verify": summary.get("verify"),
                       "gate": summary.get("gate"),
                       "duration_sec": (summary.get("render") or {}).get(
                           "duration_sec"),
                       "files": summary.get("files", [])}
        v = summary.get("verify") or {}
        self._event(j, "COMPLETED",
                    f"验收 {v.get('verdict')} {v.get('passed')}/"
                    f"{v.get('total')} / "
                    f"门禁 {summary.get('gate', {}).get('verdict')}")
        self._write(j)


def ui_html() -> str:
    """内联单页：科研极简，零外链、零 CDN、零框架。"""
    return """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>code2video · 视频工作台</title>
<style>
:root{--ink:#14181f;--sub:#5b6472;--line:#dfe3e8;--accent:#1c4f8b;--bg:#fff}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);
font:14px/1.7 "WenQuanYi Micro Hei",-apple-system,serif}
.wrap{max-width:960px;margin:0 auto;padding:32px 24px 64px}
header{border-bottom:1px solid var(--line);padding-bottom:18px;margin-bottom:28px}
h1{font-size:20px;font-weight:600;margin:0 0 4px}
.meta{color:var(--sub);font-size:12px;font-family:ui-monospace,monospace}
section{margin:0 0 34px}h2{font-size:13px;font-weight:600;letter-spacing:.08em;
color:var(--accent);border-bottom:1px solid var(--line);padding-bottom:8px;margin:0 0 16px}
label{display:block;font-size:12px;color:var(--sub);margin:12px 0 4px}
input,textarea,select,button{font:inherit;color:var(--ink)}
input,textarea,select{width:100%;border:1px solid var(--line);background:#fff;
padding:9px 10px;border-radius:2px}
textarea{min-height:104px;resize:vertical}select{cursor:pointer}
.row{display:grid;grid-template-columns:repeat(3,1fr);gap:14px}
button{border:1px solid var(--accent);background:var(--accent);color:#fff;
padding:10px 22px;cursor:pointer;border-radius:2px;margin-top:18px}
button.ghost{background:#fff;color:var(--accent);margin-left:8px}
button:disabled{opacity:.45;cursor:not-allowed}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{text-align:left;padding:8px 10px;border-bottom:1px solid var(--line)}
th{font-weight:500;color:var(--sub);font-size:12px}
td.num,th.num{text-align:right;font-family:ui-monospace,monospace}
.mono{font-family:ui-monospace,monospace;font-size:12px;color:var(--sub)}
.ok{color:#146c43}.bad{color:#a12622}.wait{color:#8a6516}
video{width:100%;max-width:640px;background:#000;border:1px solid var(--line)}
.msg{border:1px solid var(--line);padding:10px 12px;margin-top:14px;font-size:13px}
footer{border-top:1px solid var(--line);padding-top:14px;color:var(--sub);font-size:12px}
.hidden{display:none}
</style></head><body><div class="wrap">
<header><h1>code2video · 视频工作台</h1>
<div class="meta" id="cap">加载能力清单…</div></header>

<section><h2>01 / 需求</h2>
<label>标题</label><input id="title" value="本周数据简报" maxlength="80">
<label>要点（每行一条，最多 8 条）</label>
<textarea id="points">活跃用户增长 12%
推理成本下降 40%
智能体采纳率翻倍</textarea>
<div class="row">
<div><label>配方</label><select id="recipe"></select></div>
<div><label>画幅</label><select id="aspect"></select></div>
<div><label>主题</label><select id="theme"></select></div>
</div>
<div class="row">
<div><label>时长（秒）</label><input id="duration" type="number" value="20" min="8" max="90"></div>
<div><label>语气</label><input id="tone" value="简洁" maxlength="40"></div>
<div><label>模式</label><select id="plan_only">
<option value="0">完整出片</option><option value="1">仅规划（不渲染）</option>
</select></div></div>
<div class="row"><div><label>预检</label><select id="autofix">
<option value="0">预检拦下并给建议</option><option value="1">自动修复后出片</option>
</select></div></div>
<button id="submit">提交任务</button>
<button class="ghost" id="refresh">刷新任务</button>
<div class="msg hidden" id="msg"></div>
</section>

<section><h2>02 / 语音</h2>
<div class="row">
<div><label>语音后端</label><select id="voice_backend"></select></div>
<div><label>神经音色</label><select id="voice_id"></select></div>
<div><label>表达风格</label><select id="voice_style"></select></div>
</div>
<div class="row">
<div><label>逐句音轨目录</label><input id="voice_segments_dir" placeholder="留空=用引擎默认"></div>
<div><label>整条音轨文件</label><input id="voice_track" placeholder="留空=不用"></div>
<div><label>必须真人级朗读</label><select id="require_natural_voice">
<option value="0">否（允许自动回退）</option><option value="1">是（无音源直接拒绝）</option>
</select></div>
</div>
<div class="mono">配音清单与音轨体检在 VOICE 阶段产出；后端为 segments 时可下发给配音员或批量 TTS。</div>
</section>

<section><h2>03 / 改一版</h2>
<div class="row">
<div><label>源任务 ID（留空=新建）</label><input id="remix_from" placeholder="从产物区点「以此片改一版」自动填入"></div>
<div><label>镜头 id（逗号分隔，留空=全部）</label><input id="remix_pick" placeholder="留空=全部镜头"></div>
<div><label>重复次数</label><input id="remix_repeat" type="number" value="1" min="1" max="20"></div>
</div>
<div id="asset_sel" class="mono">已选跨片素材 0 / 4：—</div>
<table id="assets"><thead><tr><th>ID</th><th>标题</th><th class="num">镜头</th>
<th class="num">时长</th><th>画幅</th><th class="num">代</th><th></th></tr></thead>
<tbody></tbody></table>
<div class="mono">源片视频、报告与 spec 由服务端从已完成任务取；谱系随新片报告落盘。
跨片素材需画幅/帧率一致。</div>
</section>

<section><h2>04 / 任务</h2>
<table><thead><tr><th>ID</th><th>状态</th><th>镜头</th>
<th class="num">验收</th><th>创建</th><th></th></tr></thead>
<tbody id="jobs"></tbody></table></section>

<section class="hidden" id="detail_sec"><h2>05 / 产物</h2>
<div id="detail"></div></section>

<footer>本地单进程 · 任务与产物落盘 · 界面与 CLI 复用同一编排与渲染服务</footer>
</div><script>
var CAP={},JOBS=[],CUR=null,TIMER=null,SEL=[],ASSETS=[];
function $(x){return document.getElementById(x)}
function esc(s){return String(s==null?'':s).replace(/[&<>"]/g,function(c){
return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]})}
function msg(t,bad){var e=$('msg');e.className='msg '+(bad?'bad':'ok');e.textContent=t}
function api(p,opt){return fetch(p,opt).then(function(r){
if(!r.ok)throw new Error('HTTP '+r.status);return r.json()})}
function loadCap(){return api('/api/capabilities').then(function(d){
CAP=d;$('cap').textContent='v'+d.version+' · '+Object.keys(d.recipes).length+
' 配方 / '+Object.keys(d.aspects).length+' 画幅 / '+d.quality_checks+' 项验收';
[['recipe',d.recipes],['aspect',d.aspects],['theme',d.themes||[]],
 ['voice_backend',d.voice_backends||[]],['voice_id',d.voices||[]],
 ['voice_style',d.voice_styles||[]]].forEach(function(p){
var el=$(p[0]);el.innerHTML='';var v=p[1];
var keys=Array.isArray(v)?v:Object.keys(v);
keys.forEach(function(k){var o=document.createElement('option');o.value=k;
o.textContent=Array.isArray(v)?k:(v[k]&&v[k].length<34?v[k]:k);el.appendChild(o)})})})}
function loadAssets(){return api('/api/assets').then(function(d){
ASSETS=d.assets||[];var tb=document.querySelector('#assets tbody');tb.innerHTML='';
if(!ASSETS.length){tb.innerHTML='<tr><td colspan="7">暂无可用成片，先提交一支任务</td></tr>'}
ASSETS.forEach(function(a){var tr=document.createElement('tr');
tr.innerHTML='<td class="mono">'+esc(a.id)+'</td><td>'+esc(a.title)+
'</td><td class="num">'+esc(a.scenes)+'</td><td class="num">'+
esc(a.duration_sec==null?'—':a.duration_sec)+'</td><td>'+
esc(a.resolution)+' @'+esc(a.fps)+'</td><td class="num">'+esc(a.generation)+
'</td><td><a href="#" data-aid="'+esc(a.id)+'">＋加入</a></td>';tb.appendChild(tr)});
tb.querySelectorAll('a').forEach(function(a){a.onclick=function(ev){
ev.preventDefault();addSel(a.dataset.aid)}});
renderSel()})}
function addSel(id){if(SEL.indexOf(id)>=0)return;
if(SEL.length>=4){msg('最多选 4 支跨片素材',true);return}
SEL.push(id);renderSel();msg('已加入 '+id+'（共 '+SEL.length+' 支）',false)}
function renderSel(){var e=$('asset_sel');e.textContent='已选跨片素材 '+SEL.length+
' / 4：'+(SEL.length?SEL.join(' → '):'—');
if(SEL.length){e.innerHTML+=' · <a href="#" onclick="SEL=[];renderSel();return false">清空</a>'}}
function loadJobs(){return api('/api/jobs').then(function(d){
JOBS=d.jobs;var tb=$('jobs');tb.innerHTML='';
JOBS.forEach(function(j){var tr=document.createElement('tr');
var st=j.state,cls=st==='COMPLETED'?'ok':(st==='FAILED'||st==='CANCELED'?'bad':'wait');
var v=j.result&&j.result.verify?j.result.verify.passed+'/'+j.result.verify.total:'—';
tr.innerHTML='<td class="mono">'+esc(j.id)+'</td><td class="'+cls+'">'+esc(st)+
'</td><td class="num">'+esc(j.plan?j.plan.scenes:'—')+'</td><td class="num">'+
esc(v)+'</td><td class="mono">'+esc(j.created_at.slice(11))+
'</td><td><a href="#" data-id="'+esc(j.id)+'">查看</a></td>';tb.appendChild(tr)});
tb.querySelectorAll('a').forEach(function(a){a.onclick=function(ev){
ev.preventDefault();openJob(a.dataset.id)}});
if(CUR){var f=JOBS.find(function(j){return j.id===CUR});
if(f&&!['QUEUED','PLANNING','RENDERING','CREATED'].includes(f.state)){stopPoll()}}})}
function openJob(id){CUR=id;$('detail_sec').className='';
api('/api/jobs/'+id).then(function(j){var d=$('detail');
var html='<div class="mono">'+esc(j.id)+' · '+esc(j.state)+'</div>';
if(j.plan)html+='<p>配方 '+esc(j.plan.recipe)+' / '+j.plan.scenes+' 镜头 / '+
j.plan.planned_duration_sec+'s</p>';
if(j.remix)html+='<p>重混自 '+esc((j.remix.source_jobs||[j.remix.source_job]).join(' + '))+
(j.remix.sources>1?'（'+j.remix.sources+' 支素材）':'')+' · 第 '+
j.remix.generation+' 代 / '+j.remix.origins+' 条来源 · sha '+
esc(j.remix.spec_sha256)+' · <a href="/api/jobs/'+id+
'/remix-manifest">清单</a> · <a href="/api/jobs/'+id+
'/remix-audit">审计</a> · <a href="/api/jobs/'+id+'/lineage">谱系</a></p>';
if(j.preflight)html+='<p>预检 '+esc(j.preflight.verdict)+' ('+
j.preflight.passed+'/'+j.preflight.total+')'+
(j.preflight.predicted.length?' · 预测验收失败 '+esc(j.preflight.predicted.join(',')):'')+'</p>';
if(j.fixes&&j.fixes.length)html+='<div class="msg">修复建议：<br>'+
j.fixes.map(function(x){return '· '+esc(x)}).join('<br>')+'</div>';
if(j.autofix_report)html+='<p class="mono">自动修复 '+
j.autofix_report.changes+' 处改动 / '+
(j.autofix_report.resolved?'已解决':'仍有 '+j.autofix_report.errors_left.length+' 项未解决')+'</p>';
if(j.voice)html+='<p>语音 '+esc(j.voice.backend)+' / '+esc(j.voice.voice_id)+
' / '+esc(j.voice.style)+(j.voice.require_natural?' · 要求真人级':'')+'</p>'+
'<p>'+j.voice.segments+' 句配音清单 / 累计可用朗读 '+
j.voice.total_target_speech_sec+'s · <a href="/api/jobs/'+id+
'/voice-plan">清单 JSON</a> · <a href="/api/jobs/'+id+
'/voice-plan-md">清单 MD</a>'+
(j.voice.doctor?' · 体检 '+esc(j.voice.doctor.verdict)+' ('+
j.voice.doctor.passed+'/'+j.voice.doctor.total+')':'')+'</p>';
if(j.voice&&j.voice.doctor&&j.voice.doctor.failed.length)
 html+='<div class="msg">音轨体检失败：'+esc(j.voice.doctor.failed.join('、'))+
 '<br>'+esc(j.voice.doctor.hint)+'</div>';
if(j.result&&j.result.verify){var vv=j.result.verify;
html+='<p class="'+(vv.verdict==='PASS'?'ok':'bad')+'">验收 '+
esc(vv.verdict)+' '+vv.passed+'/'+vv.total+' · 门禁 '+
esc((j.result.gate||{}).verdict)+
(vv.verdict!=='PASS'?' · <a href="/api/jobs/'+id+'/verify">查看失败项</a>':'')+'</p>'}
if(j.error)html+='<p class="bad">'+esc(j.error)+'</p>';
if(j.state==='BLOCKED')html+='<p><a href="/api/jobs/'+id+
'/preflight">预检报告</a>'+
(j.autofix_report?' · <a href="/api/jobs/'+id+'/autofix">修复审计</a>':'')+
(j.voice&&j.voice.doctor?' · <a href="/api/jobs/'+id+'/voice-doctor">音轨体检</a>':'')+'</p>';
if(j.state==='COMPLETED'&&j.result&&!j.result.plan_only){
html+='<video controls src="/api/jobs/'+id+'/preview"></video>'+
'<p><a href="/api/jobs/'+id+'/download">下载成品包</a> · '+
'<a href="/api/jobs/'+id+'/verify">验收报告</a> · '+
'<a href="#" onclick="remixFrom(\\''+id+'\\');return false">以此片改一版</a></p>'}
html+='<table><thead><tr><th>时间</th><th>状态</th><th>事件</th></tr></thead><tbody>';
(j.events||[]).forEach(function(e){html+='<tr><td class="mono">'+esc(e.at.slice(11))+
'</td><td class="mono">'+esc(e.state)+'</td><td>'+esc(e.detail)+'</td></tr>'});
html+='</tbody></table>';d.innerHTML=html})}
function remixFrom(id){$('remix_from').value=id;
$('title').value='改一版';$('remix_pick').value='';$('remix_repeat').value=1;
window.scrollTo(0,0);msg('已填入源任务 '+id+'，改标题或挑镜头后提交',false)}
function stopPoll(){if(TIMER){clearInterval(TIMER);TIMER=null}}
function submit(){if(SEL.length&&$('remix_from').value.trim()){
$('remix_from').value='';msg('已选跨片素材，忽略单源输入',false)}
$('submit').disabled=true;msg('提交中…');
var body={title:$('title').value,points:$('points').value,recipe:$('recipe').value,
aspect:$('aspect').value,theme:$('theme').value,duration:+$('duration').value,
tone:$('tone').value,plan_only:$('plan_only').value==='1',
autofix:$('autofix').value==='1',
voice_backend:$('voice_backend').value,voice_id:$('voice_id').value,
voice_style:$('voice_style').value,
require_natural_voice:$('require_natural_voice').value==='1',
voice_segments_dir:$('voice_segments_dir').value.trim()||null,
voice_track:$('voice_track').value.trim()||null,
remix_from:$('remix_from').value.trim()||null,
remix_pick:$('remix_pick').value.trim()||null,
remix_sources:SEL.slice(),
remix_repeat:+$('remix_repeat').value||1};
api('/api/jobs',{method:'POST',headers:{'Content-Type':'application/json'},
body:JSON.stringify(body)}).then(function(j){msg('任务 '+j.id+' 已创建',false);
CUR=j.id;loadJobs();openJob(j.id);
if(!TIMER)TIMER=setInterval(function(){loadJobs();if(CUR)openJob(CUR)},2000)
}).catch(function(e){msg('提交失败：'+e.message,true)}).then(function(){
$('submit').disabled=false})}
$('submit').onclick=submit;$('refresh').onclick=function(){loadJobs();if(CUR)openJob(CUR)};
loadCap().catch(function(e){msg('能力清单加载失败：'+e.message,true)}).then(function(){
return Promise.all([loadJobs(),loadAssets()])});
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    store: JobStore = None  # type: ignore[assignment]
    server_version = "code2video-mvp"

    def log_message(self, fmt, *args):
        pass  # 静默，避免污染 stdout

    def _json(self, obj, code=200):
        b = json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(b)

    def _file(self, path: str, ctype: str, *, download: str = "",
              range_on: bool = False):
        if not os.path.isfile(path):
            return self._json({"error": "文件不存在"}, 404)
        size = os.path.getsize(path)
        start, end, code = 0, size - 1, 200
        rng = self.headers.get("Range")
        if range_on and rng:
            m = re.match(r"bytes=(\d*)-(\d*)", rng)
            if m:
                if m.group(1):
                    start = int(m.group(1))
                if m.group(2):
                    end = min(int(m.group(2)), size - 1)
                if start > end or start >= size:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.end_headers()
                    return
                code = 206
        length = end - start + 1
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes" if range_on else "none")
        if code == 206:
            self.send_header("Content-Range",
                             f"bytes {start}-{end}/{size}")
        if download:
            self.send_header("Content-Disposition",
                             'attachment; filename="' + download + '"')
        self.end_headers()
        with open(path, "rb") as f:
            f.seek(start)
            left = length
            while left > 0:
                chunk = f.read(min(65536, left))
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    return
                left -= len(chunk)

    def _body(self) -> dict:
        try:
            n = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(n) or b"{}")
        except (ValueError, OSError):
            return {}

    def do_GET(self):
        u = urlparse(self.path)
        p, q = u.path, u.query
        s = self.store
        if p in ("/", "/index.html"):
            b = ui_html().encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
            return
        if p == "/api/health":
            return self._json({"format": FORMAT, "verdict": "PASS",
                               "jobs": len(s.list()),
                               "worker": bool(s._worker and s._worker.is_alive()),
                               "queued": len(s._queue)})
        if p == "/api/assets":
            return self._json({"format": FORMAT + ".assets/1",
                               "max_sources": MAX_REMIX_SOURCES,
                               "assets": s.assets()})
        if p == "/api/capabilities":
            return self._json(capabilities())
        if p == "/api/jobs":
            return self._json({"format": FORMAT, "jobs": s.list()})
        m = re.match(r"^/api/jobs/([0-9a-f]{12})$", p)
        if m:
            j = s.get(m.group(1))
            return self._json(j) if j else self._json({"error": "任务不存在"}, 404)
        m = re.match(r"^/api/jobs/([0-9a-f]{12})/(events|verify|preview|download|spec|preflight|autofix|voice-plan|voice-plan-md|voice-doctor|remix-manifest|remix-audit|lineage)$", p)
        if m:
            jid, act = m.group(1), m.group(2)
            j = s.get(jid)
            if not j:
                return self._json({"error": "任务不存在"}, 404)
            a = j.get("artifacts") or {}
            if act == "events":
                return self._json({"format": FORMAT, "id": jid,
                                   "state": j["state"],
                                   "events": j.get("events", [])})
            if act == "spec":
                return self._file(a.get("spec", ""), "application/json")
            if act == "verify":
                return self._file(a.get("verify", ""), "application/json")
            if act == "preflight":
                return self._file(a.get("preflight", ""), "application/json")
            if act == "autofix":
                return self._file(a.get("autofix", ""), "application/json")
            if act == "voice-plan":
                return self._file(a.get("voice_plan", ""), "application/json")
            if act == "voice-plan-md":
                return self._file(a.get("voice_plan_md", ""),
                                  "text/markdown; charset=utf-8")
            if act == "voice-doctor":
                return self._file(a.get("voice_doctor", ""), "application/json")
            if act == "remix-manifest":
                return self._file(a.get("remix_manifest", ""), "application/json")
            if act == "remix-audit":
                return self._file(a.get("remix_audit", ""), "application/json")
            if act == "lineage":
                return self._file(a.get("lineage", ""), "application/json")
            if act == "preview":
                return self._file(a.get("video", ""), "video/mp4", range_on=True)
            if act == "download":
                return self._file(a.get("package", ""), "application/zip",
                                  download=os.path.basename(a.get("package", "")
                                                            or "delivery.zip"))
        return self._json({"error": "未知路径 " + p}, 404)

    def do_POST(self):
        u = urlparse(self.path)
        if u.path != "/api/jobs":
            return self._json({"error": "未知路径"}, 404)
        req, err = validate_request(self._body())
        if err:
            return self._json({"error": err}, 400)
        try:
            j = self.store.create(req)
        except ValueError as e:
            return self._json({"error": str(e)}, 400)
        return self._json(j, 201)

    def do_DELETE(self):
        m = re.match(r"^/api/jobs/([0-9a-f]{12})$", urlparse(self.path).path)
        if not m:
            return self._json({"error": "未知路径"}, 404)
        j = self.store.cancel(m.group(1))
        if not j:
            return self._json({"error": "任务不存在"}, 404)
        if j.get("cancel_rejected"):
            return self._json({"error": j["cancel_rejected"],
                               "job": j}, 409)
        return self._json(j)


def serve(host: str = "127.0.0.1", port: int = 8765, data_dir: str | None = None,
          *, render: bool = True) -> tuple[ThreadingHTTPServer, JobStore]:
    d = data_dir or os.path.join(_root(), "mvp_data")
    store = JobStore(d)
    store.start_worker(render=render)
    Handler.store = store
    srv = ThreadingHTTPServer((host, port), Handler)
    srv.daemon_threads = True
    return srv, store


def selftest_mvp(data_dir: str | None = None) -> dict:
    """无网络、无渲染的 MVP 自检：状态机、白名单、幂等、恢复、UI 契约。"""
    import tempfile
    d = data_dir or tempfile.mkdtemp(prefix=".c2v_mvp_")
    checks = []

    def ck(name, ok, detail=""):
        checks.append({"check": name, "pass": bool(ok), "detail": str(detail)})

    cap = capabilities()
    ck("能力清单取自引擎真值", cap["quality_checks"] > 0
       and len(cap["recipes"]) == 8 and len(cap["aspects"]) == 5)
    for tag, r, want in (
            ("缺标题", {"points": ["a"]}, False),
            ("非法配方", {"title": "t", "points": ["a"], "recipe": "x"}, False),
            ("非法画幅", {"title": "t", "points": ["a"], "aspect": "3:2"}, False),
            ("时长越界", {"title": "t", "points": ["a"], "duration": 500}, False),
            ("要点为文本", {"title": "t", "points": "甲\n乙"}, True),
            ("合法", {"title": "t", "points": ["a"]}, True)):
        _, err = validate_request(r)
        ck("接入校验 " + tag, bool(err) != want, err or "通过")
    req = {"title": "测试", "points": ["活跃用户增长 12%", "推理成本下降 40%"],
           "recipe": "tutorial", "aspect": "16:9", "theme": "midnight",
           "duration": 20,
           "tone": "简洁", "plan_only": True, "engine": "code2video"}
    s = JobStore(d)
    j = s.create(req)
    ck("任务创建与幂等", j["state"] == "CREATED" and j["id"] == s.create(req)["id"],
       j["id"])
    ck("事件日志", len(j["events"]) == 1 and j["events"][0]["state"] == "CREATED")
    s._run(j, render=False)
    done = s.get(j["id"])
    ck("规划完成且未渲染", done["state"] == "COMPLETED"
       and done["result"]["plan_only"] is True and done["plan"]["scenes"] > 0,
       f"{done['plan']['scenes']} 镜头")
    ck("状态迁移单调", [e["state"] for e in done["events"]] ==
       ["CREATED", "PLANNING", "PLANNING", "PREFLIGHT", "PREFLIGHT",
        "VOICE", "VOICE", "COMPLETED"],
       str([e["state"] for e in done["events"]]))
    ck("spec 落盘", os.path.isfile(done["artifacts"]["spec"]))
    ck("预检报告落盘且放行", os.path.isfile(done["artifacts"]["preflight"])
       and done["preflight"]["verdict"] == "PASS"
       and done["preflight"]["predicted"] == [])
    ck("配音清单落盘", os.path.isfile(done["artifacts"]["voice_plan"])
       and os.path.isfile(done["artifacts"]["voice_plan_md"])
       and done["voice"]["segments"] > 0
       and done["voice"]["total_target_speech_sec"] > 0,
       f"{done['voice']['segments']} 句")
    ck("语音默认不写绝对路径进 spec", "voice_segments_dir" not in open(
        done["artifacts"]["spec"], encoding="utf-8").read())
    # 接入层语音白名单负例
    for tag, bad in (
            ("非法后端", {"voice_backend": "bogus"}),
            ("非法音色", {"voice_id": "zh-CN-FakeNeural"}),
            ("非法风格", {"voice_style": "screaming"}),
            ("segments 缺目录", {"voice_backend": "segments"}),
            ("external 缺音轨", {"voice_backend": "external"}),
            ("目录不存在", {"voice_segments_dir": "/tmp/.c2v_no_such_dir_xyz"})):
        _, err = validate_request(dict(req, **bad))
        ck("接入校验 " + tag, bool(err), err or "通过")
    # VOICE 阶段：音轨体检缺段必须拦下且不渲染
    empty = os.path.join(d, "empty_segments")
    os.makedirs(empty, exist_ok=True)
    vr = dict(req, title="音轨体检测试", plan_only=False,
              voice_backend="segments", voice_segments_dir=empty)
    jv = s.create(vr)
    s._run(jv, render=True)
    v = s.get(jv["id"])
    ck("音轨体检拦下且不渲染", v["state"] == "BLOCKED"
       and "RENDERING" not in [e["state"] for e in v["events"]]
       and v["voice"]["doctor"]["verdict"] == "FAIL"
       and len(v["voice"]["doctor"]["failed"]) > 0,
       ", ".join(v["voice"]["doctor"]["failed"]))
    ck("体检报告与配音清单可读",
       os.path.isfile(v["artifacts"]["voice_doctor"])
       and os.path.isfile(v["artifacts"]["voice_plan"]))
    # 硬开关 + 空音轨目录：doctor 先给出更具体、可执行的拦下原因
    nr = dict(vr, title="空目录硬开关测试", require_natural_voice=True)
    jn = s.create(nr)
    s._run(jn, render=True)
    n = s.get(jn["id"])
    ck("空音轨目录硬开关", n["state"] == "BLOCKED"
       and "RENDERING" not in [e["state"] for e in n["events"]]
       and "音轨体检未通过" in n["error"], n["error"][:90])
    # 无音源时 probe 门禁：固定 neural_ready=False，验证分支与提示不依赖环境
    import code2video.voice as _v
    orig = _v.probe_backends

    def _no_neural(cfg):
        d = orig(cfg)
        d["neural_ready"] = False
        return d

    _v.probe_backends = _no_neural
    try:
        pr = dict(req, title="真人级硬开关测试", require_natural_voice=True,
                  plan_only=False)
        jp = s.create(pr)
        s._run(jp, render=True)
        pj = s.get(jp["id"])
        ck("真人音源前置门禁", pj["state"] == "BLOCKED"
           and "RENDERING" not in [e["state"] for e in pj["events"]]
           and "真人级音源" in pj["error"]
           and pj["voice"]["probe"].get("neural_ready") is False,
           pj["error"][:90])
    finally:
        _v.probe_backends = orig
    # 负例：长文案必须在出片前被拦，给出建议，且不进入 RENDERING
    bad_req = dict(req, title="预检拦下测试", plan_only=False,
                   points=["这是一段非常非常长的产品更新说明文字用来测试字幕折行"
                           "与旁白时长是否会在预检阶段被正确拦截并给出可执行的"
                           "修复建议与预测失败项"])
    jb = s.create(bad_req)
    s._run(jb, render=True)
    b = s.get(jb["id"])
    ck("预检拦下且不渲染", b["state"] == "BLOCKED"
       and "RENDERING" not in [e["state"] for e in b["events"]]
       and not (b.get("artifacts") or {}).get("video"))
    ck("给出可执行修复建议", len(b["fixes"]) > 0
       and len(b["preflight"]["predicted"]) > 0
       and "预检未通过" in b["error"],
       "; ".join(b["preflight"]["predicted"]))
    ck("拦下时预检报告可读", os.path.isfile(b["artifacts"]["preflight"]))
    # 开 autofix：审计落盘、不静默降级
    ar = dict(bad_req, title="自动修复测试", autofix=True)
    ja = s.create(ar)
    s._run(ja, render=True)
    a = s.get(ja["id"])
    ck("autofix 审计落盘", os.path.isfile(
        (a.get("artifacts") or {}).get("autofix", ""))
       and isinstance(a.get("autofix_report"), dict))
    ck("不静默降级", a["state"] == "BLOCKED"
       and a["autofix_report"]["resolved"] is False
       and len(a["autofix_report"]["errors_left"]) > 0
       and "RENDERING" not in [e["state"] for e in a["events"]],
       f"changes={a['autofix_report']['changes']} / "
       f"errors_left={a['autofix_report']['errors_left']}")
    j2 = s.create(dict(req, title="另一支"))
    ck("取消", s.cancel(j2["id"])["state"] == "CANCELED")
    ck("取消后幂等", s.cancel(j2["id"])["state"] == "CANCELED")
    # 崩溃恢复：把任务改回 RENDERING 再新建 JobStore
    done["state"] = "RENDERING"
    s._write(done)
    s2 = JobStore(d)
    ck("中断任务恢复为 FAILED", s2.get(j["id"])["state"] == "FAILED")
    page = ui_html()
    ck("UI 离线自洽", "<!doctype html>" in page and "https://" not in page
       and "<script" in page and "/api/jobs" in page
       and 'id="autofix"' in page and 'id="voice_backend"' in page
       and 'id="require_natural_voice"' in page
       and "/voice-plan" in page, f"{len(page.encode())} 字节")
    ck("无绝对路径泄漏", "/data/workspace" not in page)
    # --- 从已有成片改一版：源任务门禁、镜头白名单、谱系落盘 ---
    _, err = validate_request(dict(req, remix_from="XYZ"))
    ck("接入校验 非法源任务 id", bool(err), err or "通过")
    try:
        s.create(dict(req, remix_from="b" * 12))
        ck("接入校验 源任务不存在", False, "未拒绝")
    except ValueError as e:
        ck("接入校验 源任务不存在", True, str(e)[:60])
    root = _root()
    video = os.path.join(root, "output", "demo_code.mp4")
    report = os.path.join(root, "output", "demo_code_report.json")
    src_id = "a" * 12
    src = {"format": FORMAT, "id": src_id, "state": "COMPLETED",
           "created_at": _now(), "updated_at": _now(), "request": {},
           "events": [], "plan": None, "result": {}, "error": "",
           "artifacts": {"video": video, "report": report, "spec": video}}
    s._write(src)
    # 素材库索引会 json.load(spec)，造一份真实 JSON 而非把 .mp4 当 spec
    probe_spec = os.path.join(d, "source_spec.json")
    with open(probe_spec, "w", encoding="utf-8") as f:
        json.dump({"meta": {}, "sources": {}, "scenes": []}, f)
    src["artifacts"]["spec"] = probe_spec
    s._write(src)
    from .reverse import spec_from_report
    rspec = spec_from_report(json.load(open(report, encoding="utf-8")))
    ids = [str(x["id"]) for x in rspec["scenes"]]
    try:
        s.create(dict(req, remix_from=src_id, remix_pick="not_a_scene"))
        ck("接入校验 非法镜头 id", False, "未拒绝")
    except ValueError as e:
        ck("接入校验 非法镜头 id", True, str(e)[:60])
    rr, err = validate_request(dict(req, title="改一版自检", remix_from=src_id))
    ck("重混请求合法", not err and rr["remix_from"] == src_id, err)
    jr = s.create(rr)
    s._run(jr, render=False)
    ro = s.get(jr["id"])
    ck("重混链路完成", ro["state"] == "COMPLETED"
       and ro["plan"]["recipe"] == "remix"
       and ro["remix"]["source_job"] == src_id
       and ro["remix"]["generation"] == 2,
       f"{ro['state']} / 第 {ro.get('remix', {}).get('generation')} 代")
    ck("重混产物四种落盘", all(os.path.isfile(
        (ro.get("artifacts") or {}).get(k, "")) for k in
        ("spec", "remix_manifest", "remix_audit", "lineage")))
    from .provenance import verify_provenance
    prov = json.load(open(ro["artifacts"]["lineage"], encoding="utf-8"))
    ck("谱系自洽且锚定 spec", verify_provenance(prov)[0]
       and prov["spec_sha256"] == ro["remix"]["spec_sha256"]
       and prov["scenes"] == ro["remix"]["origins"],
       f"{prov['generation']} 代 / {prov['scenes']} 来源")
    mf = json.load(open(ro["artifacts"]["remix_manifest"], encoding="utf-8"))
    ck("清单由服务端生成且不含用户输入路径",
       mf["clips"][0]["video"] == video and mf["clips"][0]["report"] == report)
    ck("UI 改一版入口", 'id="remix_from"' in page
       and "function remixFrom" in page and "/lineage" in page)
    # --- 素材库索引 / 跨片重混 / 取消语义 ---
    # 与 demo_code 同画幅/帧率，跨片 remix 才允许组合
    v2 = os.path.join(root, "output", "demo_changelog.mp4")
    r2 = os.path.join(root, "output", "demo_changelog_report.json")
    src2_id = "c" * 12
    probe_spec2 = os.path.join(d, "source_spec2.json")
    with open(probe_spec2, "w", encoding="utf-8") as f:
        json.dump({"meta": {}, "sources": {}, "scenes": []}, f)
    src2 = dict(src, id=src2_id, artifacts={"video": v2, "report": r2,
                                            "spec": probe_spec2})
    s._write(src2)
    assets = s.assets()
    ck("素材库索引脱敏且含两支", len(assets) == 2
       and all("video" not in a and "report" not in a and "spec" not in a
               for a in assets)
       and {"id", "title", "scenes", "resolution", "fps", "generation"} <=
           set(assets[0]),
       f"{len(assets)} 支 / 字段 {sorted(assets[0])[:6]}")
    for tag, bad in (
            ("源数超限", {"remix_sources": [src_id, src2_id, "1"*12,
                                        "2"*12, "3"*12]}),
            ("源重复", {"remix_sources": [src_id, src_id]}),
            ("源非法 id", {"remix_sources": ["XYZ"]}),
            ("单源不在多源内", {"remix_from": "d"*12,
                           "remix_sources": [src_id, src2_id]}),
            ("picks 无源", {"remix_picks": {src_id: "s00"}})):
        _, err = validate_request(dict(req, **bad))
        ck("接入校验 " + tag, bool(err), err or "通过")
    try:
        s.create(dict(req, remix_sources=[src_id, src2_id],
                      remix_picks={src_id: "not_a_scene"}))
        ck("接入校验 多源非法镜头", False, "未拒绝")
    except ValueError as e:
        ck("接入校验 多源非法镜头", True, str(e)[:60])
    mr, err = validate_request(dict(req, title="跨片重混自检",
                                   remix_sources=[src_id, src2_id]))
    ck("多源请求合法", not err and len(mr["remix_sources"]) == 2, err)
    jm = s.create(mr)
    s._run(jm, render=False)
    mo = s.get(jm["id"])
    ck("跨片重混完成", mo["state"] == "COMPLETED"
       and mo["remix"]["sources"] == 2
       and mo["remix"]["source_jobs"] == [src_id, src2_id]
       and mo["remix"]["generation"] == 2,
       f"{mo['state']} / {mo.get('remix', {}).get('sources')} 支 / "
       f"第 {mo.get('remix', {}).get('generation')} 代")
    mm = json.load(open(mo["artifacts"]["remix_manifest"], encoding="utf-8"))
    ck("多源清单由服务端生成", len(mm["clips"]) == 2
       and mm["clips"][0]["video"] == video
       and mm["clips"][1]["video"] == v2
       and all("report" in c for c in mm["clips"]))
    from .provenance import verify_provenance
    mp_ = json.load(open(mo["artifacts"]["lineage"], encoding="utf-8"))
    ck("多源谱系自洽", verify_provenance(mp_)[0]
       and len(mp_.get("clips") or []) == 2
       and mp_["scenes"] == mo["remix"]["origins"],
       f"{mp_['generation']} 代 / {mp_['scenes']} 来源")
    # 取消语义：排队中可取消，渲染中明确拒绝
    qj = s.create(dict(req, title="排队取消自检"))
    qo = s.cancel(qj["id"])
    ck("排队任务可取消", qo["state"] == "CANCELED", qo["state"])
    rj = s.create(dict(req, title="渲染中取消自检"))
    s._event(rj, "RENDERING", "自检占位")
    s._write(rj)
    ro = s.cancel(rj["id"])
    ck("渲染中取消明确拒绝", ro["state"] == "RENDERING"
       and "取消" in ro["cancel_rejected"]
       and "收到取消请求" in ro["events"][-1]["detail"],
       ro.get("cancel_rejected", "")[:70])
    # 画幅不一致：由 remix 自身拒绝，产品层给出可执行原因而不是静默拼片
    mismatch = os.path.join(root, "output", "release.mp4")
    mismatch_rep = os.path.join(root, "output", "release_report.json")
    src3_id = "e" * 12
    ps3 = os.path.join(d, "source_spec3.json")
    with open(ps3, "w", encoding="utf-8") as f:
        json.dump({"meta": {}, "sources": {}, "scenes": []}, f)
    s._write(dict(src, id=src3_id,
                  artifacts={"video": mismatch, "report": mismatch_rep,
                             "spec": ps3}))
    ux, err = validate_request(dict(req, title="画幅不一致自检",
                                   remix_sources=[src_id, src3_id]))
    ju = s.create(ux)
    s._run(ju, render=False)
    uo = s.get(ju["id"])
    ck("画幅不一致被拦且给原因", uo["state"] == "FAILED"
       and "画幅" in uo["error"]
       and "RENDERING" not in [e["state"] for e in uo["events"]],
       uo["error"][:90])
    ck("UI 素材库入口", 'id="assets"' in page
       and "function loadAssets" in page
       and "api('/api/assets')" in page
       and 'id="asset_sel"' in page)
    # 回归：内联 JS 的嵌套引号曾把整页脚本写成语法错误（能力栏/任务表全空）
    js = page.split("<script>")[1].split("</script>")[0]
    ck("内联 JS 无嵌套引号破损",
       r"remixFrom(\''+id+'\')" in js
       and "remixFrom(''+id+'')" not in js
       and js.count("(") == js.count(")"),
       f"括号 {js.count('(')}/{js.count(')')}")
    ck("内联 JS 无选择器误用",
       "$('#" not in js and "$(\"#" not in js
       and "document.querySelector('#assets tbody')" in js)
    passed = sum(1 for c in checks if c["pass"])
    return {"format": FORMAT, "verdict": "PASS" if passed == len(checks) else "FAIL",
            "passed": passed, "total": len(checks), "checks": checks}
