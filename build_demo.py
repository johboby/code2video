"""工程内编排 API 示例：片段复用 + 批量要点 + 自动验收。

    python build_demo.py
"""
from code2video import Composition

# 可复用片段：能 include 到任意视频
intro = (Composition()
         .title("片段复用", subtitle="同一段开头，多处使用", kicker="REUSABLE")
         .text("画面是时间的函数"))

video = (Composition("编程式编排演示", theme="paper", bpm=112)
         .include(intro)
         .each(["要点一", "要点二", "要点三"],
               lambda p, i: ("text", {"caption": p, "headline": p}))
         .chart(labels=["改前", "改后"], values=[135, 6], caption="出片快了很多")
         .recap(points=["可复用", "可编排", "可验收"]))

if __name__ == "__main__":
    video.save("examples/composition_spec.json")
    video.render("output/demo_composition.mp4", cache_dir=".cache_demo",
                 report="output/demo_composition_report.json")
    print("verify:", video.verify("output/demo_composition.mp4",
                                  "output/demo_composition_report.json")["verdict"])
