<p align="center">
  <img src="https://raw.githubusercontent.com/zenstory-ai/zenstory/main/apps/web/public/brand/zenstory-ai-mark.svg" alt="ZenStory AI" width="76" height="76">
</p>

<h1 align="center">Video Recap Skills</h1>

<p align="center">
  <b>面向编程 Agent 的视频剪辑与解说技能包：让 Agent 替你拉片看图、梳理剧情、剪辑混音、配音加字幕、生成本地看片报告，并导出可继续精修的剪映 / CapCut 多轨草稿。支持 Claude Code、Google Antigravity (AGY)、Codex CLI、OpenCode 与 OpenClaw。</b>
</p>

<p align="center">
  <a href="https://zenstory.ai/zh/video-recap"><b>项目主页</b></a>
  &nbsp;·&nbsp;
  <a href="#能剪什么片子"><b>能剪什么片子</b></a>
  &nbsp;·&nbsp;
  <a href="#一套片子怎么跑下来"><b>工作流程</b></a>
  &nbsp;·&nbsp;
  <a href="#安装"><b>安装</b></a>
  &nbsp;·&nbsp;
  <a href="#快速开始"><b>快速开始</b></a>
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

把本地视频和剪辑要求直接发给编程 Agent，它就能完成从拉片看图到成片渲染的全过程：先读字幕与定向抽帧摸清剧情，和你核对开场钩子和文字稿，再执行精剪、人声分离、横转竖构图、配音混音与字幕包装，最后输出成片、本地看片对比页以及剪映多轨草稿。整个仓库把编导判断留给多模态 Agent，把确定性的音视频处理收口到一组本地命令行工具里，所有环节围绕同一份 `timeline.json` 协作，改一处镜头或一句台词只需局部重跑。

## 能剪什么片子

项目内置四套独立片型方案，Agent 开工前会先确认你的目标片型，只加载对应流程与验收标准：

- **高燃卡点混剪（30–60 秒）**：去掉原声，靠强节奏音乐与情绪曲线推进。开场前 3 秒先把最抓人的动作或结果前置，再靠频谱分析跳过平淡前奏，把切点对齐重拍并在高潮自然切入副歌，同时避开无声张嘴说话特写。
- **原声对白快剪（30–90 秒）**：保留演员原声对白，用 Demucs 先把原片背景音乐和人声分离，只留干净对白再铺新配乐，避免两首音乐打架。工具会自动压掉句间死空隙并在声音低谷落刀，删掉寒暄与过场，仅在单镜头偏长时按需插入两三秒听者反应镜。
- **快节奏剧情解说（1–2 分钟）**：用强冲突钩子和高密度说书旁白带节奏，同时留出 1–3 段完整不截字的爆点原声。旁白与原声混排时自动用双色字幕区分，支持合成期不超过 1.15 倍的适度语速设定（渲染期不强压音频）、自动拉齐响度，以及自动避开人脸和底栏字幕的重点词弹出花字。
- **长篇跨集连续解说（15–40 分钟）**：适合 10–40 集电视剧或短剧的“一口气看完”。每集先压缩成 10–20 行的精简拉片笔记，通读串起主线与人物关系后再写分段大纲和通读稿，按实测配音时长逐句配镜、自动分块渲染并加上章节卡。

## 一套片子怎么跑下来

1. **拉片摸底与先核稿再渲染**：开工前先检查素材、字幕时长是否与视频错配以及本机工具环境；外挂字幕存在时间偏移时可用本机 Whisper 做词级对齐。接着按自然停顿把字幕切成易读文本块，并结合场景切点标出“十秒以上没台词但镜头切换密集”的动作高光段，只对选中的候选段抽帧核实。如果授权联网，Agent 可以先查角色关系和剧集脉络，但真正剪进成片的事件和台词一律以本片字幕和抽帧事实为准。开剪前会先和你对齐开场钩子、主线和纯文字旁白稿，确认后再跑配音、人声分离与渲染，减少返工。
2. **精剪、声音与横转竖构图**：剪辑阶段按片型调用对应工具完成去空隙、声画错开反应镜、Demucs 分离与对白补声、音乐重拍对齐等处理。横屏转竖屏时，由 Agent 看图决定每段保留哪位角色，再由本地开源小模型 YuNet 和 YOLOX-s 分别识别人脸关键点与人物头肩框来精修主体居中位置，支持镜头内平滑缓移（`pan`）以及按原生切点自动拆段，避免正反打镜头切丢说话人；人工调好的镜头可锁定防覆盖。混音阶段自动拉齐旁白与原声响度、保持配乐平稳垫底，需要提亮灰蒙画面时也只微调亮度对比度而不偏肤色。
3. **动态花字与 Remotion 叠加**：需要画面文字强调时，内置重点词弹出、情绪短标题与章节卡三类动态文字样式，自动避开人脸、底栏字幕和画面四角台标。装有 Node 环境时，这些文字数据会直接同步给 Remotion 模板渲染流畅动效，否则优雅退回静态透明图层。
4. **本地看片质检与剪映草稿导出**：渲染完成后，`check.py` 会把真正的文件损坏判为失败，而把闪帧、切点漏出的残镜头、话没说完、张嘴配旁白、竖屏裁丢人脸、封面清晰度亮度、镜头抖动和字幕超行等需要人工拿主意的问题按秒数汇总，输出缓移与换焦点接缝四连帧预览，并生成单文件本地看片页 `out/qa/report.html`——内置播放器、问题时间点一键跳转、全部抽帧拼图，还能把新旧两版视频并排做同步盲评，或与参考片节奏基线对照。需要手动精修时，一键导出分轨清晰的剪映 / CapCut 草稿，完整保留竖屏裁切构图、可编辑花字、自动生成的标准响度混音轨与静音保留的分轨素材，并附带导出后成片帧数与 AAC 音画偏移检查工具。

## 架构与两个自包含技能

仓库包含两个可独立安装的技能：**`video-recap`** 负责完整的视频剪辑与解说生产；**`video-reference`** 按需在本地拆解一条或多条你喜欢的参考成片，提取前 3 秒钩子细抽帧、画幅版式、剧情压缩密度、删废话节奏和配乐起伏，生成不含原片剧透的参考笔记 `REFERENCE_NOTES.md` 与风格基线 `reference_metrics.json`。

项目所有方案和笔记都保存为人类可直接修改的 Markdown（`BRIEF.md`、`MEDIA_NOTES.md`、`EDIT_PLAN.md`、`PROMO.md`），全部命令行工具则围绕同一份 `timeline.json` v3 读写交接。

```mermaid
flowchart LR
    src(["源视频 / 字幕 / 配乐"]) --> l1["1. 拉片摸底<br/>probe · transcribe · frames"]
    l1 --> l2["2. 选片型与写稿<br/>MEDIA_NOTES · EDIT_PLAN"]
    l2 --> tl["timeline.json v3"]
    l3a["精剪与声音<br/>tighten · separate · beats · tts"] -.-> tl
    l3b["构图与包装<br/>reframe · packaging · plan"] -.-> tl
    tl --> render["渲染成片 (-14 LUFS)<br/>render.py → final.mp4"]
    tl --> check["本地质检与看片页<br/>check.py → check.json + report.html"]
    tl --> jy["剪映多轨草稿<br/>export_jianying.py"]
```

| 技能 | 包含内容 | 主要产出 |
|---|---|---|
| [`video-recap`](skills/video-recap/) | 6 支核心工具（探测、抽帧、转写、配音、渲染、质检）、7 支按需配套工具（长篇配镜、人声分离、音乐卡点、对白精剪、横转竖、花字包装、剪映导出）、4 套片型方案与 3 篇公共心法 | `out/final.mp4`、`timeline.json`、`check.json`、`out/qa/report.html`、`out/jianying/` |
| [`video-reference`](skills/video-reference/) | 纯本地参考拆片工具 `analyze_reference.py`，支持单片拆解与多片风格基线聚合，输出前 3 秒细抽帧、全片拼图与节奏声画指标 | `reference_metrics.json`、`hook_3s.jpg`、`contact_sheet.jpg`、`REFERENCE_NOTES.md` |

## 安装

### 1. 准备运行环境

需要 **Python 3.10+** 以及 `PATH` 中的 **`ffmpeg` / `ffprobe`**。安装项目主依赖即可开箱使用 Demucs 人声分离、频谱卡点与本地 ONNX 人脸人物检测；如果只做基础剪辑、渲染和物理质检，核心工具也可以只靠 Python 标准库和 `ffmpeg` 运行。开源 ONNX 模型权重（YuNet、YOLOX-s）会在首次使用时按 SHA-256 校验并缓存到 `~/.cache/video-recap/models`，不随代码仓库分发。

```bash
brew install ffmpeg          # macOS（如需烧录硬字幕，建议安装 brew install ffmpeg-full）
pip install -e .             # 安装 numpy、scipy、opencv-python-headless、onnxruntime、demucs、Pillow 等依赖
python3 scripts/smoke_models.py --download yunet yolox_s   # 可选：提前缓存并校验开源模型权重
```

核心链路默认在本地运行；只有在你显式配置云端语音转写或云端配音环境变量（如 `ASR_API_URL` / `ASR_API_KEY`、`FISH_API_KEY`、`OPENAI_API_KEY`、`INDEX_TTS_ENDPOINT`）时才会发起外发请求，完整清单见[远程调用披露](skills/video-recap/references/remote-services.md)。

### 2. 安装技能到编程 Agent

在 **Claude Code** 中执行：

```text
/plugin marketplace add zenstory-ai/video-recap-skills
/plugin install video-recap-skills@video-recap
```

<details>
<summary><strong>Google Antigravity (AGY) · Codex CLI · OpenCode · OpenClaw 安装方式</strong></summary>

**Google Antigravity (AGY)**：通过 `agy` CLI 一键安装，会自动导入 `.claude-plugin/plugin.json` 并在 Antigravity CLI 与 App 中同步生效，安装后可用 `/video-recap` 和 `/video-reference` 调用（详见[官方 Skills 文档](https://antigravity.google/docs/skills)）：

```bash
agy plugin install https://github.com/zenstory-ai/video-recap-skills
agy plugin list
```

也可以直接把 `skills/video-recap` 与 `skills/video-reference` 放进工作区的 `.agents/skills/`，或放进全局目录 `~/.gemini/config/skills/`。

**Codex CLI**

```bash
codex plugin marketplace add zenstory-ai/video-recap-skills
codex plugin add video-recap-skills@video-recap
```

**OpenCode**：按[官方 Agent Skills 文档](https://opencode.ai/docs/skills/)，将技能链接到 `.opencode/skills/`：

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

ClawHub 分发清单见 [.clawhub/publish.json](.clawhub/publish.json)，历次版本变更见 [CHANGELOG.md](CHANGELOG.md)。

## 快速开始

装好后不用记命令行参数，直接用自然语言把视频路径和想法告诉 Agent 即可：

```text
# 1. 高燃卡点混剪（30–60 秒）
用 /path/to/ep1.mp4 到 ep4.mp4 和 /path/to/bgm.flac 剪一条 45 秒 3:4 竖屏高燃混剪，
前 3 秒把最燃的反击放最前面，切点踩重拍、高潮进副歌，出完片给我看对比报告。

# 2. 原声对白快剪（30–90 秒）
把 /path/to/ep2.mp4 里主角反击那场戏剪成 60 秒竖屏快剪，
把原片配乐分离掉换成新 BGM，删掉废话和停顿但别切残台词，顺便导一份剪映草稿。

# 3. 快节奏剧情解说（1–2 分钟）
用 /path/to/ep1.mp4 和 ep2.mp4 做一条 80 秒 3:4 竖屏快节奏解说，
先给我看钩子和旁白稿再配音，中间留 2 段完整爆点原声，旁白和原声字幕分颜色，重点词加点花字。

# 4. 长篇跨集解说，或先拆一部参考片
把 /path/to/ep1..ep10.mp4 做成 20 分钟连续剧情解说；
或者先帮我拆解 /path/to/reference.mp4 的前 3 秒开场和叙事节奏，整理成参考笔记再按同风格剪。
```

## 剪映草稿导出预览

成片渲染之外，可以一键导出带竖屏构图、花字、标准混音与静音保留分轨的剪映 / CapCut 草稿继续精修：

<img alt="导出的剪映多轨草稿：原片、解说、BGM、音效与字幕分轨可编辑" src="docs/jianying-export.jpg" width="100%">

## 文档导航

| 类别 | 文档链接 |
|---|---|
| **四套片型与剪辑心法** | [混剪 30-60s](skills/video-recap/references/playbooks/montage-short.md) · [原声对白快剪 30-90s](skills/video-recap/references/playbooks/dialogue-fastcut.md) · [快节奏解说 1-2m](skills/video-recap/references/playbooks/commentary-short.md) · [长篇跨集解说 15-40m](skills/video-recap/references/playbooks/long-form-recap.md) · [节奏与爆点](skills/video-recap/references/craft/pacing-and-story.md) · [取景与文字](skills/video-recap/references/craft/framing-and-text.md) · [声音与配乐](skills/video-recap/references/craft/sound-and-music.md) |
| **工具契约与远程边界** | [timeline.json v3 契约](skills/video-recap/references/timeline-schema.md) · [动态花字与音效](skills/video-recap/references/packaging-and-sfx.md) · [剪映草稿导出](skills/video-recap/references/jianying-export.md) · [远程调用披露](skills/video-recap/references/remote-services.md) |
| **仓库架构与工程规范** | [仓库架构说明](docs/architecture.md) · [生产能力边界与验收原则](docs/production-boundaries.md) · [多轨时间线与剪映协议 (EN)](docs/timeline-and-jianying.md) · [单测体系](tests/README.md) |
| **实战与选型指南** | [影视解说文案指南](docs/video-recap-script-writing.md) · [AI 视频分析防编造指南](docs/ai-video-analysis-without-invented-plot.md) · [导出剪映草稿继续精修](docs/capcut-jianying-draft-export.md) · [开源 AI 影视解说工具对比](docs/open-source-ai-video-recap-tools.md) |

## 致谢与许可

- 感谢 [LINUX DO](https://linux.do) 社区的讨论与反馈；剪映草稿协议参考了 [pyJianYingDraft](https://github.com/GuanYixuan/pyJianYingDraft)、[capcut-mate](https://github.com/Hommy-master/capcut-mate) 与 [duo-video](https://github.com/duoec/duo-video)。
- MIT License，详见 [LICENSE](LICENSE)。

## ZenStory AI 开源矩阵

| 项目 | 定位与用途 |
| --- | --- |
| [oh-story](https://github.com/zenstory-ai/oh-story) | 网文写作 Skill 包：扫榜、拆书、正文创作、去 AI 味精修与封面生成 |
| [drama-skills](https://github.com/zenstory-ai/drama-skills) | AI 短剧 / 漫剧创作 Skill 合集：剧本、角色资产、分镜、提示词与独立审稿 |
| [novel-to-game](https://github.com/zenstory-ai/novel-to-game) | 小说改编互动游戏 Skill 合集：原著拆解、运行环境构建与实机盲玩验收 |
| [video-recap-skills](https://github.com/zenstory-ai/video-recap-skills) | 通用 AI 视频剪辑与解说技能包：剪辑与解说工艺、本地执行工具、动效包装与剪映导出（本仓库） |
| [oh-story-dsh](https://github.com/zenstory-ai/oh-story-dsh) | DeepSeek Harness 社区插件，集成小说、短剧、游戏与视频解说工作台 |
| [zenstory](https://github.com/zenstory-ai/zenstory) | 对话即创作的 AI 小说写作工作台（[app.zenstory.ai](https://app.zenstory.ai)） |
