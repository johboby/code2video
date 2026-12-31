# code2video v1.9.8 · Video as Code 编排引擎

**在线阅读**：[GitHub](https://github.com/johboby/code2video) ｜ [Gitee](https://gitee.com/deepcy/code2video) ｜ [GitCode](https://gitcode.com/a313136031/code2video)
**详细文档**：[docs/index.md](docs/index.md)

![GitHub](https://img.shields.io/badge/GitHub-johboby-181717?logo=github) ![Gitee](https://img.shields.io/badge/Gitee-deepcy-C71D23?logo=gitee) ![GitCode](https://img.shields.io/badge/GitCode-a313136031-0096FF) ![License](https://img.shields.io/badge/License-MIT-green)


写清楚**想要什么视频**，它替你安排镜头、旁白、字幕、配乐并出片。
纯本地、纯离线、帧级确定性：不需要浏览器、不需要云 API、不需要大模型密钥。

同一套引擎可复用到教程讲解、代码解读、数据周报、产品发布、版本更新、
概念科普、素材展示等场景，也支持自定义画面类型与编程式编排。

## 三种自定义方式

| 方式 | 适合 | 入口 |
| --- | --- | --- |
| **写需求** | 只想描述内容，不想碰镜头 | `--brief`（JSON / YAML / 中文大白话） |
| **写程序** | 要复用片段、批量展开、条件编排 | `from code2video import Composition` |
| **写分镜** | 要逐帧精确控制 | `--spec`（分镜 DSL） |

三种方式最终汇入同一条渲染与验收链路，产物格式、质量检查完全一致。

```bash
cd code2video
pip install pillow pygments numpy scipy       # 可选：pypinyin / edge-tts / matplotlib

# 1. 一键生成可改的工程
python -m code2video --init my_video --recipe tutorial

# 2. 先看编排说明，再出片
python -m code2video --presets
python -m code2video --brief examples/briefs/自然语言_缓存教程.txt --plan
python -m code2video --brief examples/briefs/自然语言_缓存教程.txt \
  --out output/a.mp4 --report output/a_report.json --cache-dir .cache

# 3. 验收（42 项硬检查，失败返回非零）
python -m code2video --verify output/a.mp4 --report output/a_report.json

# 4. 审片 / 自检
python -m code2video --contact-sheet --out output/a.mp4 --report output/a_report.json
python -m code2video --selftest
```

## 需求简写（brief）

结构化 JSON、极简 YAML、中文自然语言三种写法都支持，无需模型或联网。

```text
# 用三句话讲清缓存
副标题：给新同事的入门说明
时长：28秒
风格：轻快
意图：教程

要点：
- 缓存命中的帧不用重新画
- 改一个分镜只重渲一个镜头
- 整条片子由一份配置决定

指标：命中率 90%，加速 23 倍
```

常用字段：`title` `subtitle` `duration` `tone`（轻快/专业/沉稳/活泼）`audience`
`recipe` `points` `code` `images` `chart` `metrics` `flow` `compare` `scenes`
`music` `theme` `bpm` `fps` `voice_f0` `voice_rate`。

### 模板继承与变量

品牌片头、语气、受众写一次，多个需求复用，只改差异：

```json
// examples/templates/品牌片头.json
{"vars": {"brand": "元宝实验室", "series": "工程周报"},
 "kicker": "${brand}  /  ${series}", "tone": "专业", "duration": 24}
```

```json
// examples/briefs/周报_继承.json
{"extends": "../templates/品牌片头.json",
 "title": "${series}：渲染吞吐", "recipe": "data_report",
 "points": ["并行渲染把吞吐推到${brand}新高"],
 "+points": ["下一阶段接入词级字幕对齐"]}
```

`extends` 支持多级（上限 6）与成环检测；`vars` 与顶层标量都能作为 `${变量}`；
`+points` 之类键表示在父列表后追加。相对素材路径仍以**子需求文件**所在目录为准，
方便模板跨项目复用。

展开过程自动完成：**选配方 → 生成镜头 → 口语化旁白 → 分配时长 →
按旁白长度校正镜头 → 主题/配乐/语音参数 → 校验**。
用户给了素材但配方没用到时会自动补镜；目标时长会按语音覆盖率自动收敛，
避免「画面很长、话很少」的拖沓节奏。

```bash
python -m code2video --brief 需求.txt --plan              # 审分镜，纯 JSON 输出
python -m code2video --brief 需求.txt --emit-plan p.json  # 导出展开后的完整 spec
python -m code2video --brief 需求.txt --recipe changelog  # 命令行覆盖配方
```

## 场景配方

`python -m code2video --presets` 查看全部，共 8 类：

| 配方 | 镜头序列 |
| --- | --- |
| `tutorial` | 封面 → 逐条要点 → 可选代码 → 回顾 |
| `code_walkthrough` | 封面 → 逐行代码 → 真实运行 → 要点 → 回顾 |
| `data_report` | 封面 → 图表 → 指标 → 要点 → 回顾 |
| `product_launch` | 封面 → 主张 → 指标 → 素材 → 卖点 → 回顾 |
| `changelog` | 封面 → 前后对比 → 指标 → 变更点 → 回顾 |
| `explainer` | 封面 → 流程 → 定义 → 数据 → 回顾 |
| `showcase` | 封面 → 多图运动 → 指标 → 回顾 |
| `custom` | 按 `brief.scenes` 原样编排（可含插件场景） |

不写 `recipe` 时按需求内容自动推断。新增配方只需在 `presets.py` 加一个 build 函数。

配方负责骨架，但**任何配方下都可以用 `brief.scenes` 追加自定义镜头**
（插到「要点回顾」之前），因此不必为了加一格画面就切到 `custom`。
`custom` 配方则是完全按 `scenes` 原样编排。

## 编程式编排

片段可复用到任意视频，支持批量展开与重复：

```python
from code2video import Composition

intro = (Composition()
         .title("片段复用", subtitle="同一段开头多处使用")
         .text("画面是时间的函数"))

video = (Composition("季度汇报", theme="midnight", bpm=104)
         .include(intro)
         .each(["成本下降", "命中率提升", "出片更快"],
               lambda p, i: ("text", {"caption": p, "headline": p}))
         .chart(labels=["改前", "改后"], values=[135, 6], caption="出片快了很多")
         .recap(points=["可复用", "可编排", "可验收"]))

video.save("spec.json")
video.render("report.mp4", cache_dir=".cache", report="report.json")
print(video.verify("report.mp4", "report.json")["verdict"])
```

`add()` 不显式给时长时，会按旁白长度自动定时长；未写字幕/旁白时按画面类型补齐。
便捷方法：`title` `text` `code` `terminal` `chart` `flow` `compare` `metric`
`image` `recap` `source` `role` `include` `each` `repeat`；
`add(..., speaker="嘉宾")` 给镜头指定说话人，`.role("嘉宾", f0=208, style="bright")`
定义音色。`from_spec()` / `from_brief()` 可把已有分镜或需求转成可继续编排的对象。

## 自定义画面类型

```python
# custom_scenes/quote.py
from code2video import define_scene
from code2video.renderer_compat import load_font, put

@define_scene("quote", description="大字引言")
def draw_quote(scene, local, sb):
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (sb.width, sb.height), sb.theme.bg)
    d = ImageDraw.Draw(img)
    text = scene.props.get("quote", "")
    f = load_font(int(sb.height * 0.07), mono=False)
    put(d, ((sb.width - d.textlength(text, font=f)) / 2, sb.height * 0.42),
        text, f, sb.theme.fg)
    return img
```

```bash
python -m code2video --brief examples/briefs/自定义画面.json \
  --plugins examples/plugins --out output/quote.mp4
```

注册后 `quote` 即可作为 `type` 出现在 brief / spec / 编排 API 里，
旁白、字幕、转场、缓存、验收整套链路自动生效。

## 工程质量体检（v1.3–1.9 · 不产视频）

`--tech-audit` 把「成片质量门禁」的思路搬到工程自身：纯离线、不渲染、不碰成片，
八个维度可复算，任一失败退出码 2。

```bash
python -m code2video --tech-audit                     # 全量报告（含逐维 findings）
python -m code2video --tech-audit-out audit.json      # 落盘并复算哈希
python -m code2video --architecture                  # 架构依赖图健康报告
python -m code2video --contracts                     # 完整命令契约矩阵（无渲染）
python -m code2video --baseline-check                # 命令输出内容是否漂移
python -m code2video --api-check                     # 公开 API 有无破坏性签名变更
python -m code2video --impact voice,renderer         # 改这些模块会波及哪些命令
python -m code2video --health                       # 一次聚合 7 套门禁为单一结论
python -m code2video --health-out health.json --health-report HEALTH.md
python -m code2video --health-fresh                 # 强制重跑，忽略整体结论缓存
python -m code2video --cache-stats                 # 缓存命中/失效/节省时间
python -m code2video --gate-cache-clear            # 一键清空两级缓存
python -m code2video --version                     # 版本与能力真值摘要
python -m code2video --landing-out landing.html     # 生成科研极简落地页
python -m code2video --landing-check                # 核对页面与真值同步
python -m code2video --site-out site                  # 生成可部署发布源目录
python -m code2video --site-check site               # 核对发布源契约
python -m code2video --site-zip site.zip --site-out site
python -m code2video --ci-scaffold .github/workflows/code2video.yml
python -m code2video --ci-check .github/workflows/code2video.yml
python -m code2video --pages-scaffold .github/workflows/pages.yml
python -m code2video --pages-check .github/workflows/pages.yml
python -m code2video --site-tar site.tar          # Pages 归档等价物
python -m code2video --deploy-sim site.tar        # 本地解包核对
python -m code2video --serve                       # 产品 MVP 工作台
python -m code2video --mvp-selftest                # 无渲染自检
```

发布 workflow 在 `main` 的 push 上生成站点、上传产物并部署到 GitHub Pages；
仓库需一次性在 Settings → Pages → Build and deployment → Source 选
「GitHub Actions」。

### 产品工作台（`--serve`）

填需求排队出片，状态机 `CREATED → QUEUED → PLANNING → PREFLIGHT → VOICE →
RENDERING → COMPLETED`，`BLOCKED` 表示输入问题被前置门禁拦下（与执行异常
`FAILED` 区分），任何 error 都不浪费一次渲染。产物区可浏览器内预览、下载成品包、
查看验收报告与逐句配音清单。

- **改一版**：`remix_from`（12 位任务 id）从单支成片反推重排；`remix_pick`
  指定镜头 id，`remix_repeat` 重复；谱系随 `spec.meta.provenance` 落进新片报告。
- **跨片素材库**：`GET /api/assets` 给出已交付成片的脱敏索引（标题、镜头数、
  时长、画幅、帧率、代数、验收），UI 可依次选最多 4 支，提交 `remix_sources`
  数组跨片拼镜头；`remix_picks` 按源任务指定镜头。清单由服务端生成，源任务、
  镜头 id、源数与重复都经接入层校验；画幅/帧率不一致由 `remix()` 拒绝并给中文原因。
- **重混无需要点**：内容全来自源片时 `points` 可为空；新建片仍必须给。
- **取消语义**：排队中可取消；已进入 PLANNING / PREFLIGHT / VOICE / RENDERING
  的任务 `DELETE /api/jobs/{id}` 返回 409 与中文原因，不给「已取消但仍在出片」的假状态。

`--mvp-selftest` 做无渲染自检（61 项）。

| 维度 | 检查 |
| --- | --- |
| 模块导入完整性 | 全部模块可导入；`__main__` 入口副作用显式登记 |
| 静态卫生与导入遮蔽 | AST 全解析；`_main` 作用域内分支导入不得遮蔽顶部全局名（曾两次导致 `UnboundLocalError`）；未用导入只作建议 |
| 元数据单一真源自洽 | 版本 / 检查名 / 自检项 / 命令从 AST 与 argparse 推导，无手写计数残留 |
| 能力清单诚实性 | `tools` 每个名字必须有真实 CLI 参数；概念性能力独立登记为 `capability_markers` |
| 文档数字与版本一致性 | README/PRODUCT 的版本、检查数、自检数与真值对齐；「当时」历史叙述显式豁免 |
| 格式契约与产物一致 | 8 个模块常量与 5 份样例产物的 `format` / `schema_version` 交叉核对 |
| 环境与依赖完备性 | ffmpeg/ffprobe、必需与可选包、中文字体候选、`requirements.txt` |
| 公开 API 面 | `__all__` 全部可取 |
| 架构分层与依赖健康 | 模块级静态依赖零环、合并环可解释、自动分层覆盖全模块、`graph_sha256` 可复算 |
| 命令契约矩阵 | quick 3 条：正向退出 0、负向退出 2、无裸异常栈、dry-run 零目录 |
| 黄金基线无漂移 | 8 条无渲染命令输出哈希基线；体检用 quick 子集比对，逐条列 content / exit 漂移 |
| 公开 API 签名契约 | 名字移除、参数移除/改名、新增必填参数、默认值变化四类破坏性变更必拦；新增名字不阻断 |
| 产品 MVP 工作台 | 10 状态状态机 / 预检+autofix+语音工作台+跨片素材库 / 接入白名单 / 崩溃恢复 / 离线 UI / CI 接入 |
| Pages 发布链路 | 2 job / 5 官方 action / needs+OIDC+环境 / 归档解包闭环 / 5 类负例 |
| 验收反自证 | 报告声明与 ffprobe/波形交叉；覆盖率、确定性、帧数、响度虚报必被拦 |
| 可部署性与 CI 契约 | 发布源 3 文件、workflow 11 步、官方 action 固定版本、命令名真实、最小权限、5 类负例拦截 |
| 科研极简落地页自洽 | 单文件 HTML 结构、无外链无 JS、真值数字同步、页脚哈希、渲染确定性 |
| 内容寻址缓存契约 | 缓存键绑定源码指纹与 argv、源码改动自动失效、3 类投毒拦截、`cache` 与耗时不进结论哈希 |
| 工程健康聚合自洽 | 总览覆盖 7 套门禁、预算键一致、3 类篡改拦截；刻意不调用 `run_health` 以免递归 |
| 变更影响分析自洽 | 反向闭包正确（含直接依赖者）、建议可解释、未知模块显式登记、`impact_sha256` 可复算 |

报告不含时间戳与绝对路径，连续两次 `audit()` 的 `audit_sha256` 一致；
`verify_audit()` 会拦下哈希篡改、路径泄漏、结论与统计不符。

架构侧把**模块级静态导入**与**函数内延迟导入**分开看（各百余条，由
`--architecture` 实时给出）：静态成环会在 import 期直接崩，必须为 0；合并图的每个环
都能指出至少一条延迟边，属有意解耦，`--architecture` 会逐环给出解释。分层由依赖图最长路径自动推导，不手写层级常量。
`--contracts` 跑 12 条无渲染命令（10 正向 / 2 负向），核对退出码、中文阻断指引、
不吐 traceback、dry-run 不建目录，报告 `contracts_sha256` 连续两次一致；
`tech-audit` 与 `api-check` 自身也在契约里，改坏门禁会当场被抓而不是让体检崩掉。

**Pages 发布（v1.9.8）**：`pages.yml` 在同一次运行内 `build` 生成站点并
`upload-pages-artifact@v3` 上传，`deploy` 用 `deploy-pages@v4` 消费产物；
`--site-tar` 给出等价归档，`--deploy-sim` 本地解包核对入口哈希。

**可部署出口（v1.9）**：`--site-out site` 生成静态发布源
（`index.html` + 空 `.nojekyll` + `health.json`），入口页与实时落地页逐字节一致；
`--site-zip` 打成可直接上传的压缩包；`--site-check` 核对缺文件、多余文件、
`.nojekyll` 非空、入口漂移。`--ci-scaffold` 生成 11 步 GitHub Actions workflow
（`actions/checkout@v4` / `actions/setup-python@v5`，`contents: read`，
安装 → 真值 → 静态门禁 → 行为门禁 → 站点生成与核对）；`--ci-check` 解析 YAML
并核对每个 `--flag` 都真实存在于命令表，`--ci-plan` 输出步骤清单。
workflow 不含凭据、绝对路径与时间戳。

**科研极简落地页（v1.8）**：`--landing-out landing.html` 生成单文件 HTML，
取向是一篇 technical report 首页而非营销页——白底细线、编号章节、等宽数据表、
衬线正文、零渐变零阴影零外链零 JS。页面所有版本、命令数、检查数、自检数、
范式状态、门禁摘要都从真值源实时读取，无手写计数；含 00 摘要、01 系统概览、
02 四根支柱、03 十六范式对照、04 七套门禁、05 复现命令与实测、06 局限、
07 引用，以及页脚 `PAGE SHA256`（对正文逐行复算）。`--landing-check` 会核对
**包内页面是否与实时渲染逐字节一致**，过期即报错并要求重新生成。

**门禁缓存（v1.7）**：诊断命令冷启动约 3.2s，v1.6 全绿总览 142s 里大半是重复
subprocess。现在 `contracts` / `baseline` 走内容寻址缓存：键 =
`sha256(源码指纹 + argv)`，源码指纹覆盖工程内全部相关文本文件，改任何源码/文档/spec
都会自动失效；两级缓存（进程内 + `output/.gate_cache.json`），条目自带哈希自洽校验，
坏条目视为 miss 并重写，防投毒。`--health` 另有**整体结论缓存**：只缓存 `PASS`，
且绑定源码指纹与**环境指纹**（ffmpeg/必需包版本），`--health-fresh` 强制重跑，
`--no-cache` 排除缓存干扰。缓存命中、耗时、advisories 一律不进 `health_sha256`，
不破坏跨环境可复算。实测 `--contracts` 二次 32.3s → 2.8s，`--health` 二次
101.4s → 0.8s，结论哈希逐位一致。

**可安装分发**：新增 `pyproject.toml` 与 console script，`pip install -e .` 后任意目录
可直接 `code2video --version` / `code2video --capabilities`，脚手架不再依赖手工找引擎路径。
可选依赖分组 `tts` / `yaml` / `full` 与 `requirements.txt` 的降级说明对应。

**统一入口 `--health`** 把上述 7 套门禁聚合成单一 `verdict`，给出最先失败项、
逐门禁摘要与 `health_sha256`；`--health-report` 另出一份 Markdown 总览。
耗时只作可观测项与 advisory：环境 CPU 配额波动较大时不据此判失败。
`--health-full` 跑完整契约与基线供 CI 使用，默认 quick 复用体检内部结果省时。

**三份可复算快照**随工程交付：`baseline.json`（8 条命令输出哈希）、
`api_contract.json`（99 个公开名字的签名与参数）、以及由 `architecture.py`
从源码实时推导的依赖图。`--baseline-update` / `--api-update` 用于有意变更后的刷新，
`--baseline-check` / `--api-check` 用于核对漂移；`--impact` 在改代码之前给出
「受影响模块 → 受影响命令 → 建议复跑清单」，例如 `--impact voice` 会指出触及渲染
关键路径、需重跑 42 项成片验收。

## 产品化：学术范式与标准门禁（v1.0）

完整产品说明见 [`PRODUCT.md`](PRODUCT.md)，研究依据见
[`docs/研究_代码生成视频范式.md`](docs/研究_代码生成视频范式.md)，
落地状态见 [`docs/范式落地对照.md`](docs/范式落地对照.md)。

```bash
# 一键产品构建：IR → 约束 → 渲染 → 42 项验收 → 门禁 → 构建清单 → 审片台 → 交付目录
bash product/build_demo.sh examples/spec.json output/product_delivery

# 或直接使用 CLI
python -m code2video --spec spec.json --product-build ./delivery --standard streaming
```

交付目录含成片、报告、验收、门禁、构建 manifest、IR、约束报告、范式对照、
**镜头墙 `contact.png` 与音频分析图 `audio.png`**、**离线审片台 `index.html`**
（播放器、逐词高亮、门禁/验收/构建/范式/谱系一页看完，CSS/JS 全内联无网络依赖），
以及 `DELIVERY.md`（可发布结论
+ 复现命令 + 承诺与边界）；同时在目录同级自动打出单个**成品包 `.zip`**，
解包即得到同一份交付物。任一 L0 失败会**阻断发布**（退出码 2）但仍产出全部
诊断报告。样例见 `examples/product_delivery/`。

| 命令 | 作用 |
| --- | --- |
| `--product-build DIR` | 一键成品：交付目录 + 同级 `DIR.zip` 成品包 + `index.html` 审片台 |
| `--review-deck DIR` | 为已有交付目录补/刷新离线审片台与 `video.vtt` |
| `--product-batch MANIFEST` / `--batch-out` | 批量成品：多支交付目录 + 各自 zip + `总览.html` |
| `--product-batch-dry-run` / `--only-changed` | 只规划 / 按 spec 哈希跳过未变化任务 |
| `--paradigms` / `--paradigm-json` | 16 个学术范式与落地状态对照（完整 12 / 子集 4） |
| `--gate [MP4]` / `--standard` | L0/L1/L2 标准门禁；流媒体中文 / Ofcom 严格 / EBU R128 三口径 |
| `--build-manifest FILE` | 内容寻址构建清单（缓存键含 spec/版本/字体/素材/编码参数/seed） |
| `--timeline-check` | 实测时间线代数的 11 条代数律 |
| `--emit-ir FILE` / `--layout-solve` | 规范化 IR / 硬软约束报告 |
| `--voice-features` / `--alignment-check` | 音色 SSML 特性表 / 对齐回读契约自检 |

**可复现承诺**：同引擎版本 + 同平台 MP4 逐位一致；跨版本只承诺帧哈希一致。
中文 CPS/行宽阈值由全角宽度折算推得，不照搬英语监管阈值；L2 语义评审不自动判定。

## 工作台与批量编排

`--init` 生成 `brief.json`、`需求.txt`、`build.py`、`custom_scenes/`、
`manifest.json` 与项目 README。一份 manifest 可批量出多支不同的片子：

```json
{
  "defaults": {"draft": true, "verify": true, "workers": 4, "cache_dir": ".cache"},
  "plugins": ["examples/plugins"],
  "jobs": [
    {"name": "教程版", "brief": "examples/briefs/自然语言_缓存教程.txt", "out": "output/a.mp4"},
    {"name": "周报版", "brief": "examples/briefs/数据周报.json", "out": "output/b.mp4"}
  ]
}
```

```bash
python -m code2video --batch manifest.json --batch-dry-run   # 只规划
python -m code2video --batch manifest.json                   # 渲染 + 逐支验收
python -m code2video --batch manifest.json --only-changed   # 跳过未变化的任务
```

`--only-changed` 按展开后 spec 的内容哈希（含需求、素材、配方、画幅）记录
`<out>.spec.md5`，配合 `<out>_verify.json` 判断：需求没变、成片在、上次验收通过
就直接跳过。改其中一个 job 的配方，只有那一支重渲。

`jobs` 里也可直接写 `spec`；单个 job 可用 `recipe` / `draft` / `verify` 等覆盖 defaults。
清单里的所有相对路径（`brief`、`out`、`plugins`、`cache_dir`）都相对 **manifest 所在目录**解析。

### 批量出片前门禁

把 v0.18/19 的预检与自动修复串进每个 job，避免「批量跑到一半才验收失败，
然后整批返工」。三个字段默认全关，不影响既有 manifest：

```json
{"jobs": [
  {"name": "严格", "spec": "bad.json", "out": "output/s.mp4",
   "preflight": "strict"},
  {"name": "自愈", "spec": "bad.json", "out": "output/f.mp4",
   "autofix": true, "preflight": "strict"},
  {"name": "音轨", "spec": "track.json", "out": "output/t.mp4",
   "voice_doctor": "./voice_zh"}
]}
```

| 字段 | 行为 |
| --- | --- |
| `preflight` | 记录 `verdict` / 预测失败验收项；`"strict"`（或 `true`）在 FAIL 时把 job 标 `preflight_failed`，**零渲染** |
| `autofix` | FAIL 时自动修复 spec，记 `changes` / `before` / `after` / `skipped`；仍不 `resolved` 则由 strict 拦下 |
| `voice_doctor` | 出片前体检逐句音轨目录，FAIL → `doctor_failed` |

门禁按**最终 spec** 重建分镜，所以输入快照、增量哈希、Remotion 导出用的都是
修复后的同一份输入；`--batch-dry-run` 下门禁照样生效，可先花几秒审一遍再渲。
实测同一份带三个历史坑的 spec：`strict` 任务 `preflight_failed` 且不产出 MP4，
`autofix` 任务 3 处改动后 `PASS 36/36`。

### 出片路径一致性

输入快照在**渲染层**下沉注入（`render_video` 从 Storyboard 自带的净化 spec 生成），
因此 CLI、`--batch`、编程式 `Composition.render()` 三条路径**都**带 `spec_snapshot`，
反推处处无损；调用方不需要各自记得注入。三条路径的快照 sha 口径一致，
CLI 下沉前后同一 spec 的 sha 未变。

## 能力

| 维度 | 支持 |
| --- | --- |
| 场景类型 | `title` `text` `code` `terminal` `compare` `chart` `flow` `metric` `image` `recap` + 插件 |
| 转场 | `none` `fade` `slide_left` `slide_up` `wipe` `dissolve` `zoom` |
| 音频 | `lofi` `pulse` `ambient` 三种程序化配乐，BPM 对齐，画面随节拍呼吸 |
| 语音 | 可插拔 TTS 后端 + 本地韵律共振峰合成器；声调、语句韵律、分级停顿、协同发音、jitter/shimmer |
| 母带 | 旁白 EQ/压缩、配乐自动躲避（ducking）、EBU R128 响度归一化、软限幅、质量指标报告 |
| 字幕 | 自动烧录 + 导出 SRT；长字幕按可用宽度自动折行（最多 3 行）；词级 ASS 卡拉OK 与 JSON 时间码 |
| 词级 | 从韵律规划反推词级时间码（无需 ASR）、画面内逐词高亮、旧成片可补算 |
| 画幅 | `16:9` / `9:16` / `1:1` / `4:5` / `4:3` 预设；短边排版尺度 + 竖屏字幕安全区 |
| 缓存 | 场景级帧缓存 + 语音片段缓存，未改动分镜直接复用 |
| 交付 | MP4（H.264 + AAC）、SRT、ASS、WAV、词级 JSON、JSON 报告、验收 JSON、音频仪表盘、联系表、Remotion 工程 |
| 主题 | `midnight` / `paper` 内置 + 自定义设计令牌（16 色继承、WCAG 对比度体检、哈希进缓存签名） |
| 工程化 | 同一份需求可本地出片、导出 React/Remotion 工程，也能从成片反推回可编辑需求；分镜 diff 给出变更影响分析 |
| 质量 | 42 项硬检查：音画轨、响度、字幕、旁白落位与无错配、韵律起伏、角色区分、确定性 |
| 工具 | 分镜规划、成片验收、音频仪表盘、分镜联系表、离线自检、批量增量、工程脚手架、词级补算、Remotion 导出、成片反推、设计令牌、变更 diff |

## 自定义配色（设计令牌）

不再只能二选一。一份 JSON 就是一套主题：16 个颜色字段，
缺的从 `base` 主题继承，所以只改 3 个强调色也能得到一套新风格。

```bash
# 导出一份可改的模板（16 色，基于指定主题）
python -m code2video --theme-export ./ocean.json --theme midnight

# 用自定义主题出片
python -m code2video --theme-tokens ./ocean.json \
  --spec examples/spec.json --out output/ocean.mp4
```

令牌加载时会做 **WCAG 可读性体检**：正文前景/背景 ≥ 4.5:1，
辅助文字、强调色、正面色 ≥ 3:1；不达标直接拒绝出片而不是给出难看的画面。
令牌哈希会注入场景签名，因此**同名主题改了配色也会让帧缓存正确失效**；
内置主题不加此项，已有缓存完全不受影响。

`examples/theme_ocean.json` 是一套可直接用的示例。

## 变更影响分析（分镜 diff）

改需求之前/之后最想知道三件事：哪些镜头变了、多少帧能复用缓存、声音要不要重做。

```bash
python -m code2video --spec new_spec.json --diff old_spec.json \
  --out output/new.mp4 --diff-out diff.json --diff-chart diff.png
```

它复用引擎自己的 `scene_signature` 与 `cache_paths` 帧 key 规则来**精确**计算
可复用帧数，不是拍脑袋估算；旁白/角色/音色/BPM/配乐参数决定母带是否重算。

| 典型改动 | 结果 |
| --- | --- |
| 改一处字幕 | 1 镜头 changed，约 89% 缓存命中，音频可复用、字幕重出 |
| 改一句旁白 | 音频需重算，画面 100% 复用 |
| 改片头时长 | 9 镜头时间码平移，约 86% 命中（转场帧因前置镜头变了而失效） |
| 删一个镜头 | 后续镜头平移，时长缩短，音频重算 |

输出结构化 JSON 与一张时间轴对比图（增删改、平移、命中比例、时长变化一目了然），
可直接进 CI 或审片流程。成片验收的第 29 项会自检这条口径。

## 从成片反推可编辑需求

做好的片子不是终点。一条命令把它还原成可改的需求与分镜，闭环是
「本地出片 → 反推需求 → 改需求 → 出新片」：

```bash
python -m code2video --reverse-video output/release.mp4 \
  --reverse-dir ./reversed
cd reversed
python -m code2video --spec spec.json --out new.mp4 --report new_report.json
python -m code2video --brief brief.json --aspect 9:16 --plan
```

产出目录包含：

| 文件 | 作用 |
| --- | --- |
| `spec.json` | **精确重建**：帧数、镜头顺序、字幕、旁白、说话人、画幅、帧率、BPM、主题，以及（带快照时）画面 props 逐条对齐 |
| `brief.json` | **近似重建**：需求层描述，方便换配方 / 换语气 / 换画幅；带快照时场景 props 同样无损 |
| `frames/` | 原片每个镜头中点的参考帧，用来对照重出的画面 |
| `inspect.json` | ffprobe 与报告的一致性检查、反推摘要，并标注 `lossless` / 还原镜头数（自包含，可搬走） |
| `README.md` | 三种继续加工的命令 |

反推前会先用 ffprobe 核对分辨率、帧数、帧率与报告一致，不一致就拒绝而不是硬来。
`--force` 允许覆盖非空目录；报告路径失效时自动回退到成片同名 `_report.json`。

### 无损反推：出片输入快照

以前反推最大的缺口是**画面内的 props 没写进报告**——图表数值、代码行、指标、
图片路径只能按镜头类型补默认值，改完再出片会丢掉原片画面。现在出片时把净化后的
完整 spec 随报告一起带走（`spec_snapshot`，含 sha256），反推优先读它逐镜头恢复
props / sources / meta：

```bash
# 常规出片：报告自动带快照
python -m code2video --spec spec.json --out a.mp4 --report a_report.json

# 反推：spec.json 的 props 与原 spec 逐镜头一致
python -m code2video --reverse-video a.mp4 --reverse-dir ./reversed

# 改一个数值再出片，画面除了这一处之外完全不变
python -m code2video --spec ./reversed/spec.json --diff spec.json --out b.mp4

# 老成片（历史报告没有快照）也能补挂升级
python -m code2video --spec 当时的spec.json --attach-snapshot old.mp4
```

快照会去掉 `_base_dir` 之类私有字段，把 `sources` 的绝对路径改写为 basename 并记
`snapshot_basename`；渲染时按报告所在目录就近解析，找不到就走引擎原有的
「文件缺失」降级，工程搬走也不会崩。报告里 `spec_snapshot.sha256` 用于防篡改。

成片验收**第 36 项**核对：有快照时逐镜头 props 必须还原、`lossless=True`、sha 匹配；
快照被改动会直接报「格式/哈希校验失败」；老成片无快照则明确标「有损反推，不适用」，
不假装无损。第 28 项仍会临时反推一次，检查镜头数、总帧数、画幅、逐镜头字幕与旁白。

**剩下的边界**：`brief` 的 duration/weight 仍是近似值，配方会自动补片头/回顾，
所以展开后的镜头数可能略多于原片；`reversed` 标记与 `unmapped_scene_types`
（插件场景降级）逻辑保留。

## 成片剪辑编排（跨片复用镜头）

反推解决了「一支片子能改」，remix 解决「多支片子能拆能拼」。把已有成片当素材库，
写一份剪辑清单就能抽镜头、重排、复用，组合成全新的片子：

```json
{
  "out": "output/remix.mp4",
  "meta": {"title": "跨片合集", "theme": "midnight"},
  "clips": [
    {"video": "output/a.mp4", "scenes": ["cover", "agent_adoption"]},
    {"video": "output/b.mp4",
     "scenes": [{"id": "recap", "caption": "新结论：兑现之年"}], "repeat": 2}
  ]
}
```

```bash
python -m code2video --remix examples/remix_demo.json --remix-plan  # 只审来源与镜头
python -m code2video --remix examples/remix_demo.json \
  --remix-spec ./remix_spec.json --out output/remix.mp4              # 出片 + 留一份可编辑 spec
```

`scenes` 支持 `"all"`、id 列表、或带覆盖的对象（`caption` / `narration` / `duration` /
`transition_in` / `speaker` / `props`）；clip 级 `repeat` 复用整段镜头。
命令行的 `--out` 优先于清单里的 `out`；清单内相对路径按**清单所在目录**解析。

**无损保证**：镜头内容来自报告里的出片输入快照（v0.20 起所有出片路径自动带，
v0.22 起连源码正文也内联带走），因此 props / 字幕 / 旁白 / 说话人逐镜头还原。
若素材是历史成片（无快照），审计明确写 `lossless=false` 并给 `--attach-snapshot`
指引，**不假装无损**。画幅或帧率不一致默认拒绝拼接（帧数是绝对值，混 fps 会悄悄
改镜头时长），`allow_mismatch=true` 才放行。id 与 sources 键自动加 clip 前缀，
`code` 场景的 `props.source` 同步改写，跨片不会串源码。

`--remix-plan` 输出逐镜头 `origins`（来自哪支成片、哪个原镜头、是否无损）、
`clips` 汇总、`warnings` 与 `spec_sha256`。出片时审计写进报告的 `remix` 字段，
成片验收**第 37 项「剪辑来源可追溯」**核对来源映射、帧数、时长与两份输入记录；
篡改来源会被拦下（`FAIL 36/37`）。词级时间码、字幕、旁白不复制旧时间轴，
由新时间线重新生成，确定性照旧。

### 跨代来源谱系

剪辑片的剪辑片也能一路追到原始素材。谱系摘要写进 `meta.provenance`，
因此随输入快照一起走：反推、`--remix-spec` 落盘、再从反推 spec 出片都不会断链。

```bash
python -m code2video --provenance output/remix_gen3.mp4
```

输出 JSON 谱系树 + 人类可读 `text`：

```
v23_gen3.mp4  (第 3 代 / 无损)
  ├─ c0_c0_cover  <- v23_gen2.mp4:c0_cover
  ├─ c0_c1_walk   <- v23_gen2.mp4:c1_walk
  ├─ c1_recap     <- v23_a.mp4:recap
│  v23_gen2.mp4  (第 2 代 / 无损)
│    ├─ c0_cover  <- v23_a.mp4:cover
...
```

| 字段 | 含义 |
| --- | --- |
| `generation` | 代际；取所有素材代际最大值 +1，原始片为 1，上限 12 并标 `truncated` |
| `clips[].provenance` | 递归嵌入上一代谱系，天然形成树 |
| `origins` | 逐镜头来源；`lineage_sha256` 覆盖 clips + origins + generation |
| `spec_sha256` | 未写 provenance 的**基线 spec** 哈希锚点，避免自引用 |

出片报告同时写 `provenance`（兼容 v0.22 的 `remix` 审计，自动升级为第 2 代节点）；
反推产物的 `spec.json` / `brief.json` / `inspect.json` 都带谱系。
验收**第 38 项「来源谱系完整」**核对报告谱系、快照 `meta.provenance`、逐镜头
`origins` 与基线锚点四者一致——篡改任一处都会被拦下。
普通成片与历史片明确标「不适用」，不假装可追溯。

**代际语义**：重新出片（含用反推 spec 重出）不新增代际，只有 `--remix`
组合新素材时才递增；所以谱系记录的是「素材组合」，不是「渲染次数」。

## 导出可编辑的 Remotion 工程

本地引擎负责「确定性出片」，Remotion 负责「在 React 生态里继续改」。
一条命令把同一份分镜导出成完整的前端工程：

```bash
python -m code2video --spec examples/spec.json --emit-remotion ./my-remotion
cd my-remotion && npm install && npm run studio
```

三种需求入口（`--brief` / `--spec` / `--code`）都能导出，也能配合
`--aspect 9:16`、`--recipe`、`--plugins` 等覆盖参数；`--force` 允许覆盖非空目录。

工程结构：

| 文件 | 作用 |
| --- | --- |
| `src/data/timeline.json` | **唯一数据源**：镜头起止、props、字幕、旁白、词级时间码、主题色 |
| `src/Video.tsx` | 按 `Sequence` 排镜头、淡入转场、烧录字幕、挂母带音轨 |
| `src/scenes/*.tsx` | 每种镜头一个 React 组件，可自由替换成自己的实现 |
| `src/styles.ts` | 主题色与短边排版尺度 `f(ratio)` |
| `public/audio.wav` | 本地引擎生成的母带（导出时存在则复制） |
| `public/words.json` | 词级时间码，可做逐词高亮组件 |

导出后 `--emit-remotion` 会立刻做结构校验：相对 import 是否都能解析、
括号是否平衡、组件名与文件名是否一致、镜头总帧数是否等于 `durationInFrames`、
`remotion` 与 `@remotion/cli` 版本是否匹配。成片验收的**第 27 项**也会在临时目录
里实际导出一次，确认每支片子的分镜都能完整搬进 React 工程。

这是**可编辑的前端工程**，不是本地渲染器的逐帧复刻：
`transitionFrames` 用 opacity 淡入近似（本地有 7 种转场），
要逐像素确定性的成片仍用本地引擎。

## 词级时间码与逐词高亮

常规做法是「合成完语音再拿 ASR 做强制对齐」，既引入模型依赖又只能得到估计值。
这里的语音本来就是本地确定性合成的——每个音节的样本数是我们自己规划的——
所以**时间码可以反推出来**，与波形逐样本一致，完全离线、可复算、可验收。

每次出片自动附带三样东西：

| 产物 | 内容 |
| --- | --- |
| `<stem>_words.json` | 词级时间码 JSON（段、音节数、每词起止），可被 Remotion / Web 播放器 / 剪辑工具消费 |
| `<stem>.ass` | ASS 卡拉OK 字幕，每词一个 `\k` 段，播放器按时间逐词变色 |
| 报告 `audio_master.word_timings` | 同源时间码，验收按同一口径检查 |

```bash
# 画面内也逐词高亮（字幕切成与声音一致的朗读文本）
python -m code2video --brief examples/briefs/数字朗读.json --karaoke \
  --out output/karaoke.mp4 --report output/karaoke_report.json

# 给已有成片补词级字幕：不重渲画面，只按报告重建韵律规划
python -m code2video --export-timings --out output/a.mp4 --report output/a_report.json
```

需求里写 `"karaoke": true` 或批量 job 里写 `"karaoke": true` 亦可。
启用后词级时间码进入场景缓存签名，改旁白会正确让相关镜头的帧缓存失效。
`--export-timings` 只适用于本地韵律合成后端；外部音轨或在线 TTS 没有
韵律规划可依，会明确拒绝而不是猜测。

切词用「常见词表最长匹配 + 标点强边界 + 双字兜底、单字尾块并入前词」，
纯规则无分词依赖；验收会检查时间码单调、样本级精确、词覆盖与语音时长一致，
并抽样核对词时间窗内确实有可闻能量。

## 画幅与竖屏短视频

同一份需求换一种画幅，不用改分镜、不用改旁白：

```bash
python -m code2video --brief examples/briefs/自然语言_缓存教程.txt --aspect 9:16 \
  --out output/vertical.mp4
python -m code2video --spec examples/spec.json --aspect 1:1 --dry-run
```

需求里写 `"aspect": "9:16"`、`"resolution": "1080x1080"` 或命令行 `--aspect` 均可，
优先级：`--width/--height` > `resolution` > `aspect` > 默认 1280×720。

| 预设 | 画幅 | 字幕底部预留 | 横向安全边距 |
| --- | --- | --- | --- |
| `16:9` | 1280×720 | 9.5% | 7.5% |
| `9:16` | 720×1280 | 13.5% | 9.0% |
| `1:1` | 1080×1080 | 11.5% | 8.5% |
| `4:5` | 864×1080 | 12.5% | 8.5% |
| `4:3` | 960×720 | 9.5% | 7.5% |

关键设计是**短边排版尺度**：字号、代码行高、面板标题一律按 `min(width, height)`
计算，横屏时与旧版 `height` 完全一致（逐像素不变），竖屏则不会因为长边变高
而把字放得过大、横向却更窄。字幕条按 `caption_reserve` 抬升，避开短视频平台
底部的按钮与文案区；长字幕按可用宽度自动折行，最多 3 行。

布局自检与成片验收都用同一套折行口径：竖屏若字幕折行超过 3 行会直接报错，
而不是等出片后才发现字被截掉。

## 分镜 DSL（底层）

`examples/spec.json` 是完整可改写的示例：

```json
{
  "meta": {"title": "...", "theme": "midnight", "width": 1280, "height": 720,
           "fps": 30, "bpm": 104, "audio": true, "audio_style": "lofi",
           "voice": true, "voice_backend": "auto", "voice_id": "zh-CN-YunxiNeural",
           "voice_f0": 132.0, "voice_rate": 1.0, "duck_db": -9.0, "target_lufs": -16.0,
           "burn_captions": true, "transition": "fade", "transition_sec": 0.45},
  "sources": {"main": {"path": "examples/demo.py", "language": "python", "execute": true}},
  "scenes": [{"id": "chart", "type": "chart", "duration": 3.4,
              "transition_in": "dissolve", "caption": "字幕文本",
              "narration": "口语化旁白，建议短句。",
              "props": {"kind": "bar", "labels": ["A","B"], "values": [1,2]}}]
}
```

- `duration` 用秒，也可写 `frames`；`caption` 用于烧录字幕与 SRT，
  `narration` 是实际念出来的旁白（默认取 caption）。
- 语音会自动按镜头时长微调语速、在句间静音处收尾，避免把话说一半。
- `sources` 的源码会被 Pygments 着色，并在 `execute: true` 时真实执行、捕获 stdout。
- 路径相对 spec 所在目录解析，找不到时回退到当前工作目录。

各场景 `props` 要点：

| type | 关键字段 |
| --- | --- |
| `code` | `source` `mode(typing/focus/diff)` `frames_per_line` `auto_frames` `highlight_lines` `callouts` |
| `chart` | `kind(bar/line)` `labels` `values` `unit` `note` |
| `flow` | `nodes[{label,tag}]` `edges[[i,j]]` `cols` |
| `compare` | `left/right {title, lines, badge}`，行首 `+`/`-` 自动着色 |
| `metric` | `metrics[{label,value,suffix,format}]` |
| `image` | `path` `label` `kenburns` |
| `text` / `title` / `recap` | `headline` / `title,subtitle,kicker` / `points` |

```bash
python -m code2video --spec examples/spec.json --out output/showcase.mp4 --cache-dir .cache
python -m code2video --code examples/demo.py --title "斐波那契数列" --out output/demo.mp4
python -m code2video --emit-spec my.json       # 导出覆盖全部场景/转场的模板
python -m code2video --spec examples/spec.json --dry-run
```

## 语音与质量

```bash
python -m code2video --voice-probe
python -m code2video --brief 需求.txt --no-voice --out output/music_only.mp4
python -m code2video --brief 需求.txt --voice-backend external --voice-track narration.wav
python -m code2video --audio-chart --out output/a.mp4 --report output/a_report.json
```

默认语音是本地韵律共振峰合成器：离线、确定性、韵律完整，
但音色不等于神经 TTS 或真人录音。**要真人朗读，用下面这节的方式接入音源；
加 `--require-natural-voice` 可禁止任何静默降级到机械音。**

### 真人级朗读（硬性要求与音源接入）

**最简路径：edge-tts 直出**

```bash
# 一键：探测服务 → 神经音色出片 → 验收项数自动读取
bash tools/build_ai_trends_edgetts.sh
# 覆盖音色与风格：VOICE=zh-CN-YunyangNeural STYLE=newscast bash tools/...

# 等价的手动命令
python -m code2video --spec examples/spec_ai_trends_2026.edgetts.json \
  --theme-tokens examples/theme_ocean.json \
  --voice-backend edge --require-natural-voice \
  --voice-style narration-relaxed \
  --out output/ai_trends_2026_edgetts.mp4
```

专用 spec 里已写好 `voice_backend: edge`、`voice_id: zh-CN-XiaoxiaoNeural`、
`voice_style: narration-relaxed`、`require_neural: true`。

Edge 神经音色支持 **mstts:express-as 风格**（`--voice-style`）：
`narration-relaxed`（纪录片旁白）、`newscast`（播报）、`documentary`、
`calm`、`gentle`、`cheerful`、`serious` 等；`--voice-role` 可再加角色修饰。
风格与 `rate` / `pitch` / `volume` 一起写进 SSML，比单纯调语速更接近真人朗读。

`edge-tts` 服务端直接返回 **WordBoundary 词边界**，引擎用它生成逐词点亮字幕
（`aligned_by=edge-word-boundary`）——不是识别模型猜出来的估计值，与波形同源且精确；
逐句音轨目录方式也会把 `<镜头 id>.words.json` 一起带来，两种接入都有精确词级时间码。
第 32 项验收还会核对「边界文本确实对应这句旁白」，防止张冠李戴。

**多说话人神经音色**：`voice_roles` 里只写 `f0` 对 Edge 无效（Edge 不读基频），
两个角色会由同一个人念完。引擎现在会自动从内置中文音色表给未指定 `voice` 的角色
分配互不相同的音色（`effective_voice_roles` 写进报告，第 33 项验收核对）；
也可显式指定：

```json
"voice_roles": {
  "主持": {"voice": "zh-CN-YunyangNeural", "style": "newscast"},
  "嘉宾": {"voice": "zh-CN-XiaoxiaoNeural", "style": "cheerful"}
}
```

完整示例见 `examples/briefs/双人对话_神经音色.json`；`--voice-list` 可在线核对中文音色，
服务不可达时给内置 8 个常用音色及说明；`--no-auto-voice-roles` 可关闭自动分配。
神经后端下 `voice_roles[].style` 允许 `newscast` / `cheerful` 等 express-as 风格
（本地共振峰合成仍只允许 `narration` / `calm` / `bright`）。
风格不被某音色接受时会**退回默认神经朗读**并记入 `edge_style_fallback_scenes`，
绝不换成机械音。

显式指定 `--voice-backend edge`（或 sherpa / piper / segments / external）而后端不可用时，
**直接失败并给中文指引，不再静默降级到机械音**；只有 `auto` 保留自动回退。

```bash
# 1) 看环境里到底有哪些真人级音源
python -m code2video --voice-probe

# 2) 逐句生成真人级音频目录（联网环境用 Edge 神经音色）
python tools/make_neural_track.py \
  --spec examples/spec_ai_trends_2026.edgetts.json \
  --backend edge --out-dir ./voice_zh --spec-style --roles --skip-existing

# 3) 用这些音轨出片，并硬性禁止机械音降级
python -m code2video --spec examples/spec_ai_trends_2026.json \
  --voice-backend segments --voice-segments-dir ./voice_zh \
  --require-natural-voice --out output/x.mp4
```

`--voice-probe` 的 `neural_ready=false` 表示环境里没有任何真人级音源；
此时加 `--require-natural-voice` 会以退出码 2 直接拒绝出片并给出中文指引，
不再像旧版那样悄悄用共振峰合成顶上。

可用后端：

| 后端 | 音源 | 启用方式 |
| --- | --- | --- |
| `edge` / `neural` | Edge 神经音色（服务可达时） | `--voice-backend edge` |
| `sherpa` | sherpa-onnx 中文 VITS，CPU 离线 | `SHERPA_TTS_MODEL_DIR=<模型目录>` |
| `piper` | Piper 中文 VITS | `PIPER_MODEL=<.onnx 路径>` |
| `segments` | 真人录音 / 任意逐句神经音频 | `--voice-segments-dir DIR` |
| `external` | 已合成的整条旁白音轨 | `--voice-track FILE` |

逐句目录结构：`DIR/<镜头 id>.wav`（也支持 .mp3/.flac/.m4a/.ogg），
`<镜头 id>.words.json` 可选（Edge 词边界），`manifest.json` 可选。镜头 id 清单用
`python tools/make_neural_track.py --spec ... --backend edge --out-dir DIR --dry-run` 查看。
`--skip-existing` 只补缺失段（网络抖动后重跑不必全量重合成）；`--roles` 按
`voice_roles` 给每个说话人用不同音色/风格，并把配置写进 `manifest.json`。

外部音轨接入时，词级字幕改为**按真实波形能量谷对齐**（`aligned_by=waveform-energy`），
而不是沿用本地合成器的韵律规划时间表；录音放不进镜头时用 FFmpeg `atempo`
保持音高轻微加速，实在放不下才在句间静音处淡出并记告警。
报告里 `neural_voice` / `require_neural` / `effective_voice_roles` /
`edge_style_fallback_scenes` / `waveform_aligned` 可供审计，
验收会核对音源等级、Edge 音色声明、词边界文本与时间码口径一致（当时共 35 项）。

详见 `语音升级说明_v0.13.md`、`改进说明_v0.14.md` / `改进说明_v0.15.md` /
`改进说明_v0.16.md` / `改进说明_v0.17.md` / `改进说明_v0.18.md` /
`改进说明_v0.19.md` / `改进说明_v0.20.md` / `改进说明_v0.21.md` / `改进说明_v0.22.md` / `改进说明_v0.23.md` / `改进说明_v1.0.md` / `改进说明_v1.1.md` / `改进说明_v1.2.md` / `改进说明_v1.3.md` / `改进说明_v1.4.md` / `改进说明_v1.5.md` / `改进说明_v1.6.md` / `改进说明_v1.7.md` / `改进说明_v1.8.md`。

### 音源声学验真与试听样音

**问题是**：报告里写「真人级」，不等于音轨真是真人级。以前验收只看声明，
拿机械音配上正确的报告字段就能蒙混过关。现在加了一层**只信波形**的检查。

```bash
# 对任意成片做声学诊断（不信任报告声明）
python -m code2video --audio-forensics output/x.mp4 --report output/x_report.json

# 服务可达时，先出一小段样音试听音色，再决定整片用什么音色
python -m code2video --voice-preview "人工智能趋势，重心变了。" \
  --voice-id zh-CN-YunyangNeural --voice-style newscast \
  --preview-out output/preview_yunyang.wav
```

原理是**内容特定匹配增益**：把报告里每段旁白文本用本地共振峰合成器现场重建，
过同一条语音处理链，比较对数频带包络序列：

```
own   = match(成片段_i, 重建句_i)
cross = mean_j≠i match(成片段_i, 重建句_j)
gain  = own - cross
```

同款合成器念不同句子也有约 0.5 的固有相似度，扣掉这个基线后，同源段落会明显更高
（实测 0.15~0.24）；换成别的音源念同一句，「念这句」并不比「念别的句子」更匹配。
配乐 duck、响度归一化、限幅与 AAC 编码都在实测样本内，判据对它们稳健。
换音色（高低音/语速）仍然是同款合成器，照样会被检出——**机械音换高低音还是机械音**。

- 验收第 34 项：**声明真人级时，音轨不得检出本地共振峰合成痕迹**。
  实测拿占位音轨放进 `segments` 后端目录出片，这一项当场把它拦下
  （`FAIL 34/35`，其余 34 项全过）；用了神经后端即视为声明真人级音源。
- 验收第 35 项：**多角色声学音色确有区分**。按 speaker 统计语音段谱形心，
  两个角色相差需 ≥60Hz；demo_dialogue 实测 104.5Hz。
- `--audio-forensics` 与验收结果里都有 `audio_forensics` / `speaker_timbre`
  完整诊断（逐段 own / cross / gain、谱形心），可人工复核。

如实说明：`verdict=non-formant` 只表示**未检出**本地共振峰合成痕迹，
不等同于确认真人录音；判据的目标是拦住「机械音冒充」，不是做音源鉴定。
本环境拿不到神经音源作正例，自检用「同源同文本 / 文本错配 / 换音色」三组
构造验证判据灵敏度（28 项自检中的两项）。

### 出片前预检（把验收项前移到 spec 阶段）

当时的 35 项成片验收里有相当一部分其实**不需要渲染就能算出来**：韵律规划是确定性的，
字幕/旁白文本、镜头时长、画幅、音色声明全在 spec 里。历史上真实踩过的坑——
封面 15 字旁白塞进 3 秒镜头、4 处旁白与字幕零共享汉字——都要等整片渲完
才由验收报错再返工。`--preflight` 把这类问题提前拦下：

```bash
python -m code2video --spec examples/spec_ai_trends_2026.json --preflight
# FAIL 返回退出码 2；可导出 JSON
python -m code2video --spec ... --preflight ./preflight.json
# 渲染前硬门禁：有 error 级问题直接拒绝出片
python -m code2video --spec ... --strict-preflight --out output/x.mp4
# --dry-run 也会附带 preflight 摘要字段（不改变原有输出结构）
```

12 项预检，每项都带 `verify_id`（对应成片验收项编号）、`detail` 与可执行的 `fix`：
布局自检(22)、画幅安全区(24)、旁白字幕错配(16)、**旁白时长/裁切/告警预测**(13,35)、
语音覆盖率(12)、韵律起伏(17)、段数(11)、末镜头字幕(19)、角色区分(23,32)、
语音声明与后端可用性(29,33)、Edge 音色名合法性(30)。
输出还有 `predicted_verify_failures`（预计会失败的验收项）、`fixes`、`speech_estimates`。
`verdict` 分 PASS / WARN / FAIL，只有 error 级才拦渲染。

预检会**感知命令行覆盖**：同一份 `voice_backend=edge` 的 spec，
加上 `--voice-backend segments --voice-segments-dir DIR` 后按实际出片配置判断音源是否就绪，
不会误报「服务不可达」。

**闭环验证**（构造三个历史坑：封面旁白过长、旁白与字幕零共享汉字、删末镜头字幕）：

| | 结果 |
| --- | --- |
| 预检 | `FAIL 9/12`，预测 `['16','19','22']` |
| 实际出片后验收 | `FAIL 32/35`，失败项恰为「旁白与字幕无内容错配」「字幕覆盖到末镜头」「布局自检通过」 |

预测与实跑一一对应，无漏报无误报。两个工作流脚本
（`build_from_track.sh` / `build_ai_trends_edgetts.sh`）已把预检作为渲染前门禁。

> 预检只覆盖可从 spec 推算的部分；编码、响度、确定性、Remotion 导出、成片反推
> 仍须出片后验收。

### 自动修复（从「告诉你会失败」到「直接帮你改对」）

预检会准确预测成片验收失败哪几项，但用户仍要手改 spec。`--autofix` 把修复动作
做成**确定性、可审计、幂等**的闭环：

```bash
# 修好写出新 spec + 同名 _autofix.json 审计
python -m code2video --spec bad.json --autofix fixed.json
python -m code2video --spec fixed.json --out output/x.mp4

# 或一条命令：修完直接用修好的 spec 出片（不覆盖原文件）
python -m code2video --spec bad.json --fix-then-render --out output/x.mp4
```

每条改动记 `scene_id / field / before / after / reason / verify_id`，
报告含 `before` / `after` 预检、`rounds`、`errors_left`、`spec_sha256`。
四条硬约束：

- **只处理 error 级**，WARN（建议加速）不动 —— 原本 PASS 的 spec 是 no-op；
- 修复文案必须**语义完整**：只在句读边界取完整分句，不会截出「这是最。」这种半截词；
  若精简无法兼顾「与字幕共享汉字 ≥2」，改为**加长镜头**保留原旁白；
- **不静默降级**：音源服务不可达属于环境事实，绝不自动把 `edge` 改成机械音，
  只列入 `skipped` 并给中文指引，`resolved=false` 时拒绝出片；
- 改动最少、可复算：同一输入两次修复 SHA 一致，对修好的 spec 再修是 0 改动。

**闭环验证**（构造三个历史坑：封面旁白过长、旁白与字幕零共享汉字、删末镜头字幕）：

| 阶段 | 结果 |
| --- | --- |
| 原 spec 预检 | `FAIL 9/12`，预测 `['16','19','22']` |
| 原 spec 实际出片后验收 | `FAIL 32/35` |
| `--autofix` | **3 处改动**（2 处旁白重建 + 补末镜头字幕），`PASS 12/12` |
| `--fix-then-render` 出片 | 49.0s / 1470 帧，验收 **PASS 35/35** |

**预检只覆盖可从 spec 推算的部分；编码、响度、确定性、Remotion 导出、成片反推
仍须出片后验收**。自动修复同样不覆盖这些，且环境类问题不会被"修"成降级结果。

### 配音工作台（出片前把问题拦在渲染之前）

以前要接真人/神经音轨，得自己对照 spec 数镜头、算每句能说多久、猜该用哪个音色；
音轨目录缺一段或词边界配错，往往要等整片渲完、验收失败才发现。现在两步搞定：

```bash
# 1) 导出逐句配音清单（json / csv / md 三种格式）
python -m code2video --spec examples/spec_ai_trends_2026.edgetts.json \
  --voice-plan ./voice_zh/voice_plan.json
python -m code2video --spec ... --voice-plan ./voice_zh/voice_plan.md --voice-plan-format md
python -m code2video --spec ... --voice-plan ./voice_zh/voice_plan.csv --voice-plan-format csv

# 2) 录/合成完，出片前体检（FAIL 返回退出码 2）
python -m code2video --spec ... --voice-doctor ./voice_zh
```

清单每句给出 `scene_id`、说话人、`voice` / `style` / `rate`、镜头起止、
**可用朗读时长**（与 `build_narration` 同源口径）、朗读文本（数字已正规化）、
`<镜头 id>.wav` 与 `<镜头 id>.words.json` 文件名；md 版可直接给配音员，
csv 版可直接喂批量 TTS。多角色会自动套用 `voice_roles` 的分配结果。

体检 9 项：目录存在、必需音频齐全、可解码且非静音、**无旁白裁切风险**
（超 `atempo` 1.6 倍则报，需加速的给建议倍率）、词边界文件齐全、
词边界文本与朗读一致、时间码单调且在音频时长内、音轨音色与分镜一致、后端就绪可出片。
结果里另有 `extra`（需加速段、多余音频）与 `advisory`（声学预警）：

> `advisory.will_be_blocked_by_check_34=true` 表示音轨检出本地共振峰合成痕迹，
> 声明真人级出片会被验收第 34 项拦下。**体检 PASS 只说明结构可出片，不等于
> 成片验收一定 PASS**——这一步就是让你在渲染前先看到预警。

完整流程脚本把清单、逐句生成（可中断续跑）、体检、出片、验收串成一条命令：

```bash
bash tools/build_from_track.sh
# SPEC=... TRACK=... OUT=... 可覆盖；服务不可达时把真人录音按 <镜头 id>.wav
# 放进 TRACK 目录后重跑，--skip-existing 会跳过已有段
```

### 文本正规化（念得出数字）

共振峰合成器只能处理汉字；字幕里的 `90%`、`23 倍`、`v0.5` 若不转换会被
韵律前端丢弃或变成停顿——「命中率 90%」会念成「命中率」。
`textnorm.py` 在韵律规划前统一展开：

| 原文 | 朗读文本 |
| --- | --- |
| `90%` | 百分之九十 |
| `23 倍` | 二十三倍 |
| `89.6%` | 百分之八十九点六 |
| `v0.5` | 版本零点五 |
| `135 秒` | 一百三十五秒 |
| `API` / `CPU` | 接口 / 处理器 |

该层同时用于语音时长估算，所以自动定时的镜头长度与实际发音一致。

质量报告里的 `audio_master.prosody` 给出可审计的韵律指标：
音节数、`f0_scale_std`（基频起伏）、`duration_cv`（时长变化）、
`pauses_per_segment`（停顿分布）；验收用同一口径检查韵律不是平坦模板。
`audio_master.segments[].text` 保留原始旁白文本，便于人工核对。

### 多说话人与语音风格

一支片子里可以有不同角色，每人一套基频、语速与语气风格：

```json
{
  "voice_roles": {
    "主持": {"f0": 128.0, "style": "calm", "label": "沉稳男声"},
    "嘉宾": {"f0": 208.0, "style": "bright", "label": "明快女声"}
  },
  "scenes": [
    {"type": "text", "speaker": "主持", "caption": "今天我们聊聊缓存命中"},
    {"type": "metric", "speaker": "嘉宾", "caption": "命中率 90%", "props": {...}}
  ]
}
```

`style` 三档：`narration`（默认，逐样本保持旧行为）、`calm`（更低更慢、
起伏平缓、停顿长）、`bright`（更高更快、起伏大、停顿短）。
角色配置参与语音片段缓存键，改一个角色只重算该角色的段落。

验收会检查角色基频两两相差 ≥20Hz、段里的 `speaker` 都在角色表中，
且确实有段落使用了角色；联系表会直接标出每格的说话人。

### 审片与自检

```bash
python -m code2video --contact-sheet --out output/a.mp4 --report output/a_report.json
python -m code2video --selftest
```

- `--contact-sheet`：按报告里每个镜头的中点抽帧，拼成带类型、时长、
  字幕、说话人、转场与音频指标的总览图（`<out>_contact.png`），
  不用拖进度条就能审镜头顺序。
- `--selftest`：58 项离线自检，覆盖文本正规化、需求继承与成环、
  配方推断、spec 非法输入、韵律确定性与风格差异、场景签名稳定性、
  验收口径，以及 5 种画幅的预设/横屏等价/字幕折行/内容区留白；
  秒级完成，失败返回非零，适合改引擎后立刻跑。

常用覆盖参数：`--theme midnight|paper`、`--width/--height`、`--fps`、`--bpm`、
`--audio-style`、`--no-audio`、`--no-captions`、`--scale`、`--workers`、`--crf`、
`--preset`、`--quality draft|standard|high`、`--srt`、`--wav`、`--report`。

## 架构

```
brief / Composition / spec.json
  -> brief.py       需求解析（JSON/YAML/自然语言）、extends 继承与 ${变量}
  -> presets.py     场景配方库与配方推断
  -> orchestrate.py 编程式编排 API（片段复用 / each / repeat）
  -> plugins.py     自定义场景注册与注入
  -> studio.py      脚手架 / plan / 批量 manifest
  -> spec.py        DSL 校验、模板、路径解析
  -> planner.py     构建 Scene/Storyboard；源码着色 + 真实执行捕获
  -> renderer.py    帧纯函数调度：场景绘制 -> 转场合成 -> 字幕烧录
     |- scenes.py        10 种场景绘制器（+ 插件）
     |- transitions.py   7 种确定性转场
     |- layout.py        矩形/缓动/确定性噪声/自适应字号
  -> audio.py       NumPy 合成 BPM 对齐的配乐
  -> voice.py       韵律前端 + 可插拔 TTS 后端 + 本地共振峰合成器
     |- textnorm.py      数字/百分比/单位/版本号/缩写 -> 可朗读中文
  -> mix.py         旁白时间线、EQ/压缩、ducking、R128 归一化、质量度量
  -> word_timing.py 词级时间码（韵律规划反推，无需 ASR）与中文切词
  -> theme_tokens.py 自定义配色令牌（16 色继承、WCAG 体检、哈希进签名）
  -> diff.py        分镜版本对比与缓存/音频变更影响分析 + 时间轴图
  -> reverse.py    成片反推：MP4+报告 -> 可编辑 spec / brief / 镜头参考帧
  -> snapshot.py   出片输入快照：随报告带走完整 spec 与内联源码
  -> remix.py      成片剪辑编排：跨片抽镜头、重排复用、来源审计
  -> provenance.py 跨代来源谱系：递归追溯、树展开、完整性校验
  -> paradigm.py   学术范式注册表：16 范式卡与落地状态能力探测
  -> standards.py  L0/L1/L2 标准化门禁：EBU R128 / Ofcom 字幕 / 中文折算
  -> buildgraph.py 内容寻址构建：缓存键、输入清单、工具版本、产物哈希
  -> ir.py         规范化 IR：schema 版本、内容哈希、spec 无损投影
  -> timeline.py   时间线组合代数：seq/par/trim/repeat 与 11 条代数律
  -> constraints.py 硬软约束布局：越界/重叠/对比度 + 软约束评分
  -> alignment.py  对齐回读契约、置信度降级与音色 SSML 特性表
  -> product_build.py 一键产品交付流水线
  -> review_deck.py   离线审片台：播放器、逐词高亮、门禁/验收/构建/范式
  -> product_batch.py 批量成品交付与离线总览台
  -> metadata.py      元数据单一真源（AST + argparse 推导）
  -> tech_audit.py    工程质量体检（13 维度、可复算哈希）
  -> architecture.py  架构依赖图与自动分层
  -> contracts.py     命令契约矩阵（退出码/异常栈/确定性）
  -> baseline.py      黄金基线（命令输出哈希快照）
  -> impact.py        变更影响分析（反向闭包 → 命令/建议）
  -> api_contract.py  公开 API 签名契约
  -> healthcheck.py   工程健康总览（聚合 7 套门禁）
  -> gate_cache.py    内容寻址门禁缓存（源码/环境指纹、投毒拦截）
  -> landing.py       科研极简落地页（真值驱动、无外链、可复算页脚哈希）
  -> deploy.py        发布源、CI 与 Pages 工作流、归档与部署模拟
  -> mvp.py           产品 MVP 工作台（状态机、API、离线 UI、串行 worker）
  -> remotion_export.py 导出 React/Remotion 可编辑工程（时间线 JSON + TSX 组件）
  -> timing_export.py 旧成片词级字幕补算
  -> subtitle.py    SRT / ASS 卡拉OK / 词级 JSON 导出
  -> critic.py      字体度量与分镜/旁白数据自检
  -> encoder.py     两阶段渲染：并行落帧 -> 有序 FFmpeg 管道 -> MP4 + 报告
  -> verify.py      42 项成片质量硬检查
  -> audio_report.py 音频质量仪表盘
  -> contact_sheet.py 分镜联系表（按镜头抽帧拼图）
  -> selftest.py    离线自检套件（纯函数契约）
```

`render_frame(index, storyboard)` 是纯函数：不读系统时钟、
不依赖 Python 字符串 hash 随机化、不访问网络。
配乐噪声用固定种子，溶解转场随机块、语音微扰与 vibrato 相位用内容哈希，
因此同一输入在任意机器上逐像素、逐样本一致。

## 性能

- 场景签名包含引擎版本、场景内容、**该场景实际引用的源码**、主题、画幅与 BPM；
  改一处源码不会让全片缓存失效，插入镜头导致时间码平移时其他镜头仍可复用。
- 语音合成结果按「后端 + 音色 + 语速 + 文本」做片段级缓存（`<cache-dir>/voice/`）。
- `--quality draft` / manifest 里的 `draft: true` 降低画幅与编码强度用于快速迭代。

## 局限

- 是「技术讲解 / 数据动效」专用引擎，不是通用 3D 或视频剪辑时间线。
- 竖屏适配的是排版尺度与字幕安全区，不是重新设计每种镜头的构图；9:16 下
  信息密度高的镜头（流程图、前后对比）建议减少节点/行数。
- 被讲解代码会在本机真实执行，只对自己信任的源码开启 `execute`。
- 旁白按镜头对齐，不是词级强制对齐；需要逐字高亮可接 WhisperX 词级时间戳。
- 自然语言需求解析是规则式关键词提取，不依赖模型，复杂长文本建议改用结构化 brief。
- 旁白刻意做口语化改写，与字幕用词不同是期望行为；验收里的「无内容错配」
  只抓完全说错内容的情况，不做语义级相似度判断。

## License

MIT

## 相关项目

- [anime-avatar-studio](https://github.com/johboby/anime-avatar-studio) — 分层部件拼装 + 参数化表情姿态的动漫角色生成原型
- [publisher-skeleton](https://github.com/johboby/publisher-skeleton) — 本地、有审批、可恢复的半自动多平台发布工作台
- [llm-unit-economics-mvp](https://github.com/johboby/llm-unit-economics-mvp) — 把 token 单价、缓存与边际成本拆开算清楚

## 联系与交流

- **公众号**：揽月界（企业介绍与产品动态）
- **邮箱**：samhoclub@163.com
- **微信**：cy321one
- **博客**：https://johboby.github.io/lanyuejie-blog/
- **问题反馈**：提交 [Issues](https://github.com/johboby/code2video/issues)，或通过邮箱/微信联系
