---
name: video-reference
user-invocable: true
description: Analyze a finished reference video locally to extract shot rhythm, loudness/audio density, and contact sheets, then distill reusable editing and storytelling patterns into plain Markdown REFERENCE_NOTES.md without leaking source plot details. 按需拆解优秀成片：本地实测镜头节奏、响度密度并抽帧拼图，提炼脱敏的可迁移剪辑参考笔记 REFERENCE_NOTES.md。
---

# Video Reference — 成片节奏与手法拆解

本技能按需拆解一部**已完成的优秀成片**，先用本地工具拿到客观节奏与响度指标、再由你亲眼查看拼图，提炼一份脱敏、可复用的 Markdown 参考笔记 `REFERENCE_NOTES.md`。

## 1. 运行边界与本地声明

- **全程 100% 本地运行**：仅使用 Python 3.10+ 标准库与 `ffmpeg` / `ffprobe`，绝不上传视频、音频或帧图到任何远程服务。
- **事实与方法分家**：原片的人名、具体剧情与台词只留在本地观察笔记里；最终交付的 `REFERENCE_NOTES.md` 只保留通用剪辑、叙事、声音与版式方法，以及可核查的实测区间。
- 本技能只产出参考笔记，不充当生产门禁，也不把参考片的切点密度或响度当作新素材的硬指标。

## 2. 拆片步骤

1. **运行本地测量与拼图**（路径相对于本技能目录）：

```bash
python3 scripts/analyze_reference.py <reference_video> --out-dir <out_dir> [--grid 4x4]
```

该命令生成：
- `<out_dir>/reference_metrics.json`：画幅、总时长、镜头切点（`shots.cuts`）、中位/P10/P90 镜头时长、每分钟切点数、每 10 秒切点密度曲线、待复核切点窗口（`shots.review_windows`），以及整体响度（LUFS / LRA / True Peak）与有效声音占比（`audio.active_audio_share`）。
- `<out_dir>/contact_sheet.jpg`：全片均匀抽帧拼图，供你直接观察构图、景别切换、字幕位置与包装版式。

2. **亲眼看图并把「信息密度与起止收束」放在切点指标之前**：打开 `contact_sheet.jpg` 对照 `reference_metrics.json`，**先判内容节奏，再看镜头数据**：
   - **剧情推进跨度 / 事件密度**：平均每几秒推进一轮有效事件或台词交锋、按字幕行删到了多狠的程度、整轮过场和重复铺垫是怎么被跳过/压缩的（**节奏 = 每秒成片推进多少剧情，不是机械刀速**）。
   - **前 3 秒钩子**：前 3 秒是否直接丢出最狠冲突或反差看点，有无慢热铺垫或介绍腔。
   - **结尾收束**：是否停在结果/反转/兑现本身，有无画蛇添足的总结或套话。
   - **再结合 `shots` 与 `audio` 指标**：用 `median_s`、`cuts_per_min`、`density_curve_10s_cpm` 和 `review_windows` 解释「为什么此处快切、此处留长镜头」。
3. **撰写脱敏参考笔记（`<out_dir>/REFERENCE_NOTES.md`）**：用平实中文或用户指定语言整理五节：
   - **剧情密度与起止结构**（优先写清）：前 3 秒最狠钩子、单位时间剧情推进跨度与删戏尺度、中段转折推进、以及结尾如何停在兑现本身。
   - **成片画像与实测区间**：画幅、时长、中位镜长、每分钟切点数、响度与有效声占比（直接引用 `reference_metrics.json` 实测值，仅作参照）。
   - **镜头与节奏手法**：何时用快切压缩前情、何时放慢留完整原声、景别与人物反应如何衔接。
   - **声音与字幕版式**：人声/原声/配乐如何错峰让位（配乐选段起伏而非空档拉音量）、字幕位置字号与重点词强调方式。
   - **适用与避坑边界**：这套打法适合什么题材；换素材时绝不能把切点密度或中位镜长当成机械硬指标生搬硬套。

写完后自查 `REFERENCE_NOTES.md`：确保不含原片角色名、具体台词摘抄或绝对时间码剧透，换一部新素材也能直接照用。
