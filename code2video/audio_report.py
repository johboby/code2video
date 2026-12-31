"""音频质量仪表盘：把「有语音 / 韵律起伏 / 停顿 / 配乐躲避」画成一张可审计的图。"""

from __future__ import annotations

import json
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from scipy.signal import spectrogram

from .audio import SR
from .verify import _decode

plt.rcParams["font.sans-serif"] = ["WenQuanYi Micro Hei", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False


def render_chart(mp4: str, report_path: str, out_png: str,
                 wav: str | None = None) -> str:
    rep = json.load(open(report_path, encoding="utf-8"))
    q = rep.get("audio_master", {})
    wav_path = wav or rep.get("audio", {}).get("path")
    if not wav_path or not os.path.isfile(wav_path):
        wav_path = os.path.splitext(mp4)[0] + ".wav"
    x = _decode(wav_path) if os.path.isfile(wav_path) else _decode(mp4)
    dur = len(x) / SR
    t = np.arange(len(x)) / SR
    segs = q.get("segments", [])

    fig = plt.figure(figsize=(15, 10), facecolor="#0d1117")
    gs = fig.add_gridspec(4, 1, height_ratios=[1.0, 1.35, 1.0, 0.85], hspace=0.52)
    axc = "#c9d4e8"

    def style(ax, title):
        ax.set_facecolor("#131a26")
        ax.set_title(title, color=axc, fontsize=11, loc="left", pad=6)
        ax.tick_params(colors="#8b9bb8", labelsize=8)
        for sp in ax.spines.values():
            sp.set_color("#2b3852")
        ax.set_xlim(0, dur)
        ax.grid(alpha=0.18, color="#5b6b8c", linewidth=0.5)

    # 1) 波形 + 镜头边界
    ax = fig.add_subplot(gs[0]); style(ax, "① 成片波形 · 竖线为镜头切点")
    ax.plot(t, x, color="#6ea8ff", linewidth=0.28, alpha=0.85)
    for s in rep.get("scenes", [])[1:]:
        ax.axvline(s["start_sec"], color="#ffb86c", alpha=0.35, linewidth=0.8)
    ax.set_ylabel("振幅", color=axc, fontsize=9)
    ax.set_yticks([])

    # 2) 语谱图：共振峰轨迹与谐波结构直观可见
    ax = fig.add_subplot(gs[1]); style(ax, "② 语谱图 · 可见声调谐波与共振峰轨迹")
    f, tt, S = spectrogram(x, SR, nperseg=1024, noverlap=768)
    mask = f <= 6000
    P = 10 * np.log10(S[mask] + 1e-12)
    ax.pcolormesh(tt, f[mask], P, shading="auto", cmap="magma",
                  vmin=P.max() - 48, vmax=P.max(), rasterized=True)
    ax.set_ylabel("Hz", color=axc, fontsize=9)
    ax.set_ylim(0, 6000)

    # 3) 短时 RMS 与旁白段
    ax = fig.add_subplot(gs[2]); style(ax, "③ 短时能量 · 绿色为旁白区间（起伏=韵律，谷底=停顿）")
    hop = int(0.02 * SR)
    e = np.array([np.sqrt(np.mean(x[i:i + hop] ** 2))
                  for i in range(0, len(x) - hop, hop)])
    te = np.arange(len(e)) * hop / SR
    ax.fill_between(te, e, color="#4f7fd4", alpha=0.55, linewidth=0)
    for s in segs:
        ax.axvspan(s["start_sec"], s["end_sec"], color="#3ddc97", alpha=0.13)
    ax.set_ylabel("RMS", color=axc, fontsize=9)
    ax.set_xlabel("秒", color=axc, fontsize=9)

    # 4) 每镜头旁白覆盖率条
    ax = fig.add_subplot(gs[3]); style(ax, "④ 逐镜头旁白落位 · 灰底为镜头，蓝条为语音")
    scenes = rep.get("scenes", [])
    for i, sc in enumerate(scenes):
        y = len(scenes) - 1 - i
        ax.barh(y, sc["end_sec"] - sc["start_sec"], left=sc["start_sec"],
                height=0.62, color="#2b3852")
    for i, sc in enumerate(scenes):
        y = len(scenes) - 1 - i
        for s in segs:
            if s["scene_id"] == sc["id"]:
                ax.barh(y, s["end_sec"] - s["start_sec"], left=s["start_sec"],
                        height=0.62, color="#6ea8ff")
    ax.set_yticks(range(len(scenes)))
    ax.set_yticklabels([scenes[len(scenes) - 1 - i]["id"] for i in range(len(scenes))],
                       fontsize=7)
    ax.set_xlabel("秒", color=axc, fontsize=9)

    fig.suptitle(
        f"音频质量仪表盘  ·  {q.get('backend','?')}  ·  "
        f"{q.get('speech_coverage_pct','?')}% 语音覆盖  ·  "
        f"{q.get('integrated_lufs','?')} LUFS  ·  "
        f"{q.get('true_peak_db','?')} dBTP  ·  "
        f"音频确定性 {rep.get('audio_deterministic','?')}",
        color="white", fontsize=13, y=0.985)
    os.makedirs(os.path.dirname(os.path.abspath(out_png)) or ".", exist_ok=True)
    fig.savefig(out_png, dpi=130, facecolor=fig.get_facecolor())
    plt.close(fig)
    return os.path.abspath(out_png)
