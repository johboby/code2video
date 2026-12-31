# code2video 1.0 产品说明

> 从「代码自动生成视频」的学术范式出发，落地为**可复用、可审计、可批量、可发布**的确定性视频构建产品。

学术依据见 [`docs/研究_代码生成视频范式.md`](docs/研究_代码生成视频范式.md)（16 个范式卡、25 条权威引用），
落地状态见 [`docs/范式落地对照.md`](docs/范式落地对照.md)。

## 一、产品定位

近三十年的学术主干是**表示与语义**：Fran 的行为/事件语义、TAO 的时序代数、timeslice grammar、
Vega-Lite/Draco 的硬软约束；近两年的 Code2Video / TheoremExplainAgent 证明的是「分工结构有效、
空间布局仍是短板」（去掉 Planner 后美学分 79.0→38.1），而不是生成模型能取代确定性渲染。

因此本产品的护城河不在接更强的模型，而在把四件「硬」的事做到可验证：
**规范化 IR → 内容寻址构建 → 标准化门禁 → 来源谱系**。LLM/人工只出现在规划与诊断旁路，
渲染关键路径完全确定性。

## 二、三层产品形态

| 层 | 面向 | 能力 |
| --- | --- | --- |
| 内核层 | 工程师 | 声明式 spec / IR、Pillow 逐帧渲染、FFmpeg 编码、插件场景、编程式 `Composition` API |
| 工作台层 | 运营与专业创作者 | 需求简写与配方、模板化批量、批量成品交付与总览台、增量构建、门禁报告、品牌配色令牌、多画幅、Remotion 导出 |
| 创作层 | 创作者 | 成片反推、跨片剪辑、跨代谱系、逐词字幕、自动修复与出片前预检 |

商业/落地价值集中在**工作台层的「批量变体 + 品牌令牌锁定 + 质量门禁」**——这正是学术证据所支持的能力边界
（范式 16）。

## 三、核心工作流

```bash
# 1) 写需求（或直接用 spec / 自然语言 brief）
python -m code2video --brief brief.json --plan

# 2) 出片前自检与自动修复
python -m code2video --spec spec.json --preflight
python -m code2video --spec spec.json --autofix fixed.json

# 3) 一键产品构建：IR → 约束 → 渲染 → 验收 → 门禁 → 构建清单 → 审片台 → 交付目录
python -m code2video --spec spec.json --product-build ./delivery --standard streaming

# 3b) 批量成品：一份清单 → 多支独立成品包 + 离线总览台
python -m code2video --product-batch batch.json --batch-out ./batch_delivery
python -m code2video --product-batch batch.json --batch-out ./batch_delivery --only-changed

# 4) 单独查询任一环节
python -m code2video --paradigms            # 学术范式落地对照
python -m code2video --timeline-check       # 11 条时间线代数律
python -m code2video --emit-ir ir.json      # 规范化 IR
python -m code2video --layout-solve         # 硬软约束报告
python -m code2video --gate video.mp4       # L0/L1/L2 标准门禁
python -m code2video --build-manifest m.json --spec spec.json
python -m code2video --provenance video.mp4 # 跨代来源谱系树
python -m code2video --tech-audit          # 工程质量体检（不产视频）
python -m code2video --architecture        # 架构依赖图与分层
python -m code2video --contracts           # 命令契约矩阵
python -m code2video --baseline-check      # 命令输出漂移核对
python -m code2video --api-check           # API 破坏性变更核对
python -m code2video --impact voice        # 变更影响面
python -m code2video --health              # 工程健康总览（聚合 7 套门禁）
python -m code2video --health-fresh        # 强制重跑，忽略整体结论缓存
python -m code2video --cache-stats         # 门禁缓存命中统计
code2video --version                       # 安装后任意目录可用
code2video --landing-out landing.html       # 科研极简落地页（单文件无外链）
code2video --landing-check                  # 页面与真值同步核对
code2video --site-out site                   # 静态发布源（Pages 可用）
code2video --ci-scaffold ci.yml              # GitHub Actions workflow
code2video --pages-scaffold pages.yml         # Pages 发布 workflow
code2video --deploy-sim site.tar              # 本地部署模拟
code2video --serve                             # 产品 MVP 工作台
code2video --mvp-selftest                      # 工作台无渲染自检（61 项）
```

`--serve` 是本地零依赖工作台：需求排队出片，预检、自动修复、语音工作台、
逐句配音清单与音轨体检都在渲染前完成，error 级问题拦为 `BLOCKED`。
`GET /api/assets` 提供已交付成片的脱敏素材库索引，可一次选最多 4 支做跨片
重混；`remix_sources` / `remix_picks` 由接入层校验，清单由服务端生成，
谱系随新片报告落盘。已进入渲染的任务取消返回 409，不产生假状态。

`--product-build` 产出目录就是一份完整交付物：

| 文件 | 作用 |
| --- | --- |
| `video.mp4` / `report.json` | 成片与渲染报告（含输入快照、谱系、产品标记） |
| `verify.json` | 42 项成片验收 |
| `gate.json` | L0/L1/L2 分层门禁 |
| `build_manifest.json` | 缓存键、输入清单、工具版本、产物哈希、可复现承诺 |
| `ir.json` | 规范化 IR（schema 版本 + 内容哈希 + spec 无损投影） |
| `constraints.json` | 硬约束违规与软约束评分 |
| `paradigms.json` | 16 个学术范式的落地状态 |
| `delivery.json` / `DELIVERY.md` | 可发布结论、复现命令、承诺与边界 |

**发布策略**：验收 PASS + 门禁 L0 PASS + 约束 PASS + IR/清单复算一致 + 预览媒体与成品包齐全 → 可发布（退出 0）；
任一失败仍产出全部报告供诊断，但退出码 2（阻断发布）。样例见
[`examples/product_delivery/`](examples/product_delivery/)。

## 四、质量体系

### 42 项成片验收（`--verify`）

覆盖视频/音轨参数、响度与真峰值、语音覆盖与裁切、词级时间码、布局自检、确定性、
Remotion 导出、成片反推、设计令牌、diff、声学验真、剪辑来源、跨代谱系，
**产品交付契约自洽**（第 39 项）、**标准门禁口径可判定**（第 40 项）、
**交付媒体与成品包齐全**（第 41 项）与**审片台离线自洽**（第 42 项）。

### L0 / L1 / L2 分层门禁（`--gate`）

| 层 | 内容 | 策略 |
| --- | --- | --- |
| L0 确定性断言 | 响度、真峰值、字幕 CPS/行宽/重叠、词时间码单调、确定性、布局硬约束、零裁切 | 失败即阻断发布 |
| L1 启发式评分 | 语音覆盖与节奏、布局平衡、对齐密度 | 只给评分与候选重排建议 |
| L2 语义评审 | 事实正确、逻辑连贯、视觉相关性 | 需人工/VLM 抽检，**不自动判定** |

依据 EBU R128/R128s1、Ofcom/FCC/CTA-608/EBU-TT-D、Draco 硬约束与
Code2Video 的 Critic 有效性结论。三种口径：

| `--standard` | 响度 | 字幕 |
| --- | --- | --- |
| `streaming`（默认） | −16 LUFS ±1、≤ −1 dBTP | 中文校准：≈9 全角字/秒、≈18 全角字/行 |
| `streaming-strict` | 同上 | Ofcom 严格：17 CPS、32 字符/行 |
| `ebu-r128` | −23 LUFS ±0.5、≤ −1 dBTP、短时 ≤ −18 LUFS | Ofcom 严格 |

中文阈值由「1 全角字 ≈ 2 拉丁字符宽度」折算推得，**不是**英语监管阈值的直接照搬
（研究报告明确指出需自行校准）。

### 可复现承诺（明确分层）

- 同引擎版本 + 同平台：MP4 逐位一致（渲染器 `deterministic` 检查）；
- 跨版本：只承诺**帧哈希一致**，不承诺码流逐位一致（FFmpeg 版本默认参数差异）；
- 缓存键 = hash(规范化 spec, 引擎版本, 字体哈希, 素材哈希, 编码参数, RNG seed)；
- 帧是内容寻址 PNG，成片是「帧序列哈希 + 编码参数」的函数。

## 五、编程式 API

```python
from code2video import (product_deliver, paradigm_map, gate_report,
                        ir_from_spec, check_laws, build_key, seq, par, repeat,
                        atom)

# 一键产品交付
r = product_deliver(spec, "./delivery", standard="streaming")

# 范式 / 门禁 / IR / 代数 / 构建键均可单独复用
pm = paradigm_map(".")
laws = check_laws()
ir = ir_from_spec(spec)
key = build_key(spec, engine_version="1.0.0")["key"]
t = repeat(seq(atom(30, "a"), atom(45, "b")), 3)
```

## 六、承诺与边界（如实说明）

- **语音**：本环境未接入神经 TTS 服务时成片音轨仍是本地韵律合成器，不等于真人录音；
  已留 `--voice-backend edge` 类路径、词边界时间码与音色 SSML 特性表，接入即可替换，
  画面帧缓存可全量复用。对齐回读契约不内置 MFA/Kaldi 权重，外部对齐器经 `from_external()` 注入。
- **子集落地**：P5 三智能体闭环、P12 NLE 形式化、P13 C2PA、P15 Remotion 双向编辑
  按研究结论有意只做子集/接口级，对照表标「◐ 子集」，不宣称完整实现。
- **IR 与 Remotion**：导出的是可编辑前端工程，不是渲染器的逐帧复刻；双向保真限定可表达子集。
- **门禁与标准**：中文 CPS/行宽、短时响度近似口径、L1 软评分均为自建校准/启发式，
  对外只承诺 L0 层的量化结果；L2 自动指标不等同于人类观感。
- **老成片**：13 支历史成片报告不含输入快照，反推为有损（可用 `--attach-snapshot` 补挂），
  门禁检查对它们标「不适用/结构检查」而非假装可追溯。

## 七、目录

```
code2video/            引擎源码（paradigm / standards / buildgraph / ir /
                       timeline / constraints / alignment / product_build 为本版新增）
docs/                  学术研究报告 + 范式落地对照 + 配图
examples/              需求样例、spec、剪辑清单、配色令牌、产品交付样例
product/               一键构建脚本
output/                成片与报告
```
