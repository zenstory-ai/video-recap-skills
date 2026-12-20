---
name: video-reference
user-invocable: true
description: Analyze one or more finished reference videos locally to extract hook 3s strips, layout/aspect, craft signals, and soft recap_hints style baselines, distilling reusable REFERENCE_NOTES.md + reference_metrics.json for downstream editing and QA comparison. 按需拆解单条或多条优秀成片：实测前3秒钩子细抽帧、画幅版式、信息密度、删废话节奏与声画起伏，输出脱敏 REFERENCE_NOTES.md 与可供下游消费及对照复盘的 reference_metrics.json 基线。
---

# Video Reference — 成片节奏与风格基线拆解

本技能按需拆解**一条或多条同风格的优秀成片**，用纯本地脚本提取前 3 秒钩子细抽帧、画幅/黑边版式、内容节奏、声画信号与下游起点建议（`recap_hints`），沉淀脱敏且可直接对齐四大片型的 `REFERENCE_NOTES.md` 与 `reference_metrics.json`，供下游剪辑直接参考并在成片质检时做非阻断对照复盘。

## 1. 运行边界与本地声明

- **全程 100% 本地运行**：仅使用 Python 3.10+ 标准库与 `ffmpeg` / `ffprobe`，绝不上传视频、音频或帧图。
- **事实与方法分家**：具体角色名、剧情与台词只留本地观察草稿；交付的 `REFERENCE_NOTES.md` 只沉淀可迁移的剪辑、叙事、画幅、声画与文字强调方法及实测区间。
- **软起点而非硬门禁**：`recap_hints` 与多片基线区间只作下游开剪起点和成片对照参照，绝不充当硬性验收拦截。

## 2. 拆片步骤

1. **运行本地测量、前 3 秒细抽帧与拼图**（路径相对于本技能目录）：

```bash
# 单条参考片
python3 scripts/analyze_reference.py <ref.mp4> --out-dir <out_dir> \
  [--srt <ref.srt>] [--source-duration <原片总秒数>] [--grid 4x4]

# 多条同风格参考片（沉淀稳定中位数风格基线）
python3 scripts/analyze_reference.py <ref1.mp4> <ref2.mp4> <ref3.mp4> --out-dir <out_dir> [--srt r1.srt --srt r2.srt]

# 或直接聚合多份已有的 reference_metrics.json（纯离线）
python3 scripts/analyze_reference.py --aggregate a/reference_metrics.json b/reference_metrics.json --out-dir <out_dir>
```

产出 `<out_dir>/reference_metrics.json`（含 `layout`、`craft_signals`、`shots`、`audio`、`recap_hints`；多片模式另含 `ranges` 与 `references`）、`<out_dir>/hook_3s.jpg`（前 3 秒 6 格细抽帧）与 `<out_dir>/contact_sheet.jpg`（全片拼图）。

2. **先看 `hook_3s.jpg` 与 `contact_sheet.jpg`，按“内容先于刀速”顺序拆解**：
   - **前 3 秒爆点结构**：对照 `hook_3s.jpg` 与 `craft_signals.opening_3s`，看前 3 秒切了几刀、首镜景别、是否倒叙冷开场、花字何时弹出。
   - **画幅与版式布局**：结合 `layout`（`aspect`、`framing_style`、`letterbox_bars`）与拼图，看参考片是满画幅还是带黑边/模糊背景，以及字幕与花字的屏幕纵坐标区。
   - **信息密度与删废话方式**：结合 `source_compression_ratio` 与 `speech_density`（`chars_per_sec`、`median_gap_s`、`gaps_over_1s`），拆解对话空隙与过场被裁到多狠。
   - **声画配比与配乐起伏**：结合 `audio_rhythm`（`active_audio_share`、`energy_rise_points_s`、`lra_lu`），看原声/旁白/沉默分工与副歌抬升时机。
   - **最后看镜长统计佐证**：用 `shots.median_s`、`cuts_per_min`（多片时看 `ranges` 稳定区间）解释节奏起伏，不机械套用单值。

3. **撰写对齐下游契约的 `REFERENCE_NOTES.md`**（`<out_dir>/REFERENCE_NOTES.md`）：
   - **适配片型与画幅版式**：明确最贴近哪类片型（`montage-short` / `dialogue-fastcut` / `commentary-short` / `long-form-recap`）、目标画幅与字幕/花字安全区。
   - **前 3 秒爆点、信息密度与结尾收束**：钩子结构、删废话策略与停在兑现的收尾方式。
   - **声画配比、配乐节拍与文字强调**：原声/旁白交替节奏、配乐起段与重拍位置、动态文字强调频次与避让位。
   - **下游剪辑起点建议（对照 `recap_hints`）**：汇总推荐片型、画幅、目标时长区间、`max_gap` / 语速 / 片尾淡出起点及可交付复盘的 `reference_metrics.json` 路径。
   - **迁移避坑清单**：换素材时哪些做法可照搬，哪些数据绝不能机械套用。

写完自查 `REFERENCE_NOTES.md`：不含原片角色名、具体台词摘抄或绝对时间码剧透。
