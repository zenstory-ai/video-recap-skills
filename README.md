<p align="center">
  <img src="https://raw.githubusercontent.com/zenstory-ai/zenstory/main/apps/web/public/brand/zenstory-ai-mark.svg" alt="ZenStory AI" width="76" height="76">
</p>

<h1 align="center">Video Recap Skills</h1>

<p align="center">
  <b>面向编程 Agent 的视频剪辑与解说技能包：覆盖拉片看图、叙事剪辑、配音混音、字幕包装、成片质检与剪映草稿导出，支持 Claude Code、Google Antigravity (AGY)、Codex CLI、OpenCode 与 OpenClaw。</b>
</p>

<p align="center">
  <a href="https://zenstory.ai/zh/video-recap"><b>项目主页</b></a>
  &nbsp;·&nbsp;
  <a href="#核心剪辑与解说工艺"><b>剪辑工艺</b></a>
  &nbsp;·&nbsp;
  <a href="#安装"><b>安装</b></a>
  &nbsp;·&nbsp;
  <a href="#快速开始"><b>快速开始</b></a>
  &nbsp;·&nbsp;
  <a href="#工作原理与配套工具"><b>架构</b></a>
  &nbsp;·&nbsp;
  <a href="README_EN.md"><b>English</b></a>
</p>

<p align="center">
  <a href="https://github.com/zenstory-ai/video-recap-skills/stargazers"><img alt="Stars" src="https://img.shields.io/github/stars/zenstory-ai/video-recap-skills?style=flat-square&color=22D3EE&logo=github&logoColor=white&label=Stars"></a>
  <a href="https://github.com/zenstory-ai/video-recap-skills/releases/latest"><img alt="Release" src="https://img.shields.io/github/v/release/zenstory-ai/video-recap-skills?style=flat-square&color=081431&label=Release"></a>
  <img alt="Skills 2" src="https://img.shields.io/badge/Skills-2-081431?style=flat-square">
  <a href="https://www.python.org/"><img alt="Python 3.10%2B" src="https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white"></a>
  <a href="https://github.com/zenstory-ai/video-recap-skills/actions/workflows/skill-validate.yml"><img alt="CI" src="https://img.shields.io/github/actions/workflow/status/zenstory-ai/video-recap-skills/skill-validate.yml?style=flat-square&label=CI"></a>
  <a href="./LICENSE"><img alt="License MIT" src="https://img.shields.io/badge/License-MIT-1F6FEB?style=flat-square"></a>
</p>

https://github.com/user-attachments/assets/f3c2df0c-6869-4f5b-8f4c-cce70b58b667

> 上方 59 秒横屏解说示例《这一秒过火》是 v0.7 时期的展示成片，归档说明见 [examples/guohuo-60s/](examples/guohuo-60s/)。

## 核心剪辑与解说工艺

大多数自动化剪辑的问题不在模型，而在把片型、编导思路、视听工具与质检混成一团。`video-recap-skills` 围绕单一入口（`skills/video-recap/SKILL.md`）与 `timeline.json` v3 契约，解耦为**极简拉片摸底 → 四大片型独立 Playbook 与公共心法 → 视听原子 CLI 与开源小模型 → 全维度双层质检与单文件看片页**四层体系：

### 1. 四大片型独立工作流（`references/playbooks/`）
- **混剪（`montage-short`，30–60s）**：去原声、纯强节奏 BGM 卡点；`beats.py` 频谱分析自动跳过平淡前奏并吸附重拍/切副歌；前 3 秒爆点前置，避无声张嘴特写（哭喊/痛呼豁免）。
- **原声对白快剪（`dialogue-fastcut`，30–90s）**：留对白、`separate.py`（Demucs + 对白能量守卫）分离原乐换新曲；`tighten.py` 多源去死空隙并按声学低谷落刀，仅长单镜（>5s）按需插 0–3 个 J/L-Cut 反应镜。
- **营销号快节奏解说（`commentary-short`，1–2 分钟）**：强冲突钩子 + 高密说书旁白 + 1–3 段完整爆点原声；支持 `tts.py --speed`（≤1.15x）、自动声量拉齐与避脸避标动态花字。
- **长篇跨集连续解说（`long-form-recap`，15–40 分钟）**：跨 10–40 集极简 `MEDIA_NOTES.md` 拉主线与关系线 → `plan.py` 逐句配镜/通读稿/分抽 QA → 分块长片渲染与章节卡。

### 2. 第 1 层极简拉片与源头防坑
- **字幕停顿分块 + 无声视觉活跃段**：`transcribe.py` 按自然停顿切易读文本块，配合 `probe.py --scenes` 自动标出 ≥10 秒无台词但切点密集的纯画面高光；仅对候选段用 `frames.py` 定向抽图核实。
- **双版本字幕时长错配前置校验**：`probe.py --preflight` 与 `transcribe.py` 自动比对外挂字幕末句与视频总长，第一时间拦住片源/字幕版本错配。
- **便宜确认点与防幻觉铁律**：先对齐钩子、主线与纯文字旁白稿再跑配音/分离/渲染；联网查人物关系仅作摸底，进片事件与台词必须 100% 以本片字幕和抽帧事实为准。

### 3. 视听原子能力、横转竖与通用动态花字
- **VLM 定语义 + 本地 ONNX 小模型精修横转竖**：`reframe.py` 结合 YuNet（人脸 5 点关键点）与 `onnxruntime` YOLOX-s（人物/头肩框）做静态居中精修、抗顶部水印、带 `crop` 局部坐标对齐与 `--split-on-cuts` 跨原生切点拆段；人工精修镜头标 `locked: true` 防覆盖；`export_jianying.py` 完整导出 `cover`/`focus`/`crop` 竖屏构图。
- **声音闭环与双色字幕**：`mix.auto_balance_voices`（含 >48 段长片分块渲染）自动拉齐旁白与原声响度并输出 `voice_bgm_snr_db`；旁白与原声混排自动双色区分；可选 `color.dehaze_luma` 仅校亮度黑电平、不动色相保肤色。
- **通用开源动态花字与 Remotion 打通**：`packaging.py kinetic` 提供 `keyword_pop`/`emphasis`/`chapter_card` 三类通用开源原语，自动避人脸、底栏字幕与原片台标热区（`avoid_rects`），同步映射至剪映文字轨与 Remotion `PackagingOverlay.tsx`。

### 4. 双层非阻塞质检与单文件看片页
- **物理硬伤 vs. 语境提示**：`check.py` 仅对流损坏、缺音画、几何/CFR 异常判 `fail`；闪帧、`±3` 帧残镜、片尾截断、多源字幕偏移、双帧张嘴、源-成片裁丢脸、五点四维封面打分、镜头抖动/曝光跳变与超 2 行字幕汇总至 `review_hints`（模型降级透明写入 `limitations`）。
- **零依赖单文件 `out/qa/report.html`**：`--inspect-dir` 自动生成带本地播放器、`review_hints` 一键跳转与全部抽帧拼图的看片页；传 `--compare prev.mp4` 开启新旧版本同步 A/B 盲评。

## 工作原理与配套工具

整个技能包包含两个自包含技能：**`video-recap`**（四层体系化视频剪辑与解说总编排）和 **`video-reference`**（本地拆解参考成片的信息密度、前 3 秒爆点结构、删废话节奏与片型对齐信号）。

- **开箱即用主依赖 + 开源权重按需缓存**：`pyproject.toml` 正式声明 `[project]` 主依赖（`numpy`、`scipy`、`opencv-python-headless`、`onnxruntime`、`demucs`、`torchaudio`、`soundfile`、`Pillow`）；轻量 Apache-2.0/MIT ONNX 权重（`yunet`、`yolox_s`）由 `_models.py` 首次按 SHA-256 自动校验落本机缓存，不进 git。核心裁剪/渲染/质检仍可纯标准库 + `ffmpeg` 降级运行；外部云端请求仅在显式配置 ASR/TTS 时触发（详见[远程调用披露](skills/video-recap/references/remote-services.md)）。
- **Markdown 记方案，`timeline.json` 做交付**：`BRIEF.md`、`MEDIA_NOTES.md`、`EDIT_PLAN.md`、`PROMO.md` 为人类可读 Markdown；全部 13 支 CLI 围绕单一 `timeline.json` v3 协作，局部返修只重跑单一步骤。

```mermaid
flowchart LR
    src(["源视频 / 字幕 / BGM"]) --> l1["第1层 · 极简拉片<br/>probe · transcribe · frames"]
    l1 --> l2["第2层 · 片型 Playbook<br/>MEDIA_NOTES · EDIT_PLAN"]
    l2 --> tl["timeline.json v3"]
    l3a["第3层 · 精剪与声音<br/>tighten · separate · beats · tts"] -.-> tl
    l3b["第3层 · 取景与包装<br/>reframe · packaging · plan"] -.-> tl
    tl --> render["成片渲染 (-14 LUFS)<br/>render.py → final.mp4"]
    tl --> check["第4层 · 双层质检<br/>check.py → check.json + report.html"]
    tl --> jy["剪映多轨草稿<br/>export_jianying.py"]
```

| 技能 | 组成 | 产出物 |
|---|---|---|
| [`video-recap`](skills/video-recap/) | 6 支核心 CLI（`probe.py`、`frames.py`、`transcribe.py`、`tts.py`、`render.py`、`check.py`）+ 7 支按需配套工具（`plan.py`、`tighten.py`、`separate.py`、`beats.py`、`reframe.py`、`packaging.py`、`export_jianying.py`）+ 4 套 Playbook 与 3 篇公共心法 | `out/final.mp4`、`timeline.json`、`check.json`、`out/qa/report.html`、`out/jianying/` |
| [`video-reference`](skills/video-reference/) | 1 支纯本地参考拆片 CLI（`analyze_reference.py`）：输出 `craft_signals`（前 3 秒爆点、原片压缩比、空隙分布、能量抬升与四大片型对齐提示）与抽帧拼图 | `reference_metrics.json`、`contact_sheet.jpg`、`REFERENCE_NOTES.md` |

## 安装

### 1. 准备运行环境与主依赖

需要 **Python 3.10+** 与 `PATH` 中的 **`ffmpeg` / `ffprobe`**；推荐安装仓库主依赖以开箱启用人声分离、频谱卡点与本地 ONNX 人脸/人物精修：

```bash
brew install ffmpeg          # macOS（如需烧录硬字幕，建议 brew install ffmpeg-full）
pip install -e .             # 安装 numpy/scipy/opencv-python-headless/onnxruntime/demucs/Pillow 等主依赖
python3 scripts/smoke_models.py --download yunet yolox_s   # 可选：预缓存并校验开源 ONNX 权重
```

如需接入云端 ASR 或云端配音，按需配置环境变量（如 `ASR_API_URL` + `ASR_API_KEY`，或 `FISH_API_KEY` / `OPENAI_API_KEY` / `INDEX_TTS_ENDPOINT`），完整说明见[远程调用披露](skills/video-recap/references/remote-services.md)。

### 2. 安装技能到编程 Agent

在 **Claude Code** 中执行：

```text
/plugin marketplace add zenstory-ai/video-recap-skills
/plugin install video-recap-skills@video-recap
```

<details>
<summary><strong>Google Antigravity (AGY) · Codex CLI · OpenCode · OpenClaw 安装方式</strong></summary>

**Google Antigravity (AGY)**：通过 `agy` CLI 一键安装（会导入 `.claude-plugin/plugin.json` 至 `~/.gemini/config/plugins/`，在 Antigravity CLI 与 Antigravity App 中自动同步，可用 `/video-recap` 与 `/video-reference` 调用；详见[官方 Skills 文档](https://antigravity.google/docs/skills)）：

```bash
agy plugin install https://github.com/zenstory-ai/video-recap-skills
agy plugin list
```

也可按需将 `skills/video-recap` 与 `skills/video-reference` 放入工作区 `.agents/skills/`（项目级）或 `~/.gemini/config/skills/`（全局，App / CLI / IDE 通用）。

**Codex CLI**

```bash
codex plugin marketplace add zenstory-ai/video-recap-skills
codex plugin add video-recap-skills@video-recap
```

**OpenCode**：按[官方 Agent Skills 文档](https://opencode.ai/docs/skills/)，项目级技能位于 `.opencode/skills/<name>/SKILL.md`：

```bash
git clone https://github.com/zenstory-ai/video-recap-skills.git
cd video-recap-skills
mkdir -p .opencode
ln -s ../skills .opencode/skills
opencode debug skill
```

**OpenClaw**：克隆仓库后导入插件包：

```bash
openclaw plugins install ./video-recap-skills
openclaw skills list
```

</details>

ClawHub 分发由[显式发布清单](.clawhub/publish.json)管理；历次版本变更见 [CHANGELOG.md](CHANGELOG.md)。

## 快速开始

安装后直接用自然语言告诉 Agent 视频路径与剪辑需求即可：

```text
# 1. 强节奏卡点混剪（montage-short，30–60s，去原声 + 副歌抬升 + 自动重拍吸附）
用 /path/to/ep1.mp4 到 ep4.mp4 和 /path/to/bgm.flac 剪一个 45 秒 3:4 竖屏爆点混剪，前 3 秒高燃前置、卡重拍、跨原生切点逐镜居中并生成 report.html。

# 2. 原声对白快剪（dialogue-fastcut，30–90s，Demucs 分离换曲 + 去空隙 + J/L-Cut 反应镜）
把 /path/to/ep2.mp4 剪成 60 秒原声对白快剪，用 Demucs 分离原片配乐换新 BGM，压掉废话与死空隙，长单镜按需插反应镜并导出剪映草稿。

# 3. 营销号快节奏解说（commentary-short，1–2m，双色字幕 + 动态花字 + 1.1x 配音）
用 /path/to/ep1.mp4 和 ep2.mp4 做一条 80 秒 3:4 快节奏解说，留 2 段完整爆点原声、旁白与原声双色字幕区分，加避脸避标动态花字并导出剪映草稿。

# 4. 长篇跨集解说与参考拆片（long-form-recap / video-reference）
把 /path/to/ep1..ep10.mp4 做成 20 分钟跨集连续解说；或先拆解 /path/to/reference.mp4 的前 3 秒钩子与信息密度生成 REFERENCE_NOTES.md。
```

## 剪映草稿导出预览

成片渲染之外，支持导出分轨清晰的剪映/CapCut 草稿继续精修：

<img alt="导出的剪映多轨草稿：原片、解说、BGM、音效与字幕分轨可编辑" src="docs/jianying-export.jpg" width="100%">

## 文档导航

| 类别 | 文档链接 |
|---|---|
| **四大片型与公共心法** | [混剪 30-60s](skills/video-recap/references/playbooks/montage-short.md) · [原声对白快剪 30-90s](skills/video-recap/references/playbooks/dialogue-fastcut.md) · [营销号解说 1-2m](skills/video-recap/references/playbooks/commentary-short.md) · [长篇跨集解说 15-40m](skills/video-recap/references/playbooks/long-form-recap.md) · [节奏与爆点](skills/video-recap/references/craft/pacing-and-story.md) · [取景与文字](skills/video-recap/references/craft/framing-and-text.md) · [声音与配乐](skills/video-recap/references/craft/sound-and-music.md) |
| **工具契约与远程边界** | [timeline.json v3 契约](skills/video-recap/references/timeline-schema.md) · [包装与音效](skills/video-recap/references/packaging-and-sfx.md) · [剪映草稿导出](skills/video-recap/references/jianying-export.md) · [远程调用披露](skills/video-recap/references/remote-services.md) |
| **仓库架构与边界** | [仓库架构说明](docs/architecture.md) · [生产能力边界与验收原则](docs/production-boundaries.md) · [多轨时间线与剪映协议](docs/timeline-and-jianying.md) · [单测体系](tests/README.md) |
| **案例与写作参考** | [《这一秒过火》归档案例](examples/guohuo-60s/) · [影视解说文案指南](docs/video-recap-script-writing.md) · [AI 视频分析防编造指南](docs/ai-video-analysis-without-invented-plot.md) |

## 致谢与许可

- 感谢 [LINUX DO](https://linux.do) 社区的讨论与反馈；剪映草稿协议参考了 [pyJianYingDraft](https://github.com/GuanYixuan/pyJianYingDraft)、[capcut-mate](https://github.com/Hommy-master/capcut-mate) 与 [duo-video](https://github.com/duoec/duo-video)。
- MIT License，详见 [LICENSE](LICENSE)。

## ZenStory AI 开源矩阵

| 项目 | 定位与用途 |
| --- | --- |
| [oh-story-claudecode](https://github.com/zenstory-ai/oh-story-claudecode) | 网文写作 Skill 包：扫榜、拆书、正文创作、去 AI 味精修与封面生成 |
| [drama-skills](https://github.com/zenstory-ai/drama-skills) | AI 短剧 / 漫剧创作 Skill 合集：剧本、角色资产、分镜、提示词与独立审稿 |
| [novel-to-game](https://github.com/zenstory-ai/novel-to-game) | 小说改编互动游戏 Skill 合集：原著拆解、运行环境构建与实机盲玩验收 |
| [video-recap-skills](https://github.com/zenstory-ai/video-recap-skills) | 通用 AI 视频剪辑与解说技能包：剪辑与解说工艺、本地执行工具、动效包装与剪映导出（本仓库） |
| [oh-story-dsh](https://github.com/zenstory-ai/oh-story-dsh) | DeepSeek Harness 社区插件，集成小说、短剧、游戏与视频解说工作台 |
| [zenstory](https://github.com/zenstory-ai/zenstory) | 对话即创作的 AI 小说写作工作台（[app.zenstory.ai](https://app.zenstory.ai)） |
