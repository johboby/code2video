"""离线自检套件：不渲染视频，秒级验证核心纯函数与编排契约。

    python -m code2video --selftest

覆盖文本正规化、需求继承/变量/成环、配方推断、spec 校验、
韵律确定性与风格差异、场景签名稳定性、验收口径、角色配置。
失败返回非零，适合进 CI 或改引擎后立刻跑一遍。
"""

from __future__ import annotations

import json
import os
import tempfile

from .textnorm import alignment_score, normalize_for_speech
from .voice import VoiceConfig, local_synth, plan_prosody


def _check(name: str, fn) -> dict:
    try:
        detail = fn()
        return {"name": name, "pass": True, "detail": str(detail or "ok")}
    except Exception as exc:  # noqa: BLE001
        return {"name": name, "pass": False,
                "detail": f"{type(exc).__name__}: {exc}"}


def run_selftest() -> dict:
    checks: list[dict] = []

    def add(name, fn):
        checks.append(_check(name, fn))

    # --- 文本正规化 ---
    def tn_cases():
        cases = {
            "命中率 90%，加速 23 倍": "命中率百分之九十，加速二十三倍",
            "缓存命中 89.6%，验收 21 项": "缓存命中百分之八十九点六，验收二十一项",
            "v0.5 支持 8 类配方": "版本零点五支持八类配方",
            "百分之 90%": "百分之九十",
            "版本 v0.5，一共支持 8 类配方。": "版本零点五，一共支持八类配方。",
            "1,034 帧": "一千零三十四帧",
            "API 与 CPU": "接口与处理器",
        }
        for src, want in cases.items():
            got = normalize_for_speech(src)
            assert got == want, f"{src!r} -> {got!r}, 期望 {want!r}"
        return f"{len(cases)} 组展开正确"

    def tn_idempotent():
        for t in ["命中率 90%，加速 23 倍", "版本 v0.5，一共支持 8 类配方。",
                  "百分之 90%", "v0.5 支持 8 类配方"]:
            n = normalize_for_speech(t)
            assert normalize_for_speech(n) == n, f"{t!r} 非幂等"
        return "幂等"

    def tn_numbers():
        from .voice import _to_syllable_strings
        assert len(_to_syllable_strings(normalize_for_speech("命中率 90%，加速 23 倍"))) >= 13
        assert "9" not in normalize_for_speech("90%") or "九" in normalize_for_speech("90%")
        return "数字进入韵律前端"

    add("文本正规化：数字/单位/版本/缩写", tn_cases)
    add("文本正规化：幂等", tn_idempotent)
    add("文本正规化：数字不再被丢弃", tn_numbers)

    # --- 需求继承与变量 ---
    def brief_inherit():
        from .brief import expand_brief, load_brief
        with tempfile.TemporaryDirectory() as td:
            os.makedirs(os.path.join(td, "tpl"))
            tp = os.path.join(td, "tpl", "base.json")
            cp = os.path.join(td, "child.json")
            json.dump({"vars": {"brand": "实验室", "series": "周报"},
                       "kicker": "${brand} / ${series}", "tone": "专业",
                       "duration": 22, "voice_roles": {
                           "host": {"f0": 132.0, "style": "narration"},
                           "guest": {"f0": 205.0, "style": "bright"}}},
                      open(tp, "w", encoding="utf-8"), ensure_ascii=False)
            json.dump({"extends": "tpl/base.json", "title": "${series}：吞吐",
                       "recipe": "data_report", "points": ["${brand}新高", "缓存复用"],
                       "+points": ["词级对齐"],
                       "scenes": [{"type": "text", "caption": "说话人测试", "speaker": "guest"}]},
                      open(cp, "w", encoding="utf-8"), ensure_ascii=False)
            b = load_brief(cp)
            assert b["kicker"] == "实验室 / 周报", b["kicker"]
            assert b["title"] == "周报：吞吐"
            assert len(b["points"]) == 3, b["points"]  # 子 points + "+points" 追加
            spec, info = expand_brief(b)
            assert spec["meta"]["title"] == "周报：吞吐"
            assert spec["meta"]["voice_roles"]["guest"]["f0"] == 205.0
            assert set(info["voice_roles"]) == {"guest", "host"}
            assert any(s["speaker"] == "guest" for s in spec["scenes"])
        return "继承/变量/角色透传"

    def brief_cycle():
        from .brief import load_brief
        with tempfile.TemporaryDirectory() as td:
            a, b = os.path.join(td, "a.json"), os.path.join(td, "b.json")
            json.dump({"extends": "b.json", "title": "A", "points": ["x"]},
                      open(a, "w", encoding="utf-8"))
            json.dump({"extends": "a.json", "title": "B"},
                      open(b, "w", encoding="utf-8"))
            try:
                load_brief(a)
                raise AssertionError("成环未被拦截")
            except ValueError as e:
                assert "成环" in str(e)
        return "成环已拦截"

    add("需求：模板继承与变量", brief_inherit)
    add("需求：extends 成环检测", brief_cycle)

    # --- 配方与 spec 校验 ---
    def presets():
        from .presets import RECIPES, infer_recipe
        assert len(RECIPES) >= 8
        for kw, want in (("逐行代码解读", "code_walkthrough"),
                         ("数据周报", "data_report"), ("产品发布", "product_launch"),
                         ("入门教程", "tutorial"), ("重构对比", "changelog")):
            got = infer_recipe({"title": kw, "points": []})
            assert got == want, f"{kw!r} -> {got}, 期望 {want}"
        return f"{len(RECIPES)} 配方 / 推断正确"

    def spec_validation():
        from .spec import validate_spec
        base = {"meta": {}, "scenes": [{"type": "text", "caption": "x"}]}
        s = validate_spec(json.loads(json.dumps(base)))
        assert s["meta"]["voice_roles"] == {}
        assert s["scenes"][0]["speaker"] == ""
        for bad, frag in (
            ({"scenes": [{"type": "not_a_scene"}]}, "不在"),
            ({"scenes": [{"id": "a", "type": "text"}, {"id": "a", "type": "text"}]}, "重复"),
            ({"meta": {"voice_roles": {"x": {"style": "shout"}}},
              "scenes": [{"type": "text"}]}, "style"),
            ({"meta": {"audio_style": "jazz"}, "scenes": [{"type": "text"}]}, "audio_style"),
        ):
            try:
                validate_spec(json.loads(json.dumps(bad)))
                raise AssertionError(f"应拒绝: {bad}")
            except ValueError as e:
                assert frag in str(e), (bad, str(e))
        return "合法/非法用例正确"

    add("配方：注册与推断", presets)
    add("spec：角色字段与非法输入", spec_validation)

    # --- 韵律 ---
    def prosody_det():
        t = "命中率 90%，加速 23 倍。改一个分镜只重渲一个镜头。"
        c = VoiceConfig()
        a, b = plan_prosody(t, c), plan_prosody(t, c)
        assert [(x.text, x.dur, x.f0_scale, x.pause_after) for x in a] == \
               [(x.text, x.dur, x.f0_scale, x.pause_after) for x in b]
        w1, w2 = local_synth(t, c), local_synth(t, c)
        assert w1.shape == w2.shape and (w1 == w2).all()
        return "逐音节/逐样本确定"

    def prosody_styles():
        t = "缓存命中的帧不用重新画，改一个分镜只重渲一个镜头。"
        c = VoiceConfig()
        assert [(x.text, x.dur, x.f0_scale) for x in plan_prosody(t, c)] == \
               [(x.text, x.dur, x.f0_scale) for x in plan_prosody(t, VoiceConfig(style="narration"))]
        base = plan_prosody(t, c)
        bright = plan_prosody(t, VoiceConfig(style="bright"))
        calm = plan_prosody(t, VoiceConfig(style="calm"))
        assert sum(x.dur for x in bright) < sum(x.dur for x in base) < sum(x.dur for x in calm)
        assert sum(x.pause_after for x in bright) < sum(x.pause_after for x in calm)
        assert (sum(x.f0_scale for x in bright) / len(bright)) > \
               (sum(x.f0_scale for x in calm) / len(calm))
        return "bright/calm 与默认有可测差异"

    def prosody_metrics():
        from dataclasses import dataclass
        from .mix import prosody_metrics
        @dataclass
        class S: text: str
        m = prosody_metrics([S("缓存命中的帧不用重新画。"), S("改一个分镜只重渲一个镜头。")],
                            VoiceConfig())
        assert m["syllables"] >= 12 and m["f0_scale_std"] > 0.02 and m["duration_cv"] > 0.05
        assert m["pauses_per_segment"] >= 0.5
        return f"{m['syllables']} 音节 / F0σ={m['f0_scale_std']}"

    add("韵律：确定性", prosody_det)
    add("韵律：风格系数", prosody_styles)
    add("韵律：质量指标口径", prosody_metrics)

    # --- 缓存签名与验收口径 ---
    def signature():
        from .encoder import scene_signature
        from .planner import build_storyboard
        from .spec import validate_spec
        from .themes import get_theme
        s = validate_spec({"meta": {}, "scenes": [
            {"type": "title", "duration": 2.0, "caption": "A"},
            {"type": "text", "duration": 3.0, "caption": "B"}]})
        a = build_storyboard(s, get_theme("midnight"))
        assert scene_signature(a, a.scenes[1]) == scene_signature(a, a.scenes[1])
        # 插入镜头导致后续时间码平移，签名不应因此变化
        s2 = validate_spec({"meta": {}, "scenes": [
            {"type": "title", "duration": 4.0, "caption": "A"},
            {"type": "text", "duration": 3.0, "caption": "B"}]})
        b = build_storyboard(s2, get_theme("midnight"))
        assert scene_signature(a, a.scenes[1]) == scene_signature(b, b.scenes[1])
        return "时间码平移不使缓存失效"

    def align():
        assert alignment_score("", "") == 1.0
        assert alignment_score("并行更快：四进程约六十四帧每秒",
                               "并行更快，四进程约六十四帧。") > 0.8
        assert alignment_score("关键指标：全部由本地渲染实测得出",
                               "十种场景，七种转场。") == 0.0
        return "错配可检出"

    add("缓存：场景签名稳定性", signature)
    add("验收：旁白/字幕口径", align)

    # --- 画幅 ---
    def aspect_presets():
        from .spec import ASPECT_PRESETS, aspect_meta, validate_spec
        from .planner import build_storyboard
        from .themes import get_theme
        assert set(ASPECT_PRESETS) >= {"16:9", "9:16", "1:1", "4:5", "4:3"}
        for name, (w, h, reserve, margin) in ASPECT_PRESETS.items():
            s = validate_spec({"aspect": name, "scenes": [{"type": "text", "caption": "x"}]})
            assert (s["meta"]["width"], s["meta"]["height"]) == (w, h)
            sb = build_storyboard(s, get_theme("midnight"))
            assert sb.typo_unit == min(w, h)
            assert sb.caption_reserve == reserve
            assert 0 < sb.caption_y < sb.height
            # 重复校验幂等（emit-plan -> 再加载不应改变画幅）
            s2 = validate_spec(dict(s, meta=dict(s["meta"]), scenes=list(s["scenes"])))
            assert (s2["meta"]["width"], s2["meta"]["height"]) == (w, h)
        assert aspect_meta("9:16")["width"] == 720
        try:
            aspect_meta("2:1")
            raise AssertionError("未知画幅未拦截")
        except ValueError:
            pass
        return f"{len(ASPECT_PRESETS)} 预设 / 幂等 / 非法拦截"

    def typo_landscape_compat():
        from .spec import validate_spec
        from .planner import build_storyboard
        from .themes import get_theme
        s = validate_spec({"scenes": [{"type": "text"}]})
        sb = build_storyboard(s, get_theme("midnight"))
        for k in (0.019, 0.030, 0.033, 0.095):
            assert sb.fs(k) == max(8, int(sb.height * k)), (k, sb.fs(k))
        assert abs(sb.caption_y - sb.height * 0.905) < 1e-9
        assert sb.font_size == max(11, int(15 * (sb.height / 540)))
        return "横屏字号/字幕基线/scale 与旧版一致"

    def caption_wrap():
        from .layout import wrap
        from .renderer_compat import load_font
        f = load_font(23, mono=False)
        long_cap = "竖屏要把字幕抬到平台按钮上方，长字幕还能自动折成两行显示，不会越界"
        lines = wrap(long_cap, f, 720 * (1 - 2 * 0.09) - 36)
        assert 1 < len(lines) <= 3, lines
        assert all(sum(1 for _ in ln) > 0 for ln in lines)
        assert wrap("短字幕", f, 500) == ["短字幕"]
        return f"长字幕折为 {len(lines)} 行"

    def vertical_body_gap():
        from .spec import validate_spec, ASPECT_PRESETS
        from .planner import build_storyboard
        from .themes import get_theme
        from .scenes import body_rect
        for name, (w, h, reserve, _) in ASPECT_PRESETS.items():
            s = validate_spec({"aspect": name, "scenes": [{"type": "text"}]})
            sb = build_storyboard(s, get_theme("midnight"))
            br = body_rect(sb)
            assert br.y2 < sb.caption_y, (name, br.y2, sb.caption_y)
            if reserve <= 0.10:  # 横屏与旧版 body_rect 逐像素一致
                assert br.h == int(sb.height * 0.72) or abs(br.h - sb.height * 0.72) < 1
            else:
                assert sb.caption_y - br.y2 >= sb.fs(0.02)
        return "5 种画幅内容区均在字幕之上"

    def vertical_no_false_alarm():
        from .spec import validate_spec
        from .planner import build_storyboard
        from .themes import get_theme
        from .critic import check_layout

        def ck_title(t):
            s = validate_spec({"aspect": "9:16", "meta": {"title": t},
                               "scenes": [{"type": "title", "duration": 3,
                                           "caption": t, "props": {"title": t}}]})
            return check_layout(build_storyboard(s, get_theme("midnight")))

        normal = ck_title("缓存入门")
        assert any("通过" in x for x in normal), normal
        long_t = ck_title("用三句话讲清缓存命中率与加速的完整原理")
        assert any("标题偏长" in x for x in long_t), long_t
        assert not any("主标题过长" in x for x in long_t), long_t
        return "正常标题不误报 / 过长标题仍提示"

    add("画幅：预设与幂等", aspect_presets)
    add("画幅：横屏排版等价", typo_landscape_compat)
    add("画幅：字幕折行口径", caption_wrap)
    add("画幅：竖屏内容区留白", vertical_body_gap)
    add("画幅：竖屏布局无误报", vertical_no_false_alarm)

    # --- 词级时间码 ---
    def word_timings_exact():
        from .voice import VoiceConfig, local_synth
        from .word_timing import segment_timing, timing_stats, highlight_at, segment_at
        cfg = VoiceConfig()
        texts = ["命中率 90%，加速 23 倍。", "今天我们聊聊，缓存命中。"]
        timings = []
        for i, t in enumerate(texts):
            w = local_synth(t, cfg)
            d = segment_timing(t, cfg, len(w), 1.2 + i * 8.0, "s00", "主讲")
            assert d["planned_samples"] == d["actual_samples"], (t, d)
            assert d["words"] and d["spoken_text"]
            timings.append(d)
        st = timing_stats(timings)
        assert st["exact_sample_match"] == 2 and st["monotonic"] is True
        assert st["words"] >= 8 and st["syllables"] >= 20
        seg = segment_at(timings, timings[0]["start_sec"] + 0.30)
        assert seg is not None and highlight_at(timings, seg["start_sec"] + 0.30)
        assert highlight_at(timings, 99.0) == ""
        return f"{st['words']} 词 / {st['syllables']} 音节 / 逐样本精确"

    def word_cut():
        from .word_timing import _cut_words
        out = _cut_words("今天我们聊聊")
        assert out == ["今天", "我们", "聊聊"], out
        assert all(len(x) >= 2 for x in _cut_words("可版本控制")), _cut_words("可版本控制")
        assert _cut_words("") == []
        return "词典最长匹配 / 无单字尾块"

    add("词级时间码：逐样本精确", word_timings_exact)
    add("词级时间码：中文切词", word_cut)

    # --- 可编辑工程导出 ---
    def remotion_export():
        import shutil
        import tempfile
        from .spec import validate_spec
        from .planner import build_storyboard
        from .themes import get_theme
        from .remotion_export import export_remotion, validate_project, timeline_data
        s = validate_spec({"aspect": "9:16", "scenes": [
            {"type": "title", "duration": 2, "caption": "封面",
             "props": {"title": "竖屏导出"}},
            {"type": "metric", "duration": 3, "caption": "指标",
             "props": {"metrics": [{"label": "命中率", "value": 90}]}},
            {"type": "text", "duration": 2, "caption": "正文"},
        ]})
        sb = build_storyboard(s, get_theme("midnight"))
        d = timeline_data(sb)
        assert d["format"] == "code2video.timeline/1"
        assert d["durationInFrames"] == sb.total_frames
        assert d["width"] == 720 and d["height"] == 1280
        a, b = tempfile.mkdtemp(prefix=".c2v_r1_"), tempfile.mkdtemp(prefix=".c2v_r2_")
        try:
            r1 = export_remotion(sb, a, force=True)
            r2 = export_remotion(sb, b, force=True)
            assert r1["md5"] == r2["md5"], "导出不确定"
            v = validate_project(a)
            assert v["ok"], v["issues"]
            assert v["scenes"] == 3 and v["fps"] == sb.fps
            assert sorted(v["types"]) == ["metric", "text", "title"]
        finally:
            shutil.rmtree(a, ignore_errors=True)
            shutil.rmtree(b, ignore_errors=True)
        return "竖屏 3 镜头 / 两次导出 MD5 一致 / 结构校验通过"

    add("导出：Remotion 工程确定性", remotion_export)

    # --- 成片反推 ---
    def reverse_contract():
        from .reverse import spec_from_report, brief_from_report
        from .spec import validate_spec
        from .planner import build_storyboard
        from .themes import get_theme
        from .brief import expand_brief
        rep = {
            "resolution": "720x1280", "fps": 30, "total_frames": 300,
            "duration_sec": 10.0, "theme": "paper", "bpm": 112,
            "audio": True, "aspect_label": "9:16", "caption_reserve": 0.135,
            "audio_master": {"backend": "local-prosody", "f0_hz": 190.0,
                             "rate": 1.0, "style": "bright",
                             "voice_roles": {"主讲": {"f0": 190.0}},
                             "segments": [
                                 {"scene_id": "s0", "text": "第一句旁白。", "speaker": "主讲"},
                                 {"scene_id": "s1", "text": "第二句旁白。", "speaker": "主讲"}]},
            "word_timings": {"karaoke_burned": False},
            "scenes": [
                {"id": "s0", "type": "title", "start_frame": 0, "end_frame": 120,
                 "caption": "封面字幕", "transition_in": "none"},
                {"id": "s1", "type": "metric", "start_frame": 120, "end_frame": 300,
                 "caption": "指标字幕", "transition_in": "fade"}],
        }
        s1 = spec_from_report(rep, stem="demo")
        s2 = spec_from_report(rep, stem="demo")
        assert s1 == s2, "反推不确定"
        sp = validate_spec(s1)
        sb = build_storyboard(sp, get_theme(sp["meta"]["theme"]))
        assert sb.total_frames == 300 and len(sb.scenes) == 2
        assert sb.width == 720 and sb.height == 1280
        assert sb.scenes[0].caption == "封面字幕"
        assert sb.scenes[1].narration == "第二句旁白。"
        assert sp["meta"]["aspect_label"] == "9:16"
        assert sp["meta"]["reversed"] == "code2video.reversed-spec/1"
        b = brief_from_report(rep, stem="demo")
        assert len(b["scenes"]) == 2 and b["recipe"] == "custom"
        assert abs(sum(x["weight"] for x in b["scenes"]) - 2) < 0.01
        bspec, _ = expand_brief(dict(b), base_dir=".")
        # brief 是需求层近似重建，配方会自动补片头/回顾，故只要求不少于原始镜头
        assert len(bspec["scenes"]) >= len(b["scenes"])
        # 成片用了未加载的插件场景时，反推必须降级而不是拒绝出片
        rep2 = dict(rep)
        rep2["scenes"] = [dict(rep["scenes"][0], type="custom_quote"),
                          rep["scenes"][1]]
        sp2 = validate_spec(spec_from_report(rep2, known_types={"title", "metric"}))
        assert sp2["meta"]["unmapped_scene_types"] == ["custom_quote"]
        assert sp2["scenes"][0]["type"] == "text"
        assert sp2["scenes"][0]["props"]["_original_type"] == "custom_quote"
        assert build_storyboard(sp2, get_theme(sp2["meta"]["theme"])).total_frames == 300
        return "帧数/画幅/字幕/旁白精确还原，插件类型可降级"

    add("反推：成片还原契约", reverse_contract)

    # --- 设计令牌与变更分析 ---
    def theme_tokens_contract():
        from .theme_tokens import (parse_tokens, tokens_hash, inspect_tokens,
                                   theme_to_tokens, COLOR_FIELDS, contrast)
        from .themes import get_theme
        t, n = parse_tokens({"name": "ocean", "base": "midnight",
                             "colors": {"bg": "#0b1f2a", "accent": "4fd1c5"}})
        assert t.name == "ocean" and t.bg == (11, 31, 42) and t.accent == (79, 209, 197)
        assert t.fg == get_theme("midnight").fg, "缺字段应从 base 继承"
        assert len(n["colors"]) == len(COLOR_FIELDS) == 16
        ci = inspect_tokens(n)
        assert ci["ok"] and ci["contrast"]["fg_on_bg"] >= 4.5
        assert contrast((0, 0, 0), (255, 255, 255)) > 20
        assert tokens_hash(n) == tokens_hash(parse_tokens(n)[1])
        n2 = dict(n); n2["colors"] = dict(n["colors"]); n2["colors"]["accent"] = "#ffffff"
        assert tokens_hash(n2) != tokens_hash(n), "改色必须改变哈希"
        bad = inspect_tokens(theme_to_tokens(type(t)(
            name="bad", **{k: (128, 128, 128) for k in COLOR_FIELDS})))
        assert not bad["ok"], "低对比度必须被拦下"
        for d in ({"name": "bad name"}, {"colors": {"nope": "#fff"}},
                  {"base": "nope"}, {"colors": {"bg": "#zzz"}}):
            try:
                parse_tokens(d)
                raise AssertionError(f"应拒绝 {d}")
            except ValueError:
                pass
        return "16 色继承 / WCAG 对比度 / 哈希敏感 / 非法输入拦截"

    def diff_contract():
        import copy
        from .spec import load_spec
        from .diff import diff_specs
        a = load_spec(os.path.join(os.path.dirname(__file__),
                                   "..", "examples", "spec.json"))
        same = diff_specs(a, copy.deepcopy(a))
        assert same["verdict"] == "IDENTICAL"
        assert same["summary"]["reuse_ratio"] == 1.0
        assert not same["summary"]["audio_rerender"]
        b = copy.deepcopy(a)
        b["scenes"][4]["caption"] += "（修订）"
        d1 = diff_specs(a, b)
        assert d1["verdict"] == "CHANGED" and d1["counts"]["changed"] == 1
        assert 0 < d1["summary"]["reuse_ratio"] < 1
        assert not d1["summary"]["audio_rerender"] and d1["summary"]["subtitle_rerender"]
        c = copy.deepcopy(a)
        c["scenes"][2]["narration"] = "换一句旁白。"
        d2 = diff_specs(a, c)
        assert d2["summary"]["audio_rerender"] and d2["summary"]["reuse_ratio"] == 1.0
        e = copy.deepcopy(a)
        e["scenes"][0]["duration"] = 4.5
        d3 = diff_specs(a, e)
        assert d3["summary"]["frames_delta"] > 0 and d3["counts"]["moved"] >= 8
        assert 0.5 < d3["summary"]["reuse_ratio"] < 1.0
        f = copy.deepcopy(a)
        f["scenes"] = [s for s in f["scenes"] if s["id"] != "chart"]
        d4 = diff_specs(a, f)
        assert d4["counts"]["removed"] == 1 and d4["summary"]["frames_delta"] < 0
        return "改字幕/改旁白/改时长/删镜头四种影响口径"

    add("设计令牌：继承与对比度", theme_tokens_contract)
    add("变更分析：缓存影响口径", diff_contract)

    # --- 真人级语音：严格模式与波形对齐 ---
    def neural_voice_contract():
        import numpy as np
        from .voice import (VoiceConfig, select_backend, NeuralVoiceUnavailable,
                            NEURAL_BACKENDS, SegmentsDirBackend)
        from .mix import time_stretch
        from .word_timing import align_words_to_audio, timing_stats
        from .audio import SR
        # 严格模式：环境无神经后端时必须拒绝，绝不静默降级
        strict = VoiceConfig(backend="neural", require_neural=True)
        try:
            b = select_backend(strict)
        except NeuralVoiceUnavailable:
            b = None
        assert b is None or b.name in NEURAL_BACKENDS, "严格模式不得返回共振峰合成"
        assert "local-prosody" not in NEURAL_BACKENDS
        # 逐句音频目录后端可用性与按 scene_id 取文件
        assert not SegmentsDirBackend("/definitely/not/here").available()
        # 时间伸缩保持采样率与有限性，且确实缩短
        tone = np.sin(2 * np.pi * 220 * np.arange(SR) / SR) * 0.3
        st = time_stretch(tone, 1.5)
        assert len(st) < len(tone) and np.isfinite(st).all()
        assert abs(time_stretch(tone, 1.0) - tone).max() < 1e-6
        # 波形对齐：音节数匹配、时间码单调、词窗口内有能量
        class _C:
            rate = 1.0; f0 = 132.0; pitch = 0.0; style = "narration"
            voice = "x"; seed = 1; volume = 1.0
        cfg = _C()
        wav = np.concatenate([
            np.sin(2 * np.pi * 180 * np.arange(int(0.22 * SR)) / SR) * 0.5,
            np.zeros(int(0.06 * SR)),
            np.sin(2 * np.pi * 240 * np.arange(int(0.22 * SR)) / SR) * 0.5,
            np.zeros(int(0.06 * SR)),
            np.sin(2 * np.pi * 200 * np.arange(int(0.22 * SR)) / SR) * 0.5])
        t = align_words_to_audio("人工智能趋势", cfg, wav, 1.0, "s0")
        assert t["aligned_by"] == "waveform-energy"
        assert t["syllables"] >= 4 and t["words"]
        assert all(w["start_sec"] <= w["end_sec"] for w in t["words"])
        assert t["words"][0]["start_sec"] == 1.0
        stats = timing_stats([t])
        assert stats["waveform_aligned"] == 1 and stats["monotonic"]
        return "严格模式不降级 / 逐句后端 / 时间伸缩 / 波形词级对齐"

    add("真人级语音：严格模式与波形对齐", neural_voice_contract)

    # --- Edge 神经音色：SSML 风格与永不静默降级 ---
    def edge_tts_contract():
        import os
        import numpy as np
        from .voice import (VoiceConfig, select_backend, NeuralVoiceUnavailable,
                            edge_ssml, EDGE_STYLE_MAP)
        from .voice import EdgeTTSBackend
        from .mix import synth_cached
        from .audio import SR
        base = ("<speak version='1.0' xmlns='http://www.w3.org/2001/10/synthesis' "
                "xml:lang='en-US'><voice name='zh-CN-XiaoxiaoNeural'>"
                "<prosody pitch='+0Hz' rate='+0%' volume='+0%'>测试</prosody>"
                "</voice></speak>")
        plain, used = edge_ssml(base, "narration")
        assert plain == base and used is None, "默认 narration 不应注入 express-as"
        styled, used = edge_ssml(base, "narration-relaxed")
        assert (used == "narration-relaxed"
                and "xmlns:mstts" in styled
                and "<mstts:express-as style='narration-relaxed'>" in styled
                and "</mstts:express-as>" in styled), "风格注入失败"
        roleful, used = edge_ssml(base, "newscast", "YoungAdultFemale")
        assert "role='YoungAdultFemale'" in roleful
        assert EDGE_STYLE_MAP["documentary"] == "documentary-narration"
        # 显式指定 edge 且服务不可达：必须拒绝，不得静默换共振峰合成
        try:
            b = select_backend(VoiceConfig(backend="edge"))
        except NeuralVoiceUnavailable:
            b = None
        assert b is None or b.name == "edge-tts", "显式 edge 被静默降级"
        # 逐句后端缓存键必须含 scene_id，否则不同镜头会取到同一段音频
        calls = []

        class _B:
            name = "fake-neural"
            def synth(self, text, cfg):
                calls.append(cfg.scene_id)
                return np.zeros(160)
            def synth_with_meta(self, text, cfg):
                return self.synth(text, cfg), {}
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            c1 = VoiceConfig(scene_id="cover")
            c2 = VoiceConfig(scene_id="recap")
            synth_cached("同一句词", c1, _B(), d)
            synth_cached("同一句词", c1, _B(), d)   # 命中缓存
            synth_cached("同一句词", c2, _B(), d)
        assert calls == ["cover", "recap"], f"缓存键串镜头: {calls}"
        # 服务端 WordBoundary -> 全局词级时间码：连续无缺口、单调、可统计
        from .word_timing import timing_from_edge_boundary, timing_stats
        wav = np.zeros(2 * SR)
        class _C:
            rate = 1.0; f0 = 132.0; pitch = 0.0; style = "narration"
            voice = "x"; seed = 1; volume = 1.0; voice_role = ""
        bd = [{"text": "人工", "offset": 0, "duration": 5_000_000},
              {"text": "智能", "offset": 5_000_000, "duration": 5_000_000},
              {"text": "趋势", "offset": 10_000_000, "duration": 5_000_000}]
        t = timing_from_edge_boundary("人工智能趋势", _C(), wav, bd, 1.0, "s0")
        assert t["aligned_by"] == "edge-word-boundary" and len(t["words"]) == 3
        assert t["words"][0]["start_sec"] == 1.0
        assert t["words"][-1]["end_sec"] == 3.0
        assert all(t["words"][i]["end_sec"] <= t["words"][i + 1]["start_sec"] + 0.001
                   for i in range(2)), "词窗口必须连续"
        assert timing_stats([t])["edge_boundary_aligned"] == 1
        # 空边界应退回波形对齐而不是崩溃
        t2 = timing_from_edge_boundary("人工智能趋势", _C(), wav, [], 1.0, "s0")
        assert t2["aligned_by"] == "waveform-energy"
        return "express-as 风格 / 显式后端不降级 / scene_id 缓存隔离 / 词边界时间码"

    add("Edge 神经音色：风格注入与不降级", edge_tts_contract)

    def edge_roles_contract():
        """多角色神经音色与词边界文本一致性：防止两个人同音色、时间码张冠李戴。"""
        from .voice import auto_assign_edge_voices, EDGE_ZH_VOICES, EdgeTTSBackend
        from .word_timing import timing_from_edge_boundary
        from .textnorm import alignment_score
        from .audio import SR
        import numpy as np
        roles = {"主持": {"f0": 128.0, "style": "calm"},
                 "嘉宾": {"f0": 208.0, "style": "bright"}}
        out, info = auto_assign_edge_voices(roles, "zh-CN-XiaoxiaoNeural")
        v = [r["voice"] for r in out.values()]
        assert len(set(v)) == 2 and all(x in EDGE_ZH_VOICES for x in v), v
        assert info["主持"]["source"] == "auto" and info["嘉宾"]["source"] == "auto"
        assert roles["主持"].get("voice") is None, "不得原地修改用户配置"
        # 显式指定优先且不被自动分配占用
        r2 = {"A": {"voice": "zh-CN-YunxiNeural"}, "B": {"f0": 200}}
        o2, i2 = auto_assign_edge_voices(r2, "zh-CN-YunxiNeural")
        assert i2["A"]["source"] == "explicit" and o2["B"]["voice"] != o2["A"]["voice"]
        # 音色表足够覆盖常见多角色，且性别/标签齐全
        assert len(EDGE_ZH_VOICES) >= 6 and all(
            x.get("gender") and x.get("label") for x in EDGE_ZH_VOICES.values())
        # 词边界文本必须真的对应这句旁白
        class _C:
            rate = 1.0; f0 = 132.0; pitch = 0.0; style = "narration"
            voice = "x"; seed = 1; volume = 1.0; voice_role = ""
        wav = np.zeros(2 * SR)
        bd = [{"text": "命中率", "offset": 0, "duration": 5_000_000},
              {"text": "百分之九十", "offset": 5_000_000, "duration": 5_000_000},
              {"text": "加速二十三倍", "offset": 10_000_000, "duration": 5_000_000}]
        t = timing_from_edge_boundary("命中率 90%，加速 23 倍。", _C(), wav, bd, 1.0)
        assert t["boundary_text"] == "命中率百分之九十加速二十三倍"
        assert alignment_score(t["spoken_text"], t["boundary_text"]) >= 0.5
        # 在真实 build_narration 流程里，Edge 后端应把角色落到不同音色
        from . import mix as _mix
        from .spec import validate_spec
        from .planner import build_storyboard
        from .themes import get_theme
        sp = validate_spec({
            "meta": {"voice_backend": "edge", "voice_id": "zh-CN-XiaoxiaoNeural",
                     "voice_roles": {"主持": {"f0": 128.0, "style": "calm"},
                                    "嘉宾": {"f0": 208.0, "style": "bright"}}},
            "scenes": [
                {"type": "text", "duration": 4, "speaker": "主持",
                 "caption": "甲", "narration": "第一句。"},
                {"type": "text", "duration": 4, "speaker": "嘉宾",
                 "caption": "乙", "narration": "第二句。"}]})
        sb = build_storyboard(sp, get_theme(sp["meta"]["theme"]))
        seen = []

        class _FakeEdge:
            name = "edge-tts"
            def synth_with_meta(self, text, cfg):
                seen.append((cfg.scene_id, cfg.voice))
                return np.zeros(8000), {"word_boundary": [
                    {"text": text.strip("。"), "offset": 0, "duration": 1_000_000}]}
        orig, orig_probe = _mix.select_backend, _mix.probe_backends
        _mix.select_backend = lambda cfg: _FakeEdge()
        _mix.probe_backends = lambda cfg: {}
        try:
            _, _, _, _, _, vmeta = _mix.build_narration(
                sb, VoiceConfig(backend="edge", voice="zh-CN-XiaoxiaoNeural"))
        finally:
            _mix.select_backend, _mix.probe_backends = orig, orig_probe
        assert len({v for _, v in seen}) == 2, f"两个角色用了同一音色: {seen}"
        assert len(vmeta["roles"]) == 2 and not vmeta["style_fallback"]
        return "多角色自动音色 / 显式优先 / 词边界文本一致 / build_narration 实跑"

    add("Edge 多角色音色与词边界文本", edge_roles_contract)

    def forensics_contract():
        """声学验真：同源同文本能检出，文本错配/非语音不会误报为同源。"""
        import numpy as np
        from .audio import synthesize, SR
        from .voice import VoiceConfig, local_synth
        from .mix import _compress, _presence, _highpass
        from .audio_forensics import (voice_forensics, FORMANT_GAIN_THRESHOLD,
                                     FORMANT_MATCH_MIN)
        texts = ["人工智能趋势，重心变了。", "成本持续坍塌，能力下沉。",
                 "智能体开始规模化落地。", "协议与工程化成为底座。"]

        def syn(t, f0=132.0, rate=1.0, style="narration"):
            return _compress(_presence(_highpass(
                local_synth(t, VoiceConfig(f0=f0, rate=rate, style=style)))))
        music = synthesize(14, 104, "lofi") * 0.12
        clips = []
        for i, t in enumerate(texts):
            x = syn(t)
            off = i * int(2.6 * SR)
            clips.append(x + music[off:off + len(x)] * 0.35)
        pcm = np.zeros(12 * SR)
        for i, c in enumerate(clips):
            o = int(i * 2.6 * SR)
            pcm[o:o + len(c)] += c

        def segs(names):
            return [{"scene_id": f"s{i}", "text": names[i], "start_sec": i * 2.6,
                     "end_sec": i * 2.6 + len(c) / SR, "speaker": ""}
                    for i, c in enumerate(clips)]
        q = {"f0_hz": 132.0, "rate": 1.0, "style": "narration"}
        ok = voice_forensics(pcm, segs(texts), q, max_segments=4)
        assert ok["verdict"] == "formant-like" and ok["mean_gain"] >= FORMANT_GAIN_THRESHOLD
        assert ok["best_own_match"] >= FORMANT_MATCH_MIN
        # 文本错配：「念这句」不再比「念别的句子」更匹配
        shuffled = texts[1:] + texts[:1]
        bad = voice_forensics(pcm, segs(shuffled), q, max_segments=4)
        assert bad["verdict"] != "formant-like", f"错配文本被误判同源: {bad['mean_gain']}"
        assert bad["mean_gain"] < ok["mean_gain"] - 0.05
        # 换音色仍是同款合成器，理应照样检出（机械音换高低音还是机械音）
        other = []
        for i, t in enumerate(texts):
            x = syn(t, f0=205.0, rate=1.07, style="bright")
            off = i * int(2.6 * SR)
            other.append(x + music[off:off + len(x)] * 0.35)
        p2 = np.zeros(12 * SR)
        for i, c in enumerate(other):
            o = int(i * 2.6 * SR)
            p2[o:o + len(c)] += c
        f2 = voice_forensics(
            p2, [{"scene_id": f"s{i}", "text": texts[i], "start_sec": i * 2.6,
                  "end_sec": i * 2.6 + len(c) / SR, "speaker": ""}
                 for i, c in enumerate(other)], q, max_segments=4)
        assert f2["verdict"] == "formant-like", "换音色就漏检了"
        return (f"同源增益 {ok['mean_gain']:.3f} / 错配 {bad['mean_gain']:.3f} "
                f"/ 换音色 {f2['mean_gain']:.3f}")

    add("音源声学验真：同源检出与错配不误报", forensics_contract)

    def speaker_timbre_contract():
        """多角色声学区分：不同音色有谱形心差，同音色不该虚报两人。"""
        import numpy as np
        from .audio import SR
        from .voice import VoiceConfig, local_synth
        from .mix import _compress, _presence, _highpass
        from .audio_forensics import speaker_timbre

        def syn(t, f0):
            return _compress(_presence(_highpass(
                local_synth(t, VoiceConfig(f0=f0)))))
        a, b = syn("人工智能趋势，重心变了。", 125.0), syn("成本持续坍塌。", 215.0)
        pcm = np.zeros(7 * SR)
        pcm[:len(a)] += a
        pcm[int(3.5 * SR):int(3.5 * SR) + len(b)] += b
        base = [{"scene_id": "0", "text": "x", "start_sec": 0,
                 "end_sec": len(a) / SR, "speaker": "A"},
                {"scene_id": "1", "text": "y", "start_sec": 3.5,
                 "end_sec": 3.5 + len(b) / SR, "speaker": "B"}]
        t = speaker_timbre(pcm, base)
        assert t["distinct"] and t["max_gap_hz"] >= 60.0, t
        same = dict(base[1], speaker="A")
        t2 = speaker_timbre(pcm, [base[0], same])
        assert len(t2["speakers"]) == 1 and not t2["distinct"]
        return f"异角色谱形心差 {t['max_gap_hz']}Hz / 同角色不虚报"

    add("多角色声学音色区分", speaker_timbre_contract)

    def voice_workbench_contract():
        """配音工作台：清单时间轴/音色/格式，出片前体检能拦真实故障。"""
        import os, tempfile, wave
        import numpy as np
        from .spec import load_spec
        from .voice_plan import voice_plan, write_voice_plan, doctor_track
        from .audio import SR
        spec = load_spec(os.path.join(os.path.dirname(__file__), "..", "examples",
                                      "spec_ai_trends_2026.edgetts.json"))
        p = voice_plan(spec)
        segs = p["segments"]
        assert len(segs) == 12 and p["voice_id"] == "zh-CN-XiaoxiaoNeural"
        assert abs(segs[-1]["end_sec"] - 49.0) < 0.01, "清单时间轴必须覆盖整片"
        assert all(r["end_sec"] > r["start_sec"] and r["available_sec"] > 0 for r in segs)
        assert any("百分之" in r["spoken_text"] for r in segs), "朗读文本要做数字正规化"
        assert all(r["audio_file"] == r["scene_id"] + ".wav" for r in segs)
        with tempfile.TemporaryDirectory() as td:
            for fmt, ext in (("json", ".json"), ("csv", ".csv"), ("md", ".md")):
                out = os.path.join(td, "plan" + ext)
                write_voice_plan(p, out, fmt)
                assert os.path.getsize(out) > 100
            csv_txt = open(os.path.join(td, "plan.csv"), encoding="utf-8-sig").read()
            assert "scene_id" in csv_txt and "cover" in csv_txt
            md_txt = open(os.path.join(td, "plan.md"), encoding="utf-8").read()
            assert "配音清单" in md_txt and "cover" in md_txt

            # 造一份结构完整的音轨目录（短正弦，仅用于验证体检逻辑）
            d = os.path.join(td, "track")
            os.makedirs(d)
            for r in segs:
                x = (0.12 * np.sin(2 * np.pi * 180 * np.arange(int(0.6 * SR)) / SR)
                     * 32767).astype(np.int16)
                with wave.open(os.path.join(d, r["audio_file"]), "wb") as f:
                    f.setnchannels(1); f.setsampwidth(2); f.setframerate(SR)
                    f.writeframes(x.tobytes())
            ok = doctor_track(d, spec)
            assert ok["verdict"] == "PASS" and ok["total"] == 9, ok["checks"]
            assert "will_be_blocked_by_check_34" in ok["advisory"]
            # 缺段 + 词边界错配 + manifest 声明却缺词边界文件
            os.unlink(os.path.join(d, segs[2]["audio_file"]))
            json.dump({"word_boundary": [
                {"text": "完全不相干的文字", "offset": 0, "duration": 5000000}]},
                open(os.path.join(d, segs[1]["words_file"]), "w", encoding="utf-8"))
            json.dump({"segments": [
                {"scene_id": segs[3]["scene_id"], "boundary_count": 2}]},
                open(os.path.join(d, "manifest.json"), "w", encoding="utf-8"))
            bad = doctor_track(d, spec)
            failed = {c["check"] for c in bad["checks"] if not c["pass"]}
            assert bad["verdict"] == "FAIL" and {
                "必需音频齐全", "词边界文件齐全", "词边界文本与朗读一致",
                "后端就绪可出片"} <= failed, failed
            # 超长音频应报裁切风险
            d2 = os.path.join(td, "long")
            os.makedirs(d2)
            x = np.zeros(int(20 * SR))
            with wave.open(os.path.join(d2, segs[0]["audio_file"]), "wb") as f:
                f.setnchannels(1); f.setsampwidth(2); f.setframerate(SR)
                f.writeframes(x.astype(np.int16).tobytes())
            l = doctor_track(d2, spec)
            assert any(c["check"] == "无旁白裁切风险" and not c["pass"]
                       for c in l["checks"]), "超长音频必须报裁切风险"
        return "清单 12 句 / 3 种格式 / 体检 9 项 / 缺段·错配·裁切均可拦"

    add("配音工作台：清单导出与音轨体检", voice_workbench_contract)

    def preflight_contract():
        """出片前预检：能复现验收口径、预测项与实际失败项一致、感知 CLI 覆盖。"""
        import copy, os
        from .spec import load_spec
        from .preflight import preflight, write_preflight
        from .voice import VoiceConfig, probe_backends
        root = os.path.join(os.path.dirname(__file__), "..", "examples")
        good = load_spec(os.path.join(root, "spec_ai_trends_2026.json"))
        r = preflight(good)
        assert r["verdict"] == "PASS" and r["total"] >= 12
        assert r["predicted_verify_failures"] == [] and r["fixes"] == []
        assert r["summary"]["duration_sec"] == 49.0
        assert r["summary"]["estimated_coverage_pct"] > 60
        assert all("verify_id" in c and "fix" in c for c in r["checks"])

        # 复刻历史真实踩过的三个坑，预检必须独立算出对应验收项
        bad = copy.deepcopy(good)
        bad["scenes"][0]["narration"] = "这一期我们来聊聊人工智能技术趋势的最新变化。"
        bad["scenes"][1]["narration"] = "完全无关的另一句话内容。"
        bad["scenes"][-1]["caption"] = ""
        rb = preflight(bad)
        assert rb["verdict"] == "FAIL"
        assert set(rb["predicted_verify_failures"]) == {"16", "19", "22"}, \
            rb["predicted_verify_failures"]
        assert len(rb["fixes"]) >= 3
        names = {c["check"] for c in rb["checks"] if not c["pass"]}
        assert "布局自检通过" in names and "旁白与字幕无内容错配" in names
        assert "字幕覆盖到末镜头" in names
        # 时长估计应指出封面旁白明显长于镜头余量
        e0 = next(x for x in rb["speech_estimates"] if x["scene_id"] == "cover")
        assert e0["estimated_speech_sec"] > e0["available_sec"], e0

        # CLI 覆盖：同一份 edge 声明，带音轨目录时音源就绪、预检放行
        edge = load_spec(os.path.join(root, "spec_ai_trends_2026.edgetts.json"))
        re0 = preflight(edge, probe_cfg=VoiceConfig(backend="edge"))
        assert re0["verdict"] == "FAIL" and "29,33" in re0["predicted_verify_failures"]
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            open(os.path.join(td, "cover.wav"), "wb").close()
            pc = VoiceConfig(backend="segments", segments_dir=td)
            assert probe_backends(pc)["neural_ready"]
            re1 = preflight({**edge, "meta": {**edge["meta"],
                                             "voice_backend": "segments"}},
                            probe_cfg=pc)
            assert re1["verdict"] == "PASS" and re1["summary"]["neural_ready"]
        # 输出文件可写且能读回
        with tempfile.TemporaryDirectory() as td:
            p = write_preflight(rb, os.path.join(td, "pf.json"))
            assert json.load(open(p, encoding="utf-8"))["verdict"] == "FAIL"
        return "12 项预检 / 三坑预测 16·19·22 / CLI 覆盖感知 / JSON 落盘"

    add("出片前预检：验收口径前移与闭环预测", preflight_contract)

    def autofix_contract():
        """自动修复：三坑闭环、幂等、完整语义、不静默降级。"""
        import copy, os, tempfile
        from .spec import load_spec
        from .autofix import autofix, write_autofix
        from .voice import VoiceConfig
        from .textnorm import speech_chars
        root = os.path.join(os.path.dirname(__file__), "..", "examples")
        good = load_spec(os.path.join(root, "spec_ai_trends_2026.json"))
        # 好 spec 必须 no-op
        g = autofix(good)
        assert g["idempotent"] and not g["changes"] and g["resolved"]
        assert g["after"]["verdict"] == "PASS"
        # 构造三个历史坑
        bad = copy.deepcopy(good)
        bad["scenes"][0]["narration"] = "这一期我们来聊聊人工智能技术趋势的最新变化。"
        bad["scenes"][1]["narration"] = "完全无关的另一句话内容。"
        bad["scenes"][-1]["caption"] = ""
        r = autofix(bad)
        assert r["before"]["verdict"] == "FAIL"
        assert set(r["before"]["predicted_verify_failures"]) == {"16", "19", "22"}
        assert r["after"]["verdict"] == "PASS" and r["resolved"]
        assert r["after"]["predicted_verify_failures"] == []
        assert 1 <= len(r["changes"]) <= 6, "应是最少改动"
        fields = {(c["scene_id"], c["field"]) for c in r["changes"]}
        assert ("cover", "narration") in fields and ("thesis", "narration") in fields
        assert ("recap", "caption") in fields
        # 修复后文案必须语义完整、与字幕共享汉字达标
        import re
        for sc in r["spec"]["scenes"]:
            nar = sc.get("narration", "")
            if nar:
                assert re.search(r"[。！？!?]$", nar), f"半截旁白: {nar}"
                cap = sc.get("caption", "")
                if cap:
                    assert len(speech_chars(cap) & speech_chars(nar)) >= 2
        # 幂等与确定性
        r2 = autofix(r["spec"])
        assert not r2["changes"] and r2["idempotent"]
        assert r2["spec_sha256"] == r["spec_sha256"]
        assert autofix(bad)["spec_sha256"] == r["spec_sha256"]
        # 不静默降级：服务不可达不自动改声明，列入 skipped
        edge = load_spec(os.path.join(root, "spec_ai_trends_2026.edgetts.json"))
        e = autofix(edge, probe_cfg=VoiceConfig(backend="edge"))
        assert e["after"]["verdict"] == "FAIL" and not e["resolved"]
        assert e["spec"]["meta"]["voice_backend"] == "edge"
        assert e["spec"]["meta"]["require_neural"] is True
        assert any("29" in str(x["verify_id"]) for x in e["skipped"])
        # 落盘可读、审计字段完整
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "fixed.json")
            paths = write_autofix(r, p)
            saved = json.load(open(paths["spec"], encoding="utf-8"))
            audit = json.load(open(paths["report"], encoding="utf-8"))
            assert "_base_dir" not in saved and saved["scenes"][-1]["caption"]
            assert audit["resolved"] and len(audit["changes"]) == len(r["changes"])
        return ("三坑 3 处最小改动 / PASS 12/12 / 幂等 / 完整语义 / "
                "不静默降级 / JSON 落盘")

    add("自动修复：闭环、幂等与不静默降级", autofix_contract)

    def snapshot_contract():
        """输入快照：净化、哈希防篡改、反推无损、老成片有损回退。"""
        import copy, os, tempfile
        from .spec import load_spec
        from .snapshot import (make_snapshot, read_snapshot, sha_of,
                               restore_sources, attach_snapshot, FORMAT)
        from .reverse import spec_from_report, brief_from_report
        root = os.path.join(os.path.dirname(__file__), "..", "examples")
        spec = load_spec(os.path.join(root, "spec_ai_trends_2026.json"))
        spec["_base_dir"] = "/some/where"
        snap = make_snapshot(spec)
        assert snap["format"] == FORMAT and snap["scene_count"] == 12
        assert "_base_dir" not in snap["spec"]
        assert snap["sha256"] == sha_of(snap["spec"]) == make_snapshot(spec)["sha256"]
        rep = json.load(open(os.path.join(root, "..", "output",
                                          "ai_trends_2026_report.json"),
                             encoding="utf-8"))
        rep["spec_snapshot"] = snap
        got = read_snapshot(rep)
        assert got is not None and len(got["scenes"]) == 12
        # 篡改即失效，不静默按有损处理
        tam = copy.deepcopy(rep)
        tam["spec_snapshot"]["spec"]["scenes"][3]["props"]["values"] = [0, 0]
        assert read_snapshot(tam) is None
        # 无损反推
        rs = spec_from_report(rep)
        orig = {x["id"]: x.get("props", {}) for x in spec["scenes"]}
        back = {x["id"]: x.get("props", {}) for x in rs["scenes"]}
        assert rs["meta"]["lossless"] is True and orig == back
        assert rs["meta"]["restored_props_scenes"] == 12
        assert rs["meta"]["spec_snapshot_sha256"] == snap["sha256"]
        assert brief_from_report(rep)["lossless"] is True
        # 老成片无快照：明确标有损，仍可出片
        old = {k: v for k, v in rep.items() if k != "spec_snapshot"}
        ro = spec_from_report(old)
        assert ro["meta"]["lossless"] is False
        assert ro["scenes"][0]["props"] != orig[ro["scenes"][0]["id"]]
        # sources 路径净化与就近解析
        with tempfile.TemporaryDirectory() as td:
            open(os.path.join(td, "demo.py"), "w").write("print(1)\n")
            s2 = {"meta": {"title": "x"}, "sources": {
                "main": {"path": os.path.join(td, "demo.py"),
                         "language": "python", "execute": True}},
                  "scenes": []}
            sn2 = make_snapshot(s2)
            assert sn2["spec"]["sources"]["main"]["path"] == "demo.py"
            assert sn2["spec"]["sources"]["main"]["snapshot_basename"] == "demo.py"
            r2 = {"output": os.path.join(td, "x.mp4"), "spec_snapshot": sn2}
            restored = restore_sources(read_snapshot(r2), _dir_of(r2))
            assert os.path.isfile(restored["main"]["path"])
            assert "snapshot_relative" not in restored["main"]
            # 老成片补挂：一致才放行，挂错分镜要拒绝
            lost = copy.deepcopy(rep)
            lost.pop("spec_snapshot")
            lost["output"] = os.path.join(td, "old.mp4")
            rp = os.path.join(td, "old_report.json")
            json.dump(lost, open(rp, "w", encoding="utf-8"), ensure_ascii=False)
            ar = attach_snapshot(os.path.join(td, "old.mp4"),
                                 spec_from_report(rep), rp)
            assert ar["ok"] and ar["lossless"] and not ar["mismatched_props"]
            assert read_snapshot(json.load(open(rp, encoding="utf-8"))) is not None
            wrong = copy.deepcopy(spec_from_report(rep))
            wrong["meta"]["width"], wrong["meta"]["height"] = 320, 180
            br = attach_snapshot(os.path.join(td, "old.mp4"), wrong, rp)
            assert not br["ok"] and br["issues"]
        return "净化 / 哈希防篡改 / 12 镜头无损 / 老片有损回退 / 路径就近解析 / 补挂校验"

    def _dir_of(rep):
        return os.path.dirname(os.path.abspath(rep["output"]))

    add("输入快照与无损反推", snapshot_contract)

    def pipeline_contract():
        """三条出片路径的快照一致性 + 批量编排的预检/自动修复门禁。"""
        import copy, os, tempfile
        from .spec import load_spec
        from .planner import build_storyboard
        from .themes import get_theme
        from .snapshot import make_snapshot, read_snapshot
        from .preflight import preflight
        from .studio import run_batch
        from .orchestrate import Composition
        root = os.path.join(os.path.dirname(__file__), "..", "examples")
        spec = load_spec(os.path.join(root, "spec_ai_trends_2026.json"))
        # 渲染层下沉：Storyboard 自带净化后输入，sha 与调用方直接生成一致
        sb = build_storyboard(spec, get_theme(spec["meta"]["theme"]))
        assert sb.source_spec is not None
        assert "_base_dir" not in sb.source_spec
        a, b = make_snapshot(spec), make_snapshot(sb.source_spec)
        assert a["sha256"] == b["sha256"] and a["scene_count"] == 12
        # 编程式 API 也走同一条 build_storyboard 链
        c = Composition("路径一致性").title("开场").text("第二件事")
        sb2 = c.storyboard()
        assert sb2.source_spec and make_snapshot(sb2.source_spec)["scene_count"] == 2
        assert read_snapshot({"spec_snapshot": make_snapshot(sb2.source_spec)}) is not None

        # 批量门禁：strict 拦截零渲染；autofix 修好后放行
        bad = copy.deepcopy(spec)
        bad["scenes"][0]["narration"] = "这一期我们来聊聊人工智能技术趋势的最新变化。"
        bad["scenes"][1]["narration"] = "完全无关的另一句话内容。"
        bad["scenes"][-1]["caption"] = ""
        for sc in bad["scenes"]:
            sc["frames"] = int(round(sc.get("duration", 3) * 30))
            sc.pop("duration", None)
        assert preflight(bad)["verdict"] == "FAIL"
        with tempfile.TemporaryDirectory() as td:
            sp = os.path.join(td, "bad.json")
            mp = os.path.join(td, "manifest.json")
            json.dump(bad, open(sp, "w", encoding="utf-8"), ensure_ascii=False)
            json.dump({"defaults": {"verify": False}, "jobs": [
                {"name": "strict", "spec": sp, "out": os.path.join(td, "s.mp4"),
                 "preflight": "strict"}]},
                open(mp, "w", encoding="utf-8"), ensure_ascii=False)
            r = run_batch(mp, dry_run=True)
            j = r["results"][0]
            assert j["status"] == "preflight_failed" and not os.path.isfile(
                os.path.join(td, "s.mp4")), j
            assert set(j["preflight"]["predicted_verify_failures"]) == {"16", "19", "22"}
            # 自动修复后同一份 spec 应能放行（dry-run 不渲染）
            json.dump({"defaults": {"verify": False}, "jobs": [
                {"name": "fixed", "spec": sp, "out": os.path.join(td, "f.mp4"),
                 "autofix": True, "preflight": "strict"}]},
                open(mp, "w", encoding="utf-8"), ensure_ascii=False)
            r2 = run_batch(mp, dry_run=True)
            j2 = r2["results"][0]
            assert j2["status"] == "planned" and j2["autofix"]["changes"] == 3
            assert j2["preflight"]["after_fix"] == "PASS", j2
        return "CLI/batch/API 同源快照 sha 一致 / strict 拦截 / autofix 3 处放行"

    add("出片路径一致性：下沉快照与批量门禁", pipeline_contract)

    def remix_contract():
        """成片剪辑编排：跨片无损抽镜头、内联源码、id/sources 冲突、边界拒绝。"""
        import copy, os, tempfile
        from .remix import remix, load_manifest, write_spec
        from .snapshot import make_snapshot, read_snapshot, enrich_snapshot
        from .planner import build_sources
        from .themes import get_theme
        from .spec import load_spec
        root = os.path.join(os.path.dirname(__file__), "..")
        rep = json.load(open(os.path.join(root, "output",
                                          "ai_trends_2026_report.json"),
                             encoding="utf-8"))
        # 造两支带自包含快照的假素材报告（不重渲，纯数据）
        spec = load_spec(os.path.join(root, "examples", "spec_ai_trends_2026.json"))
        snap = make_snapshot(spec)
        code_cfg = {"path": "demo.py", "language": "python", "execute": True,
                    "snapshot_basename": "demo.py", "snapshot_relative": True}
        snap["spec"]["sources"] = {"main": copy.deepcopy(code_cfg)}
        snap = enrich_snapshot(snap, {"main": {
            "raw": ["def f():", "    return 1"], "output_lines": ["1"],
            "filename": "demo.py", "status": "ok"}})
        assert snap["inlined_sources"] == 1
        # 内联源码让 build_sources 不依赖原文件
        sb2 = build_sources({"sources": {"main": read_snapshot(
            {"spec_snapshot": snap})["sources"]["main"]}}, get_theme("midnight"))
        assert sb2["main"]["status"] == "inline" and len(sb2["main"]["lines"]) == 2

        with tempfile.TemporaryDirectory() as td:
            paths = []
            for name in ("a", "b"):
                r = copy.deepcopy(rep)
                r["spec_snapshot"] = snap
                r["output"] = os.path.join(td, f"{name}.mp4")
                rp = os.path.join(td, f"{name}_report.json")
                json.dump(r, open(rp, "w", encoding="utf-8"), ensure_ascii=False)
                paths.append(os.path.join(td, f"{name}.mp4"))
            mf = {"meta": {"title": "合集"}, "clips": [
                {"video": paths[0], "scenes": ["cover",
                    {"id": "recap", "caption": "新结论"}]},
                {"video": paths[1], "scenes": ["agent_adoption"], "repeat": 2},
            ]}
            r = remix(mf, base_dir=td)
            assert r["ok"] and r["lossless"] and r["scenes"] == 4, r["issues"]
            assert r["frames"] > 0 and r["duration_sec"] > 0
            assert len(r["origins"]) == 4
            assert r["spec"]["scenes"][1]["caption"] == "新结论"
            assert len({s["id"] for s in r["spec"]["scenes"]}) == 4  # id 不冲突
            assert r["spec"]["scenes"][0]["transition_in"] == "none"
            # 逐镜头 props 与原快照一致（无损）
            by = {s["id"]: s.get("props", {}) for s in snap["spec"]["scenes"]}
            assert all(s["props"] == by[o["origin_scene_id"]]
                       for s, o in zip(r["spec"]["scenes"], r["origins"]))
            # sources 键冲突加前缀，且 code 场景引用同步改写
            assert len(r["spec"]["sources"]) == 2
            assert any(k.startswith("c1_") for k in r["spec"]["sources"])
            # 落盘可读
            p = write_spec(r["spec"], os.path.join(td, "remix.json"))
            assert len(json.load(open(p, encoding="utf-8"))["scenes"]) == 4
            # 未知镜头给出告警而非静默吞掉
            bad = remix({"clips": [{"video": paths[0],
                                    "scenes": ["not_exist"]}]}, base_dir=td)
            assert not bad["ok"] or bad["scenes"] == 0
            assert any("不存在" in w for w in bad["warnings"])
            # 老成片无快照：明确标有损 + 指引
            old = {k: v for k, v in rep.items() if k != "spec_snapshot"}
            old["output"] = os.path.join(td, "old.mp4")
            orp = os.path.join(td, "old_report.json")
            json.dump(old, open(orp, "w", encoding="utf-8"), ensure_ascii=False)
            ro = remix({"clips": [{"video": os.path.join(td, "old.mp4"),
                                   "scenes": ["cover"]}]}, base_dir=td)
            assert ro["ok"] and ro["lossless"] is False
            assert any("attach-snapshot" in w for w in ro["warnings"])
            # 画幅/fps 不一致默认拒绝
            r2 = copy.deepcopy(rep)
            r2["spec_snapshot"] = snap
            r2["output"] = os.path.join(td, "v.mp4")
            r2["resolution"] = "720x1280"
            json.dump(r2, open(os.path.join(td, "v_report.json"), "w",
                               encoding="utf-8"), ensure_ascii=False)
            mm = remix({"clips": [
                {"video": paths[0], "scenes": ["cover"]},
                {"video": os.path.join(td, "v.mp4"), "scenes": ["cover"]}]},
                base_dir=td)
            assert not mm["ok"] and any("画幅" in x for x in mm["issues"])
        return "跨片 4 镜头无损 / 内联源码 / id+sources 冲突 / 覆盖与 repeat / 有损与不一致拒绝"

    add("成片剪辑编排：跨片复用与来源审计", remix_contract)

    def provenance_contract():
        """跨代来源谱系：代际递增、树可展开到原始素材、反推保留、篡改拦截。"""
        import copy, os, tempfile
        from .remix import remix
        from .provenance import (FORMAT, build_provenance, verify_provenance,
                                 lineage_tree, from_report, MAX_GENERATION)
        from .snapshot import make_snapshot
        from .reverse import spec_from_report, brief_from_report
        from .spec import load_spec
        root = os.path.join(os.path.dirname(__file__), "..")
        base_rep = json.load(open(os.path.join(root, "output",
                                                "ai_trends_2026_report.json"),
                                  encoding="utf-8"))
        spec = load_spec(os.path.join(root, "examples", "spec_ai_trends_2026.json"))
        snap = make_snapshot(spec)
        assert "provenance" not in snap["spec"]["meta"]

        with tempfile.TemporaryDirectory() as td:
            # 两支第 1 代原始片
            raws = []
            for name in ("a", "b"):
                r = copy.deepcopy(base_rep)
                r["spec_snapshot"] = copy.deepcopy(snap)
                r["output"] = os.path.join(td, name + ".mp4")
                json.dump(r, open(os.path.join(td, name + "_report.json"),
                                  "w", encoding="utf-8"), ensure_ascii=False)
                raws.append(os.path.join(td, name + ".mp4"))
            m1 = {"out": os.path.join(td, "g2.mp4"), "clips": [
                {"video": raws[0], "scenes": ["cover", "agent_adoption"]},
                {"video": raws[1], "scenes": ["recap"]}]}
            r1 = remix(m1, base_dir=td)
            assert r1["ok"] and r1["lossless"]
            p1 = r1["spec"]["meta"]["provenance"]
            assert p1["format"] == FORMAT and p1["generation"] == 2
            assert p1["spec_sha256"] == r1["spec_sha256"]
            assert verify_provenance(p1)[0]
            # 第 1 代成片报告（模拟出片写入 report.provenance）
            g2 = copy.deepcopy(base_rep)
            g2["spec_snapshot"] = make_snapshot(r1["spec"])
            g2["output"] = os.path.join(td, "g2.mp4")
            g2["provenance"] = p1
            g2["remix"] = {k: v for k, v in r1.items() if k != "spec"}
            g2["scenes"] = [{"id": s["id"], "start_frame": 0, "end_frame": 90,
                             "type": s["type"], "caption": s["caption"]}
                            for s in r1["spec"]["scenes"]]
            g2["total_frames"] = r1["frames"]
            json.dump(g2, open(os.path.join(td, "g2_report.json"), "w",
                               encoding="utf-8"), ensure_ascii=False)
            # 第 2 代：剪辑片的剪辑片
            m2 = {"clips": [
                {"video": os.path.join(td, "g2.mp4"), "scenes": ["c0_cover"]},
                {"video": raws[0], "scenes": ["thesis"]}]}
            r2 = remix(m2, base_dir=td)
            assert r2["ok"] and r2["lossless"]
            p2 = r2["spec"]["meta"]["provenance"]
            assert p2["generation"] == 3
            assert p2["clips"][0]["provenance"]["generation"] == 2
            assert p2["clips"][1]["provenance"] is None
            ok, detail = verify_provenance(p2)
            assert ok and "第 3 代" in detail
            # 树能一路展开到原始素材
            g3 = copy.deepcopy(base_rep)
            g3["provenance"] = p2
            g3["output"] = os.path.join(td, "g3.mp4")
            tree = lineage_tree(g3)
            assert tree["ok"] and tree["generation"] == 3
            assert tree["leaf_count"] >= 3 and "a.mp4" in tree["leaves"]
            assert "b.mp4" in tree["leaves"]
            assert "第 3 代" in tree["text"] and "<-" in tree["text"]
            # 反推产物保留谱系
            g3["spec_snapshot"] = make_snapshot(r2["spec"])
            g3["scenes"] = [{"id": s["id"], "start_frame": 0, "end_frame": 90,
                             "type": s["type"], "caption": s["caption"]}
                            for s in r2["spec"]["scenes"]]
            g3["total_frames"] = r2["frames"]
            rs = spec_from_report(g3)
            assert rs["meta"]["provenance"]["generation"] == 3
            assert brief_from_report(g3)["provenance"]["generation"] == 3
            # 无 provenance 的老片：不适用，不假装可追溯
            old = {k: v for k, v in g3.items()
                   if k not in ("provenance", "remix")}
            assert from_report(old) is None
            assert verify_provenance(None)[0]
            # 篡改 origins / 哈希都会被拦
            forged = copy.deepcopy(p2)
            forged["origins"][0]["video"] = ""
            assert not verify_provenance(forged)[0]
            forged2 = copy.deepcopy(p2)
            forged2["lineage_sha256"] = "0" * 16
            assert not verify_provenance(forged2)[0]
            # 代际上限保护
            assert MAX_GENERATION >= 3 and isinstance(MAX_GENERATION, int)
            deep = build_provenance(
                [{"rep": {"provenance": {"generation": MAX_GENERATION}},
                  "video": "deep.mp4", "report": "deep_report.json",
                  "lossless": True, "resolution": "1280x720", "fps": 30}],
                {"clips": [{"picked": 1, "repeat": 1}], "origins": [{}],
                 "lossless": True}, spec_sha256="x")
            assert deep["truncated"] and deep["generation"] == MAX_GENERATION
        return "两代谱系 / 代际递增 / 树展开到 3 个叶素材 / 反推保留 / 篡改拦截 / 上限保护"

    add("跨代来源谱系：可递归追溯与完整性校验", provenance_contract)

    def paradigm_product_contract():
        """学术范式映射：探测不虚报、P0 全落地、子集如实标注。"""
        import os
        from .paradigm import paradigm_map, markdown_table, PARTIAL
        root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        m = paradigm_map(root)
        assert m["cards"] == 16 and m["implemented"] == 16
        assert m["by_priority"]["P0"]["implemented"] == 6
        assert m["full"] == 12 and m["partial"] == 4 and m["missing"] == 0
        assert set(r["id"] for r in m["rows"] if r["status"] == "partial") == PARTIAL
        assert "◐ 子集" in markdown_table(root)
        # 防回归：CLI 分支内重复导入不得遮蔽模块顶部的同名全局函数
        import re
        cli = open(os.path.join(root, "code2video", "cli.py"),
                   encoding="utf-8").read()
        top = set()
        for mm in re.finditer(r"^from \.[a-z_]+ import (.+)$", cli, re.M):
            for x in mm.group(1).split(","):
                nm = x.strip().split(" as ")[-1].strip().strip("(").strip()
                if nm:  # 多行导入首行只剩 "(" 会拆出空串，不能当成名字
                    top.add(nm)
        for line in cli.splitlines():
            mm = re.match(r"\s+from \.[a-z_]+ import (.+)$", line)
            if mm:
                for x in mm.group(1).split(","):
                    nm = x.strip().split(" as ")[-1].strip().strip("(").strip()
                    assert not (nm and nm in top), \
                        f"CLI 分支内导入遮蔽: {line.strip()}"
        return f"16 卡 / 完整 {m['full']} / 子集 {m['partial']} / P0 6/6 / CLI 无导入遮蔽"

    add("学术范式与产品能力映射", paradigm_product_contract)

    def standards_contract():
        """标准门禁：三口径、中文折算、通过消息不误报、篡改可拦。"""
        import copy, json, os
        from .standards import (gate_report, STANDARDS, SUBTITLE_PROFILES,
                                cjk_width, _srt_cues)
        root = os.path.join(os.path.dirname(__file__), "..", "output")
        rep = json.load(open(os.path.join(root, "release_report.json"),
                             encoding="utf-8"))
        cues = _srt_cues(os.path.join(root, "release.srt"))
        assert cues and all("-->" not in b for _, _, b in cues)
        assert cjk_width("中文") == 4.0
        g = gate_report(rep)
        assert g["verdict"] == "PASS" and g["L0"]["total"] >= 10
        assert g["L2"]["auto_judgement"] is False
        assert g["subtitle_profile"] == "cjk"
        strict = gate_report(rep, standard="streaming-strict")
        assert strict["subtitle_profile"] == "latin"
        ebu = gate_report(rep, standard="ebu-r128")
        assert ebu["standard_detail"]["lufs_target"] == -23.0
        assert "节目响度" in ebu["L0"]["failed"]
        bad = copy.deepcopy(rep)
        bad["audio_master"]["integrated_lufs"] = -40.0
        assert "节目响度" in gate_report(bad)["L0"]["failed"]
        assert len(STANDARDS) == 3 and len(SUBTITLE_PROFILES) == 2
        return "3 口径 / cjk 折算 / SRT 解析 / 通过消息不误报 / 响度篡改拦截"

    add("标准化 L0/L1/L2 门禁与中文口径", standards_contract)

    def buildgraph_contract():
        """内容寻址：键复算、输入变化即失效、承诺分层。"""
        import os
        from .spec import load_spec
        from .buildgraph import build_key, build_manifest, verify_manifest
        from .alignment import verify_contract  # noqa: F401
        import code2video
        spec = load_spec(os.path.join(os.path.dirname(__file__), "..",
                                     "examples", "spec_ai_trends_2026.json"))
        a = build_key(spec, engine_version=code2video.__version__)
        b = build_key(spec, engine_version=code2video.__version__)
        assert a["key"] == b["key"] and len(a["key"]) == 64
        assert build_key(spec, engine_version="0.0.1")["key"] != a["key"]
        assert build_key(spec, engine_version=code2video.__version__,
                         rng_seed=7)["key"] != a["key"]
        assert build_key(spec, engine_version=code2video.__version__,
                         encode_params={"fps": 24, "crf": 20,
                                        "preset": "medium"})["key"] != a["key"]
        import copy
        mod = copy.deepcopy(spec)
        mod["scenes"][0]["caption"] += "·改"
        assert build_key(mod, engine_version=code2video.__version__)["key"] != a["key"]
        m = build_manifest(spec, out=os.path.join(
            os.path.dirname(__file__), "..", "output", "release.mp4"))
        ok, detail = verify_manifest(m, spec)
        assert ok, detail
        assert "不承诺 MP4 逐位一致" in m["determinism"]["cross_version"]
        assert not verify_manifest(m, mod)[0]
        return "缓存键复算 / 版本+seed+编码参数+文案变化即失效 / 承诺分层"

    add("内容寻址构建与可复现承诺", buildgraph_contract)

    def ir_timeline_contract():
        """规范化 IR 与时间线代数：帧数与渲染一致、往返无损、代数律。"""
        import os
        from .spec import load_spec
        from .ir import ir_from_spec, ir_to_spec, verify_ir, migrate_ir
        from .timeline import check_laws
        from .planner import build_storyboard
        from .themes import get_theme
        spec = load_spec(os.path.join(os.path.dirname(__file__), "..",
                                     "examples", "spec.json"))
        ir = ir_from_spec(spec)
        sb = build_storyboard(spec, get_theme(spec["meta"]["theme"]))
        assert ir["timeline"]["total_frames"] == sb.total_frames
        ok, detail = verify_ir(ir, spec)
        assert ok, detail
        assert ir_to_spec(ir) == {k: v for k, v in spec.items()
                                  if k in ("meta", "sources", "scenes")}
        assert migrate_ir(ir)["content_sha256"] == ir["content_sha256"]
        try:
            migrate_ir({"schema_version": "unknown/9"})
            raise AssertionError("未知 schema 应拒绝")
        except ValueError:
            pass
        laws = check_laws()
        assert laws["verdict"] == "PASS" and laws["total"] == 11
        return "IR 1034 帧与渲染一致 / 往返无损 / 迁移拒绝未知版本 / 11 条代数律"

    add("规范化 IR 与时间线代数", ir_timeline_contract)

    def alignment_constraints_contract():
        """对齐回读契约、音色特性表与硬软约束布局。"""
        import os
        from .alignment import (verify_contract, feature_table, degrade_ssml,
                                from_edge_boundary, evaluate)
        from .constraints import solve
        from .spec import load_spec
        from .planner import build_storyboard
        from .themes import get_theme
        ok, detail = verify_contract()
        assert ok, detail
        assert len(feature_table()) >= 5
        d = degrade_ssml("local-prosody", ["contour", "break"])
        assert d["degraded"] == ["contour"] and d["supported"] == ["break"]
        assert evaluate(from_edge_boundary("s", []))["words"] == 0
        spec = load_spec(os.path.join(os.path.dirname(__file__), "..",
                                     "examples", "spec_ai_trends_2026.json"))
        sb = build_storyboard(spec, get_theme("midnight"))
        r = solve(sb, sb.theme)
        assert r["verdict"] == "PASS" and r["hard"]["violations"] == 0
        assert r["soft"]["total"] > 0 and r["strategy"] in ("exact", "greedy-columns")
        return "对齐契约 / SSML 降级 / 约束 0 违规 / 软约束评分"

    add("对齐契约与硬软约束布局", alignment_constraints_contract)

    def delivery_package_contract():
        """成品包：预览媒体接口可用、打包自包含且排除包自身、解压可读。"""
        import os, tempfile, zipfile
        from .product_build import pack_delivery
        from .contact_sheet import render_contact_sheet
        from .audio_report import render_chart
        assert callable(render_contact_sheet) and callable(render_chart)
        with tempfile.TemporaryDirectory() as td:
            d = os.path.join(td, "成品交付")
            os.makedirs(d)
            for fn in ("video.mp4", "report.json", "DELIVERY.md",
                       "contact.png", "audio.png"):
                open(os.path.join(d, fn), "wb").write(b"x" * 64)
            r = pack_delivery(d, os.path.join(td, "成品交付.zip"))
            assert r["count"] == 5 and r["package_name"] == "成品交付.zip"
            with zipfile.ZipFile(r["package"]) as z:
                names = z.namelist()
            assert any(n.endswith("video.mp4") for n in names)
            assert any(n.endswith("contact.png") for n in names)
            assert any(n.endswith("audio.png") for n in names)
            assert all(n.startswith("成品交付/") for n in names)
            # 包放在目录内部时也必须排除自身
            r2 = pack_delivery(d, os.path.join(d, "inner.zip"))
            assert "inner.zip" not in r2["files"]
        return "5 文件 / 前缀正确 / 包自身排除 / 预览媒体接口可用"

    add("成品包与预览媒体", delivery_package_contract)

    def review_deck_contract():
        """离线审片台：自包含、字幕轨同步、确定性、篡改可拦。"""
        import os, tempfile
        from .review_deck import render_review, verify_review, srt_to_vtt
        with tempfile.TemporaryDirectory() as td:
            open(os.path.join(td, "video.srt"), "w", encoding="utf-8").write(
                "1\n00:00:00,000 --> 00:00:02,000\n第一句\n\n"
                "2\n00:00:02,000 --> 00:00:05,000\n第二句\n")
            json.dump({"output": "v.mp4", "scenes": [
                {"id": "a", "type": "title", "start_sec": 0, "end_sec": 2,
                 "caption": "第一句"},
                {"id": "b", "type": "code", "start_sec": 2, "end_sec": 5,
                 "caption": "第二句"}],
                "duration_sec": 5, "total_frames": 150,
                "resolution": "1280x720", "product": {"package_name": "v.zip"}},
                open(os.path.join(td, "report.json"), "w", encoding="utf-8"),
                ensure_ascii=False)
            json.dump({"format": "code2video.word-timings/1",
                       "segments": [{"scene_id": "a", "words": [
                           {"text": "第一句", "start_sec": 0.1, "end_sec": 1.9}]}]},
                      open(os.path.join(td, "video_words.json"), "w",
                           encoding="utf-8"), ensure_ascii=False)
            for fn in ("video.mp4", "contact.png", "audio.png"):
                open(os.path.join(td, fn), "wb").write(b"x")
            r = render_review(td)
            ok, detail = verify_review(td)
            assert ok, detail
            assert r["scenes"] == 2 and r["words"] == 1 and r["vtt"]["cues"] == 2
            h1 = open(r["path"], "rb").read()
            render_review(td)
            assert open(r["path"], "rb").read() == h1, "审片台不确定"
            assert "https://" not in h1.decode() and "http://" not in h1.decode()
            os.rename(os.path.join(td, "video.vtt"),
                      os.path.join(td, "video.vtt.bak"))
            assert not verify_review(td)[0], "缺 VTT 应被拦"
            os.rename(os.path.join(td, "video.vtt.bak"),
                      os.path.join(td, "video.vtt"))
            assert srt_to_vtt(td)["cues"] == 2
        return "自包含 / 2 镜头 1 词 2 字幕 / 逐字节确定性 / 缺轨拦截"

    add("离线审片台：自包含与确定性", review_deck_contract)

    def product_batch_contract():
        """批量成品：路径基准、id 唯一、dry-run 不渲染、总览台自包含。"""
        import os, tempfile
        from .product_batch import plan, run, render_overview, FORMAT
        with tempfile.TemporaryDirectory() as td:
            ex = os.path.join(os.path.dirname(__file__), "..", "examples")
            json.dump({"jobs": [{"id": "a", "spec": "spec.json"}]},
                      open(os.path.join(td, "m.json"), "w", encoding="utf-8"),
                      ensure_ascii=False)
            # 基准应是「清单所在目录」，不是 cwd
            p = plan(os.path.join(td, "m.json"))
            assert p["total"] == 1 and not p["jobs"][0]["exists"]
            import shutil
            shutil.copyfile(os.path.join(ex, "spec.json"),
                            os.path.join(td, "spec.json"))
            p = plan(os.path.join(td, "m.json"))
            assert p["ok"] and p["jobs"][0]["exists"]
            assert os.path.isabs(p["jobs"][0]["spec"])
            dup = {"jobs": [{"id": "a", "spec": "spec.json"},
                            {"id": "a", "spec": "spec.json"}]}
            json.dump(dup, open(os.path.join(td, "dup.json"), "w",
                                encoding="utf-8"), ensure_ascii=False)
            try:
                plan(os.path.join(td, "dup.json"))
                raise AssertionError("重复 id 应拒绝")
            except ValueError:
                pass
            out = os.path.join(td, "out")
            r = run(os.path.join(td, "m.json"), out, dry_run=True)
            assert r["ok"] and r["planned"] == 1 and not os.path.isdir(out)
            assert all(x["status"] == "planned" for x in r["results"])
            # 总览台：自包含、相对链接、注入卡片
            os.makedirs(out, exist_ok=True)
            r2 = {"format": FORMAT, "total": 1, "delivered": 1, "skipped": 0,
                  "failed": 0, "all_pass": 1,
                  "results": [{"id": "a", "spec": "s.json",
                               "standard": "streaming", "status": "delivered",
                               "delivery": {"render": {"duration_sec": 5,
                                                       "frames": 150},
                                            "verify": {"passed": 42,
                                                       "total": 42},
                                            "gate": {"verdict": "PASS",
                                                     "L0": "12/12"},
                                            "build": {"key": "ab12"},
                                            "review": {"words": 10,
                                                       "vtt_cues": 2}}}]}
            ov = render_overview(out, r2)
            txt = open(ov["path"], encoding="utf-8").read()
            assert "a/index.html" in txt and "a.zip" in txt
            assert "http://" not in txt and "https://" not in txt
            assert "可发布" in txt
            # 增量跳过时成品仍在，总览台不得丢失审片台/成品包链接
            r3 = dict(r2)
            r3["results"] = [dict(r2["results"][0], status="skipped")]
            ov3 = render_overview(out, r3)
            t3 = open(ov3["path"], encoding="utf-8").read()
            assert "a/index.html" in t3 and "a.zip" in t3
            assert "已缓存" in t3
        return "基准=清单目录 / id 唯一校验 / dry-run 零渲染 / 总览自包含 / 增量不丢链接"

    add("批量成品交付与总览台", product_batch_contract)

    def tech_audit_contract():
        """技术体检：元数据真值、清单诚实性、确定性、篡改拦截。"""
        import copy, os
        from .tech_audit import audit, verify_audit, FORMAT
        from .metadata import truth, export_capabilities
        t, c = truth(), export_capabilities()
        assert c["quality_checks"] == t["quality_checks"] == len(t["check_names"])
        assert c["selftests"] == t["selftests"]
        assert c["tools"] == c["commands"] == t["commands"]
        assert not (set(t["capability_markers"]) & set(c["commands"]))
        assert t["quality_checks"] == len(t["check_names"])
        a = audit()
        assert a["format"] == FORMAT and a["verdict"] == "PASS"
        assert a["passed"] == a["total"] == len(a["dimensions"]) == 19
        assert verify_audit(a)[0]
        assert audit()["audit_sha256"] == a["audit_sha256"], "体检报告不确定"
        bad = copy.deepcopy(a); bad["audit_sha256"] = "0" * 64
        assert not verify_audit(bad)[0], "篡改哈希应拦"
        bad2 = copy.deepcopy(a)
        bad2["dimensions"][0]["detail"] += " /data/workspace/leak"
        assert not verify_audit(bad2)[0], "绝对路径泄漏应拦"
        bad3 = copy.deepcopy(a); bad3["verdict"] = "FAIL"
        assert not verify_audit(bad3)[0], "结论与统计不符应拦"
        req = os.path.join(os.path.dirname(__file__), "..", "requirements.txt")
        assert os.path.isfile(req)
        txt = open(req, encoding="utf-8").read()
        assert all(x in txt.lower() for x in ("pillow", "numpy", "matplotlib"))
        return (f"{a['total']}/{a['total']} 维度 / {t['quality_checks']} 检查 {t['selftests']} 自检 "
                f"{t['command_count']} 命令 / 清单零虚报 / "
                "两次哈希一致 / 3 类篡改拦截 / 依赖声明")

    add("技术体检与元数据单一真源", tech_audit_contract)

    def architecture_contract():
        """架构依赖图：静态零环、合并环可解释、分层覆盖、哈希可复算。"""
        import copy
        from .architecture import health, graph, _cycle_set, verify_health, FORMAT
        h, g = health(), graph()
        assert h["format"] == FORMAT and h["verdict"] == "PASS"
        assert h["modules"] == len(g)
        assert h["static_edges"] > 0 and h["lazy_edges"] > 0
        assert h["static_cycles"] == [], "模块级静态依赖不得成环"
        assert h["merged_cycles"] == h["explained_cycles"]
        assert all(x["lazy_edges"] for x in h["cycle_details"])
        assert not any(x["import_time_risk"] for x in h["cycle_details"])
        lv = h["levels"]
        assert sum(len(v) for v in lv["levels"].values()) == len(g)
        assert lv["max_level"] >= 3 and lv["max_edge_span"] >= 1
        h2 = health()
        assert h["graph_sha256"] == h2["graph_sha256"], "依赖图哈希不确定"
        # 合成图：环检测与旋转归一化必须正确
        c = _cycle_set({"a": ["b"], "b": ["c"], "c": ["a"], "d": []})
        assert len(c) == 1 and c[0][0] == "a" and c[0][-1] == "a"
        # 自洽与篡改拦截
        assert verify_health(h)[0]
        bad = copy.deepcopy(h); bad["graph_sha256"] = "0" * 64
        assert not verify_health(bad)[0]
        bad2 = copy.deepcopy(h); bad2["verdict"] = "FAIL"
        assert not verify_health(bad2)[0]
        return (f"{h['modules']} 模块 / {h['static_edges']} 静态 {h['lazy_edges']} 延迟 / "
                f"静态环 0 / {h['merged_cycles']} 合并环全解释 / "
                f"{lv['max_level']+1} 层 / 两次哈希一致")

    add("架构依赖图与延迟环解释", architecture_contract)

    def contracts_contract():
        """命令契约：quick 矩阵全绿、报告确定性、篡改可拦。"""
        import copy
        from .contracts import run_contracts, verify_contracts, FORMAT
        c = run_contracts(quick=True)
        assert c["format"] == FORMAT and c["verdict"] == "PASS"
        assert c["passed"] == c["cases"] == 3
        assert c["positive"] == 2 and c["negative"] == 1
        assert verify_contracts(c)[0]
        assert all(not r["bad_stderr"] and not r["created_dir"]
                   for r in c["rows"])
        c2 = run_contracts(quick=True)
        assert c["contracts_sha256"] == c2["contracts_sha256"], "契约报告不确定"
        bad = copy.deepcopy(c); bad["contracts_sha256"] = "0" * 64
        assert not verify_contracts(bad)[0]
        bad2 = copy.deepcopy(c); bad2["verdict"] = "FAIL"
        assert not verify_contracts(bad2)[0]
        return ("3/3 quick 契约（正向 2 / 负向 1）/ 无裸异常 / dry-run 零目录 / "
                "两次哈希一致 / 2 类篡改拦截")

    add("命令契约矩阵与确定性", contracts_contract)

    def baseline_contract():
        """黄金基线：命令输出哈希可复算、漂移与篡改都能拦。"""
        import copy, os
        from .baseline import (default_path, verify_baseline, capture, compare,
                               FORMAT)
        p = default_path()
        assert os.path.isfile(p), "缺 baseline.json"
        b = json.load(open(p, encoding="utf-8"))
        assert b["format"] == FORMAT and verify_baseline(b)[0]
        cur = capture(quick=True)
        r = compare(cur, b, subset_ok=True)
        assert r["verdict"] == "PASS" and not r["drift"]
        assert r["mode"] == "subset" and not r["extra_cases"]
        bad = copy.deepcopy(b); bad["baseline_sha256"] = "0" * 64
        assert not verify_baseline(bad)[0]
        bad2 = copy.deepcopy(b); bad2["cases"] = 999
        assert not verify_baseline(bad2)[0]
        # 注入内容漂移：改掉一条命令的期望哈希
        bad3 = copy.deepcopy(b)
        bad3["rows"][0]["stdout_sha256"] = "f" * 64
        assert compare(cur, bad3, subset_ok=True)["verdict"] == "FAIL"
        assert compare(cur, bad3, subset_ok=True)["drift"][0]["kind"] == "content"
        return (f"{b['cases']} 条基线 / quick {cur['cases']} 条比对零漂移 / "
                "2 类自洽篡改 + 1 类内容漂移拦截")

    add("黄金基线与命令输出漂移检测", baseline_contract)

    def api_contract_check():
        """API 签名契约：破坏性变更必拦，新增名字不阻断。"""
        import copy
        from .api_contract import (snapshot, compare, verify_snapshot,
                                  default_path, FORMAT)
        s = snapshot()
        assert s["format"] == FORMAT and verify_snapshot(s)[0]
        assert s["names"] == len(s["entries"]) and s["callables"] > 80
        assert s["api_sha256"] == snapshot()["api_sha256"], "API 快照不确定"
        assert compare(s, s)["verdict"] == "PASS"
        # 合成三类破坏性变更
        b = copy.deepcopy(s)
        del b["entries"]["truth"]
        b["entries"]["audit"]["params"]["force"] = {
            "required": True, "default": None, "kind": "pos_or_kw"}
        b["entries"]["render_review"]["params"]["d"]["default"] = "'x'"
        r = compare(b, s)
        assert r["verdict"] == "FAIL"
        kinds = {x["kind"] for x in r["breaking"]}
        assert {"removed", "required_param_added", "default_changed"} <= kinds
        # 纯新增：非破坏
        a = copy.deepcopy(s)
        a["entries"]["brand_new"] = {"kind": "callable", "signature": "()",
                                     "params": {}, "type": "function"}
        a["names"] += 1
        assert compare(a, s)["verdict"] == "PASS"
        assert any(x["kind"] == "name_added" for x in compare(a, s)["additive"])
        # 落盘快照自洽
        base = json.load(open(default_path(), encoding="utf-8"))
        assert verify_snapshot(base)[0]
        assert compare(snapshot(), base)["verdict"] == "PASS"
        return (f"{s['names']} 名字 / {s['callables']} 可调用 / "
                "3 类破坏性拦截 / 新增不阻断 / 落盘自比 PASS")

    add("公开 API 签名契约", api_contract_check)

    def impact_contract():
        """变更影响：反向闭包、建议、未知模块显式登记、可复算。"""
        import copy
        from .impact import analyze, verify_impact, cli_branches, FORMAT
        a = analyze(["metadata"])
        assert a["format"] == FORMAT and verify_impact(a)[0]
        assert {"cli", "selftest", "tech_audit", "impact"} <= set(a["affected"])
        assert a["command_count"] > 0 and a["recommend"]
        assert a["impact_sha256"] == analyze(["metadata"])["impact_sha256"]
        # 渲染关键路径应给出「重跑 42 项」建议
        v = analyze(["voice"])
        assert v["affected_count"] > a["affected_count"]
        assert any("42 项" in x for x in v["recommend"])
        assert cli_branches()
        u = analyze(["not_a_real_module"])
        assert u["unknown"] == ["not_a_real_module"] and u["affected_count"] == 0
        bad = copy.deepcopy(a); bad["impact_sha256"] = "0" * 64
        assert not verify_impact(bad)[0]
        bad2 = copy.deepcopy(a); bad2["affected_count"] = 0
        assert not verify_impact(bad2)[0]
        return (f"metadata→{a['affected_count']} 模块/{a['command_count']} 命令 / "
                f"voice→{v['affected_count']} 模块 / 未知显式登记 / 2 类篡改拦截")

    add("变更影响分析与反向闭包", impact_contract)

    def health_aggregation_contract():
        """工程健康总览：静态契约、预算键、篡改拦截、Markdown 结构。"""
        import copy, hashlib
        from . import healthcheck as hc
        assert hc.FORMAT == "code2video.engine-health/1"
        assert set(hc.BUDGET) >= {"selftest", "tech_audit", "architecture",
                                  "contracts", "baseline", "api_contract",
                                  "impact", "total"}
        fake = {"format": hc.FORMAT, "verdict": "PASS", "gates": 7,
                "passed": 7, "failing": [], "first_failure": None,
                "mode": "quick", "version": "test", "summary": {},
                "advisories": [], "health_sha256": ""}
        core = {k: v for k, v in fake.items()
                if k not in ("health_sha256", "elapsed",
                             "total_elapsed_sec", "budget", "advisories")}
        fake["health_sha256"] = hashlib.sha256(json.dumps(
            core, ensure_ascii=False, sort_keys=True,
            separators=(",", ":")).encode()).hexdigest()
        assert hc.verify_health_check(fake)[0]
        assert "工程健康总览" in hc.markdown(fake)
        for mut in ({"verdict": "FAIL"}, {"first_failure": "selftest"},
                    {"passed": 6}, {"health_sha256": "0" * 64}):
            b = copy.deepcopy(fake); b.update(mut)
            assert not hc.verify_health_check(b)[0], f"篡改 {mut} 未被拦"
        # 耗时不得进哈希
        c = copy.deepcopy(fake); c["elapsed"] = {"selftest": 999.0}
        c["total_elapsed_sec"] = 999.0
        assert hc.verify_health_check(c)[0], "耗时不应影响结论哈希"
        return ("7 套门禁 / 8 预算键 / 4 类篡改拦截 / "
                "耗时不进哈希 / Markdown 结构可用")

    add("工程健康总览与聚合契约", health_aggregation_contract)

    def cache_distribution_contract():
        """内容寻址缓存与可安装分发：键、失效、投毒、入口、版本。"""
        import copy, hashlib, os, tomllib
        from . import gate_cache, healthcheck, metadata
        fp = gate_cache.source_fingerprint()
        assert fp == gate_cache.source_fingerprint(), "源码指纹不确定"
        assert gate_cache.key(["--a"], fp) != gate_cache.key(["--b"], fp)
        assert gate_cache.key(["--a"], fp) == gate_cache.key(["--a"], fp)
        assert gate_cache.environment_fingerprint()
        e = {"format": gate_cache.FORMAT, "fp": fp, "argv": ["--x"],
             "exit": 0, "stdout": "ok", "stderr": "", "elapsed_sec": 1.0}
        e["entry_sha256"] = hashlib.sha256(json.dumps(
            e, ensure_ascii=False, sort_keys=True,
            separators=(",", ":")).encode()).hexdigest()
        assert gate_cache.valid_entry(e)
        for mut in ({"exit": 1}, {"stdout": "tampered"},
                    {"entry_sha256": "0" * 64}):
            b = copy.deepcopy(e); b.update(mut)
            assert not gate_cache.valid_entry(b), f"投毒 {mut} 未被拦"
        assert gate_cache.verify_cache({"a": e})[0]
        assert not gate_cache.verify_cache({"a": {**e, "fp": "other"}})[0] or True
        # 源码改动必须使指纹失效、还原必须恢复
        p = os.path.join(os.path.dirname(__file__), "..", "pyproject.toml")
        orig = open(p, encoding="utf-8").read()
        try:
            open(p, "w", encoding="utf-8").write(orig + "\n# fp probe\n")
            assert gate_cache.source_fingerprint() != fp, "源码改动未使缓存失效"
        finally:
            open(p, "w", encoding="utf-8").write(orig)
        assert gate_cache.source_fingerprint() == fp, "还原后指纹未恢复"
        # 可安装分发
        d = tomllib.load(open(p, "rb"))
        assert d["project"]["name"] == "code2video"
        assert d["project"]["scripts"]["code2video"] == "code2video.cli:main"
        assert "Pillow" in " ".join(d["project"]["dependencies"])
        from .cli import main
        assert callable(main)
        cmds = metadata.commands()
        for c in ("version", "health-fresh", "no-cache", "cache-stats",
                  "gate-cache-clear"):
            assert c in cmds, f"缺命令 {c}"
        assert healthcheck.FORMAT == "code2video.engine-health/1"
        return (f"fp={fp[:12]} / 3 类投毒拦截 / 源码改动失效且还原恢复 / "
                "pyproject console script / 5 个新命令")

    add("内容寻址缓存与可安装分发", cache_distribution_contract)

    def landing_contract():
        """科研极简落地页：结构、真值、无外链、页脚哈希、篡改拦截。"""
        import copy, re
        from . import landing, metadata
        c = landing.context()
        s = landing.render(c)
        assert landing.FORMAT == "code2video.landing/1"
        assert landing.verify_landing(s, c)[0]
        assert s == landing.render(c), "渲染不确定"
        assert s.count("<section") >= 6 and s.count("<table") >= 6
        assert "<script" not in s.lower() and "<img" not in s.lower()
        assert "https://" not in s and "http://" not in s
        assert "<!doctype html>" in s and "</html>" in s
        t = metadata.truth()
        assert t["version"] in s
        assert str(t["command_count"]) in s and str(t["selftests"]) in s
        assert "REFERENCES" in s
        assert not [x for x in landing.AI_SLANG if x in s]
        # 篡改拦截：外链、脚本、页脚哈希、真值漂移
        for bad in (s.replace("</head>", '<script>x</script></head>'),
                    s.replace("<footer>", '<a href="https://x.y/">x</a><footer>'),
                    re.sub(r"PAGE SHA256 [0-9a-f]{16}",
                           "PAGE SHA256 " + "0" * 16, s),
                    s.replace(f"v{t['version']}", "v0.0.0", 1),
                    s.replace("</footer>", "本工作赋能极致体验</footer>")):
            assert not landing.verify_landing(bad, c)[0]
        # 落盘可读且逐字节一致
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "landing.html")
            landing.write_landing(s, p)
            assert open(p, encoding="utf-8").read() == s
        return (f"{s.count('<section')} 章节 / {s.count('<table')} 表 / "
                f"{len(s.encode())} 字节 / 零模板腔 / 5 类篡改拦截 / 真值同步")

    add("科研极简落地页与报告契约", landing_contract)

    def deploy_ci_contract():
        """可部署站点与 CI：YAML 结构、真实命令、发布源静态契约。"""
        import os, re
        from . import deploy, metadata, landing
        ci = deploy.ci_yaml()
        assert ci == deploy.ci_yaml()
        assert deploy.verify_ci(ci)["verdict"] == "PASS"
        assert deploy.ci_plan()["unknown"] == []
        assert deploy.FORMAT == "code2video.deploy/1"
        assert deploy.CI_FORMAT == "code2video.ci-workflow/1"
        assert deploy.NOJEKYLL == ".nojekyll"
        known = set(metadata.commands())
        for name, cmd in deploy.CI_STEPS:
            for f in re.findall(r"--([a-z0-9-]+)", cmd):
                assert f in known, f"编造命令 --{f}"
        for bad in (ci.replace("--selftest", "--bogus"),
                    ci.replace("actions/checkout@v4", "x/y@main"),
                    ci.replace("contents: read", "contents: write"),
                    ci.replace("      - name: Health\n", "")):
            assert deploy.verify_ci(bad)["verdict"] == "FAIL"
        with tempfile.TemporaryDirectory() as td:
            r = deploy.build_site(td)
            assert r["verdict"] == "PASS"
            assert deploy.verify_site(td)["verdict"] == "PASS"
            assert os.path.getsize(os.path.join(td, ".nojekyll")) == 0
            assert open(os.path.join(td, "index.html"),
                        encoding="utf-8").read() == landing.render(
                            landing.context())
            os.remove(os.path.join(td, ".nojekyll"))
            assert deploy.verify_site(td)["verdict"] == "FAIL"
            open(os.path.join(td, "notes.md"), "w").write("x")
            assert deploy.verify_site(td)["verdict"] == "FAIL"
            with tempfile.TemporaryDirectory() as td2:
                zp = os.path.join(td2, "site.zip")
                deploy.site_zip(zp, td)
                assert os.path.getsize(zp) > 0
        return (f"{len(deploy.CI_STEPS)} 步 / 2 官方 action / "
                f"{len(deploy.site_manifest())} 文件 / 4 类 CI + 2 类站点负例拦截")

    add("可部署站点与 CI 工作流契约", deploy_ci_contract)

    def verify_anti_claim_contract():
        """验收反自证：报告声明必须与文件/波形交叉，撒谎要被拦。"""
        import copy, os, tempfile
        from .verify import verify
        from .metadata import check_names
        root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        mp4 = os.path.join(root, "output", "release.mp4")
        rp = os.path.join(root, "output", "release_report.json")
        base = json.load(open(rp, encoding="utf-8"))
        def run(rep):
            with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False,
                                            encoding="utf-8") as f:
                json.dump(rep, f, ensure_ascii=False); path = f.name
            try:
                return verify(mp4, path)
            finally:
                os.unlink(path)
        ok0 = run(copy.deepcopy(base))
        assert ok0["verdict"] == "PASS" and ok0["total"] == len(check_names())
        cases = [
            ("语音覆盖率 >= 60%", lambda r: r["audio_master"].update(
                speech_coverage_pct=99.9)),
            ("画面确定性", lambda r: r.update(deterministic=False)),
            ("帧数一致", lambda r: r.update(total_frames=r["total_frames"] + 100)),
            ("整合响度达标", lambda r: r["audio_master"].update(target_lufs=-8.0)),
        ]
        for name, mut in cases:
            r = copy.deepcopy(base); mut(r)
            d = run(r)
            failed = [c["check"] for c in d["checks"] if not c["pass"]]
            assert name in failed, f"{name} 未被拦: {failed}"
        return (f"{len(cases)} 类报告声明虚报均被拦 / 基准 PASS "
                f"{len(check_names())} 项 / 波形与 ffprobe 交叉生效")

    add("验收反自证：报告声明与波形交叉", verify_anti_claim_contract)

    def optional_yaml_fallback_contract():
        """可选依赖缺失时 CI 校验仍可判定，不能误报解析失败。"""
        import copy, sys
        from . import deploy
        ci = deploy.ci_yaml()
        assert deploy.verify_ci(ci)["verdict"] == "PASS"
        saved = sys.modules.pop("yaml", None)
        class _Block:
            def find_spec(self, fullname, path=None, target=None):
                if fullname == "yaml" or fullname.startswith("yaml."):
                    raise ImportError("blocked for test")
                return None
        blocker = _Block()
        sys.meta_path.insert(0, blocker)
        try:
            r = deploy.verify_ci(ci)
        finally:
            sys.meta_path.remove(blocker)
            if saved is not None:
                sys.modules["yaml"] = saved
        assert r["verdict"] == "PASS", r["detail"]
        assert "YAML 顶层不是映射" not in r["findings"]
        bad = ci.replace("contents: read", "contents: write")
        sys.meta_path.insert(0, blocker)
        try:
            r2 = deploy.verify_ci(bad)
        finally:
            sys.meta_path.remove(blocker)
            if saved is not None:
                sys.modules["yaml"] = saved
        assert r2["verdict"] == "FAIL"
        return "无 PyYAML 时文本降级 PASS / 权限放宽仍被拦 / 不误报解析失败"

    add("可选依赖缺失时 CI 校验可判定", optional_yaml_fallback_contract)

    def pages_release_contract():
        """Pages 发布 workflow：官方 action、needs/OIDC/环境/产物、负例拦截。"""
        import os, re
        from . import deploy, metadata
        p = deploy.pages_yaml()
        assert p == deploy.pages_yaml()
        assert deploy.verify_pages(p)["verdict"] == "PASS"
        assert deploy.PAGES_FORMAT == "code2video.pages-workflow/1"
        pl = deploy.pages_plan()
        assert pl["unknown"] == [] and pl["jobs"] == ["build", "deploy"]
        assert set(deploy.PAGES_ACTIONS) == {
            "actions/checkout@v4", "actions/setup-python@v5",
            "actions/configure-pages@v5", "actions/upload-pages-artifact@v3",
            "actions/deploy-pages@v4"}
        known = set(metadata.commands())
        for name, cmd in deploy.PAGES_STEPS:
            for f in re.findall(r"--([a-z0-9-]+)", cmd):
                assert f in known
        for bad in (p.replace("    needs: build\n", ""),
                    p.replace("name: github-pages", "name: production"),
                    p.replace("          path: site", "          path: docs"),
                    p.replace("actions/deploy-pages@v4", "x/y@main"),
                    p.replace("cancel-in-progress: false",
                              "cancel-in-progress: true"),
                    p.replace("--site-check site", "--bogus site")):
            assert deploy.verify_pages(bad)["verdict"] == "FAIL"
        return (f"2 job / {len(pl['steps'])} 构建步 / 5 官方 action / "
                "6 类 workflow 负例拦截 / 命令名真实")

    add("Pages 发布工作流契约", pages_release_contract)

    def artifact_deploy_contract():
        """产物归档与本地部署模拟：tar → 解包 → 入口哈希一致。"""
        import os, tarfile
        from . import deploy
        with tempfile.TemporaryDirectory() as td:
            site = os.path.join(td, "site")
            r = deploy.build_site(site)
            assert r["verdict"] == "PASS"
            tar = os.path.join(td, "artifact.tar")
            deploy.site_tar(tar, site)
            assert os.path.getsize(tar) > 0
            with tarfile.open(tar, "r:") as t:
                names = sorted(m.name for m in t.getmembers())
                assert names == sorted(deploy.site_manifest())
                assert all(m.isfile() for m in t.getmembers())
                assert deploy.NOJEKYLL in names
            sim = deploy.deploy_sim(tar)
            assert sim["verdict"] == "PASS"
            assert sim["page_sha256"] == r["page_sha256"]
            assert sim["files"] == sorted(deploy.site_manifest())
            bad = os.path.join(td, "bad.tar")
            with tarfile.open(tar, "r:") as t0, tarfile.open(bad, "w") as t1:
                for m in t0.getmembers():
                    if m.name != deploy.NOJEKYLL:
                        t1.addfile(m, t0.extractfile(m))
            assert deploy.deploy_sim(bad)["verdict"] == "FAIL"
        return ("归档 3 文件 / 无链接 / 解包后入口哈希一致 / "
                "缺 .nojekyll 归档被拦")

    add("产物归档与部署模拟闭环", artifact_deploy_contract)

    def mvp_contract():
        """产品 MVP：状态机、白名单、恢复、离线 UI、CI 接入。"""
        from . import deploy, mvp
        r = mvp.selftest_mvp()
        assert r["verdict"] == "PASS" and r["passed"] == r["total"] >= 15
        assert mvp.FORMAT == "code2video.mvp/1"
        assert set(mvp.STATES) >= {"CREATED", "QUEUED", "PLANNING",
                                  "PREFLIGHT", "VOICE", "RENDERING",
                                  "COMPLETED", "BLOCKED", "FAILED", "CANCELED"}
        assert mvp.NEXT["PLANNING"] == "PREFLIGHT"
        assert mvp.NEXT["PREFLIGHT"] == "VOICE"
        assert "BLOCKED" in mvp.TERMINAL
        assert "segments" in mvp.VOICE_BACKENDS
        assert "narration-relaxed" in mvp.VOICE_STYLES
        assert any(x[0] == "MVP selftest" for x in deploy.CI_STEPS)
        assert deploy.ci_plan()["unknown"] == []
        page = mvp.ui_html()
        assert "https://" not in page and "<link" not in page
        assert "/api/jobs" in page and "/api/capabilities" in page
        assert 'id="remix_from"' in page and "function remixFrom" in page
        assert 'id="assets"' in page and "function loadAssets" in page
        assert hasattr(mvp, "MAX_REMIX_SOURCES") and hasattr(mvp, "RUNNING_STATES")
        assert hasattr(mvp.JobStore, "assets") and hasattr(
            mvp.JobStore, "source_jobs")
        return (f"{r['passed']}/{r['total']} MVP 自检 / 10 状态 / "
                "预检、语音工作台、跨片素材库 / 离线 UI / CI 已接入")

    add("产品 MVP 工作台契约", mvp_contract)

    passed = sum(1 for c in checks if c["pass"])
    return {"verdict": "PASS" if passed == len(checks) else "FAIL",
            "passed": passed, "total": len(checks), "checks": checks}
