---
name: video-recap
user-invocable: true
description: General-purpose AI video editing and narration recap skill for 30–240s shorts and multi-episode long-form recaps, powered by minimal atomic CLIs (Python stdlib + ffmpeg/ffprobe) and a single canonical timeline.json. Supports multi-source cutting, multimodal frame inspection, local-first ASR/TTS (with optional remote HTTP ASR/TTS), multi-track ducking & loudness, subtitles, vertical packaging & SFX, JianYing draft export, review dashboard, and asset library. 通用视频剪辑与解说制作技能：用极简原子 CLI 与单一 timeline.json 完成多源剪辑、看图选镜、配音混音、字幕包装、物理质检及剪映导出。
---

# Video Recap — 通用视频剪辑与解说

你是视频编导与剪辑师。所有创作判断（立意、选镜、节拍、原声留白、旁白文案、画面构图）由你直接看画面与听写稿决定；机械执行与物理验收交给 `scripts/` 下无状态的原子 CLI，唯一机器交接文件是 `timeline.json`。

## 1. 工作区约定

在项目工作目录 `<work_dir>/` 中保持“单文档单归属”，不做重复 JSON 镜像，不设文件指纹锁：

- `BRIEF.md`：需求、画幅、时长、语言、音频模式与联网授权。
- `MEDIA_NOTES.md`：看完拼图与转写后的素材笔记（可用片段、关键原声与画面事实）。
- `EDIT_PLAN.md`：故事主线、开场钩子、选镜、旁白与声画让位（宣发文案写进 `PROMO.md`）。
- `timeline.json`：唯一机器事实源（片段、配音、BGM、SFX、图层、字幕与混音），见 `references/timeline-schema.md`。
- `check.json`：由 `check.py` 覆写的物理体检与 `review_hints`，不做审美打分。
- `media/` 与 `out/`：原子工具输出缓存（探测、转写、拼图、WAV、`preview.mp4`、`final.mp4`）。

## 2. 原子 CLI 工具箱

以下脚本均位于本技能 `scripts/` 目录（仅依赖 Python 3.10+ 标准库与 `ffmpeg` / `ffprobe`）：

| 工具 | 职责与典型用法 |
|---|---|
| `probe.py` | 探测分辨率、旋转、CFR 帧率、色域、音轨、切点与静音：`probe.py <media>... [--scenes] [--silence] --out media/probe.json` |
| `frames.py` | 拼图、局部裁切与竖屏 `cover` 预览：`frames.py <video> (--grid 4x4 \| --at t1,t2 \| --interval 5 \| --shots probe.json --window a:b) [--crop x,y,w,h] [--aspect 3:4 --focus cx,cy] --out media/frames/` |
| `transcribe.py` | 本地优先提取字幕/语音时间戳（外挂/内封字幕 → 本机 Whisper → 可选远程 ASR）：`transcribe.py <media> --provider auto --out media/transcript.json` |
| `tts.py` | 合成旁白并实测时长（绝不变速；Fish 默认 `s2.1-pro-free`，支持 `--whole-article`、内联标签与 `spoken_text`）：`tts.py --timeline timeline.json --out-dir media/vo [--engine fish --whole-article] --update-timeline --sync-subtitles --out media/measure.json` |
| `render.py` | 编译成片（CFR、`viewport.fit`、`overlays[]`、闪避、`-14 LUFS`/`-1.5 dBTP`、字幕、可选 `--end-fade`）：`render.py timeline.json --out out/final.mp4 [--preview] [--end-fade 0.6]` |
| `check.py` | 7 项体检与抽检（仅损坏判 `fail`；黑/暗边缘、跳窗、`PROMO.md` 偏移记 `review_hints`；`--inspect-dir` 出头尾 3 秒与旁白帧）：`check.py out/final.mp4 --timeline timeline.json [--inspect-dir out/qa] --out check.json` |

按需配套工具（单向读取 `timeline.json`，不影响核心渲染）：

- `packaging.py`：支持 Remotion 透明动效包装（`remotion-init` / `remotion-render`）与离线 PNG 主题图层（`apply`）及防撞原声音效（`place-sfx`，详见 `references/packaging-and-sfx.md`）。
- `export_jianying.py`：导出跨机可开的剪映/CapCut 多轨草稿（`references/jianying-export.md`）。
- `dashboard.py`：生成零服务端 `review.html` 或启动 `127.0.0.1` 只读审片台（`references/material-library.md`）。
- `library.py`：跨项目素材缓存、资源检索与授权/音色同意审计（`references/material-library.md`）。
- `plan.py`：旁白逐句配镜与 `qa` 抽检，展开 `recap` 段成镜头（含逐镜 `focus`）、旁白与字幕（`voice` / `build` / `qa` / `script`，见 `references/long-form.md`）。

## 3. 制作流程与迭代

1. **需求与画幅确认（开工前必问）**：先用 `probe.py` 看源片朝向；若未明确，**动工前先确认目标画幅与构图**（`3:4`/`9:16`/`16:9` 及 `cover`/`contain`），连同语言、旁白/原声模式与联网授权写入 `BRIEF.md`。
2. **探测与看图拉片**：运行 `transcribe.py` 与 `frames.py` 生成拼图；对照画面与转写写出 `MEDIA_NOTES.md`。
3. **写剪辑与声画方案**：30–240 秒短片按 `references/editorial-craft.md`、多集长篇按 `references/long-form.md` 写出 `EDIT_PLAN.md`（需拍板时在此停靠）。
4. **粗剪与配音测时**：写初版 `timeline.json`。有旁白先跑 `tts.py` 拿 `actual_s` 与 `overflow_s`，超时改词或延展画面，不做音频加速；用 `render.py --preview` 快速验节奏。
5. **渲染、抽帧自检与宣发核对**：跑 `render.py` 出 `out/final.mp4`、`check.py --timeline timeline.json --inspect-dir out/qa --out check.json`（确认无 `fail` 并核对 `review_hints`）；**必看片头 3 秒钩子帧、片尾 3 秒收束帧、竖屏 `cover` 裁切及旁白时段抽帧**（长篇兼跑 `plan.py qa`），确认**无切脸/暗脸、旁白底下避开正脸张嘴说话、片尾收束自然**；核对 `PROMO.md` 台词、人设与时间码与 `timeline.json` 一致，防货不对板。返修只改源文档或 `timeline.json` 并重跑单工具。

## 4. 远程调用披露与本地模式

核心链路默认**纯本地运行**（`probe.py`、`frames.py`、`render.py`、`check.py`、`plan.py`、`export_jianying.py`、`dashboard.py`、`library.py` 绝不联网），仅显式启用云端引擎时联网（见 `references/remote-services.md`）：

- `transcribe.py`：无本地字幕/Whisper 且配置 `ASR_API_URL` + `ASR_API_KEY`（或 `--provider api`）时上传音频；传 `--provider srt`/`embedded`/`whisper` 可彻底禁网。
- `tts.py`：仅选用云端引擎（`fish`/`openai`/自托管 `indextts`）时发送文本与音色 ID；传 `--engine local` 或省略密钥即纯本地合成。
- `packaging.py`（仅 `remotion-render`）：本地无头执行不传素材，仅首次缺 `node_modules` 时 `npm install` 访 npm；改用 `packaging.py apply` 可全程离线。
