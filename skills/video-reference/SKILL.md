---
name: video-reference
user-invocable: true
description: Analyze a finished reference video locally to extract craft signals (hook structure, compression density, pause trimming, audio/BGM rhythm, text emphasis) ahead of shot metrics, and distill reusable REFERENCE_NOTES.md aligned to the four editing playbooks. 按需拆解优秀成片：优先实测信息密度、前3秒爆点、删废话方式、声画节拍与文字强调，再看镜长切点，产出可对齐四大片型的脱敏参考笔记 REFERENCE_NOTES.md。
---

# Video Reference — 成片节奏与手法拆解

本技能按需拆解一部**已完成的优秀成片**，用纯本地脚本提取内容节奏与声画信号、配合抽帧拼图，沉淀一份脱敏且可直接对齐四大片型（混剪 30–60s / 对白快剪 30–90s / 快节奏解说 1–2 分钟 / 长篇连续解说 15–40 分钟）的 `REFERENCE_NOTES.md`。

## 1. 运行边界与本地声明

- **全程 100% 本地运行**：仅使用 Python 3.10+ 标准库与 `ffmpeg` / `ffprobe`，绝不上传视频、音频或帧图。
- **事实与方法分家**：具体角色名、剧情与台词只留本地观察草稿；交付的 `REFERENCE_NOTES.md` 只沉淀可迁移的剪辑、叙事、声画与文字强调方法及实测区间。
- 只产出参考笔记，不充当生产门禁，也不把参考片的中位镜长或切点密度当作新素材的机械硬指标。

## 2. 拆片步骤

1. **运行本地测量与拼图**（路径相对于本技能目录）：

```bash
python3 scripts/analyze_reference.py <reference_video> --out-dir <out_dir> \
  [--srt <ref.srt>] [--source-duration <原片总秒数>] [--grid 4x4]
```

产出 `<out_dir>/reference_metrics.json`（含顶层 `craft_signals`、`shots`、`audio`）与 `<out_dir>/contact_sheet.jpg`。

2. **亲眼看拼图，按“内容先于刀速”顺序拆解**（务必把以下五项置于中位镜长和切点密度之前）：
   - **信息密度与原片压缩比**：每秒成片推进多少原片有效剧情（结合 `source_compression_ratio` 与事件跨度），整轮过场与铺垫是如何跳过的。
   - **前 3 秒爆点结构**：结合 `craft_signals.opening_3s`，看前 3 秒如何直接抛冲突/反差/结果（是否倒叙冷开场），有无慢热介绍腔。
   - **删废话与去气口方式**：结合 `speech_density`（`median_gap_s`、`gaps_over_1s`），拆解对话空隙、寒暄废话和台词行被裁到了多狠，跨场如何靠因果或反应镜接顺。
   - **声画配比与 BGM 节拍**：结合 `audio_rhythm`（`active_audio_share`、`energy_rise_points_s`、`lra_lu`），看原声/旁白/沉默如何分工、BGM 起段与副歌抬升是否踩在情绪或切点上。
   - **文字强调密度与版式**：从 `contact_sheet.jpg` 观察动态短标题、重点词弹出、章节卡的出现频次、字数与避人脸/避字幕位置。
   - **再看镜头统计佐证**：最后用 `shots.median_s`、`cuts_per_min`、`density_curve_10s_cpm` 解释“为何此处快切、此处留长镜”。

3. **撰写对齐四大片型的 `REFERENCE_NOTES.md`**（`<out_dir>/REFERENCE_NOTES.md`）：
   - **适配片型定位**：明确最接近哪类片型（`montage-short` / `dialogue-fastcut` / `commentary-short` / `long-form-recap`，可参考 `format_alignment_hints`）及可复用边界。
   - **信息密度、前 3 秒爆点与结尾收束**：压缩尺度、钩子结构、删废话策略与停在兑现的收尾方式。
   - **声画配比、BGM 节拍与文字强调**：原声/旁白交替节奏、配乐起段与重拍位置、动态文字强调密度与避让位。
   - **成片实测画像**：画幅、时长、压缩比、语速/句间空隙、中位镜长、每分钟切点数与响度区间（仅作参照）。
   - **迁移避坑清单**：换素材时哪些做法可照搬，哪些切点/镜长数据绝不能机械套用。

写完自查 `REFERENCE_NOTES.md`：不含原片角色名、具体台词摘抄或绝对时间码剧透。
