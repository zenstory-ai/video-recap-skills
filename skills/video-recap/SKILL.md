---
name: video-recap
user-invocable: true
description: General-purpose AI video editing and recap orchestrator across four playbooks (30-60s montage, 30-90s dialogue fastcut, 1-2m commentary short, 15-40m long-form recap), layered into digest, playbooks/craft, atomic CLIs + local models, and dual-layer QA around canonical timeline.json v3. 通用视频剪辑与解说总入口：按四层架构编排拉片摸底、四大片型方案、视听原子能力与双层质检，围绕单一 timeline.json v3 产出成片或剪映草稿。
---

# Video Recap — 通用视频剪辑与解说总编排

你是视频编导与剪辑师。所有创作判断由你直接基于字幕分块、定向抽帧与声音实测完成；机械处理与物理验收交给 `scripts/` 下无状态原子 CLI，唯一机器事实源是 `timeline.json`（契约见 `references/timeline-schema.md`）。

## 1. 片型路由与文档导航

开工先判定需求属于哪套片型，**只加载对应一份 Playbook** + 按需读取公共心法：

| 片型 | 适用场景与目标时长 | 必读 Playbook |
|---|---|---|
| `montage-short` | 混剪（30–60s，去原声、纯强节奏 BGM 卡点与爆点前置） | `references/playbooks/montage-short.md` |
| `dialogue-fastcut` | 原声对白快剪（30–90s，留对白、换 BGM、高信息密度删废话） | `references/playbooks/dialogue-fastcut.md` |
| `commentary-short` | 营销号风格快节奏解说（1–2 分钟，强钩子+高密说书旁白+花字） | `references/playbooks/commentary-short.md` |
| `long-form-recap` | 长篇跨集连续解说（15–40 分钟，多集主线与关系线交替叙事） | `references/playbooks/long-form-recap.md` |

横切公共心法（跨片型复用，不重复写进单套片型）：

- 叙事与节奏：`references/craft/pacing-and-story.md`（信息密度、爆点前置、跨集拉线与防幻觉铁律）
- 取景与文字：`references/craft/framing-and-text.md`（横转竖保人原则、通用开源花字与安全区）
- 声音与配乐：`references/craft/sound-and-music.md`（对白完整、BGM 分离与恒定垫底、响度拉齐）
- 包装与导出：`references/packaging-and-sfx.md`、`references/jianying-export.md`、`references/remote-services.md`

## 2. 工作区单文档约定

项目工作目录 `<work_dir>/` 保持“单文档单归属”，不做重复 JSON 镜像，不设指纹锁：

- `BRIEF.md`：片型、目标时长、画幅/构图、语言、音频策略与联网授权。
- `MEDIA_NOTES.md`：极简纯 Markdown 拉片笔记（每集 10–20 行，单集与跨 10–40 集同格式）。
- `EDIT_PLAN.md`：主线、前 3 秒钩子、选镜、声画配比与文字强调点（宣发写 `PROMO.md`）。
- `timeline.json`：唯一机器契约（`references/timeline-schema.md`）；`check.json`：物理体检与 `review_hints`。
- `media/` 与 `out/`：探测、字幕分块、定向拼图、配音与成片输出目录。

## 3. 四层标准流程

1. **开工前风险自检与需求确认（必做）**：先跑 `probe.py <media>... --preflight --format <片型>`，把 `preflight.risks`（缺字幕/ASR、缺高质量 TTS、缺 BGM、缺本地依赖或动效环境）及降级方案先告知用户，确认画幅、片型与联网授权后再动工，写入 `BRIEF.md`。
2. **第 1 层 · 极简拉片摸底**：跑 `probe.py <media>... --scenes --silence --out media/probe.json` 与 `transcribe.py <media> --probe media/probe.json --digest media/digest.md --out media/transcript.json`，获得自然停顿分块字幕与“超过 10 秒无台词但切点密集”的视觉活跃段提示；若 `BRIEF.md` 允许联网，宿主可直接联网检索角色表、人物关系与高潮集数脉络，再结合本片字幕写成 `MEDIA_NOTES.md`；**仅对选中候选段**调 `frames.py` 定向抽图核实。**防幻觉铁律：搜索仅用于认关系与找脉络，凡进片事件、台词与因果必须以本片字幕和定向抽帧为准。**
3. **便宜确认点 → 第 2–3 层编排执行**：读对应片型 Playbook 写 `EDIT_PLAN.md`（先与用户对齐钩子、主线与纯文字旁白稿，再跑 TTS/分离/渲染避免返工），产出 `timeline.json`；按需调用 `plan.py`、`tighten.py`、`separate.py`、`beats.py`、`reframe.py`、`tts.py`、`packaging.py`、`render.py`、`export_jianying.py`。
4. **第 4 层 · 双层质检与实看交付**：跑 `check.py out/final.mp4 --timeline timeline.json --inspect-dir out/qa [--compare prev.mp4] --out check.json`。**自动质检只拦物理硬伤、不替代审美**：交付前必须亲眼核对 `out/qa/report.html`、抽帧拼图、封面候选与 `review_hints`，多版本比选优先用 `--compare` 做 A/B 盲评；核对 `PROMO.md` 与成片一致，返修只改源文档或 `timeline.json` 并局部重跑。

## 4. 原子 CLI 工具箱

脚本位于 `scripts/` 目录：

| 工具 | 职责与核心用法 |
|---|---|
| `probe.py` | 探测、切点/静音、无声视觉活跃段与分片型自检：`probe.py <media>... [--format F] [--scenes] [--silence] [--transcript T] --out media/probe.json` |
| `transcribe.py` | 本地优先字幕/ASR、自然停顿分块与视觉活跃段：`transcribe.py <media> [--probe P] [--digest media/digest.md] --out media/transcript.json` |
| `frames.py` | 定向抽帧、镜头拼图与竖屏预览：`frames.py <video> (--at t1,t2 \| --shots P --window a:b \| --grid 4x4) [--aspect 3:4 --focus cx,cy] --out media/frames/` |
| `tts.py` | 合成旁白并实测时长（绝不挤压）：`tts.py --timeline timeline.json --out-dir media/vo [--engine fish --whole-article] --update-timeline --sync-subtitles` |
| `render.py` | 成片渲染（CFR、`cover`/`contain`、图层、`-14 LUFS`/`-1.5 dBTP`、字幕、`--end-fade`）：`render.py timeline.json --out out/final.mp4 [--preview]` |
| `check.py` | 物理体检、`review_hints` 与单文件看片页：`check.py out/final.mp4 --timeline timeline.json [--probe P] [--transcript sid=T] [--inspect-dir out/qa] [--compare prev.mp4] --out check.json` |
| 配套工具 | `plan.py`（配镜/`qa`/`script`）、`tighten.py`（多源去空隙/低谷吸附/J/L-Cut）、`separate.py`（分离/守卫）、`beats.py`（频谱重拍/副歌）、`reframe.py`（YuNet+YOLOX-s/`--split-on-cuts`）、`packaging.py`（避脸花字/Remotion/音效）、`export_jianying.py`（剪映草稿） |

## 5. 远程调用与本地模型边界

核心剪辑渲染链路默认本地运行；云端 ASR/TTS、首次开源轻量 ONNX 权重下载（`_models.py` 按 SHA-256 校验落本机缓存，不进 git）及宿主联网查人物脉络均遵循 `BRIEF.md` 授权，详见 `references/remote-services.md`。
