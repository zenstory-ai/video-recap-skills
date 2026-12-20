# Playbook：长篇跨集连续解说（`long-form-recap`，15–40 分钟）

适用：多集电视剧、短剧或系列作品的「一口气看完」深度连续解说。**驱动轴是跨集故事弧线与人物关系线，讲究压节奏压缩前情、放慢交还名场面原声的张弛交替**。公共心法见 `../craft/pacing-and-story.md`、`../craft/framing-and-text.md`、`../craft/sound-and-music.md`。

## 1. 跨集极简拉片与主线梳理

1. 逐集跑 `probe.py --scenes --silence` + `transcribe.py --probe ... --digest ...`，在 `BRIEF.md` 允许联网时先联网摸清角色表、人物关系与高潮集数，再对照各集字幕分块写成**每集 10–20 行**的纯 Markdown `MEDIA_NOTES.md`。
2. 通读多集 `MEDIA_NOTES.md`：
   - 梳理主线与核心人物关系线，敢把注水副线整条砍掉；
   - 按集列**名场面清单**（交锋、反转、高甜、笑点、每集收尾金句，标起止时间与说话人）；
   - 仅对候选名场面和 `visual_active_gaps` 调 `frames.py` 定向抽图核实。

## 2. 分段大纲、写稿与通读改稿

- **大纲（8–12 幕）**：每幕写清起因 → 转折 → 结果与用到的名场面；开篇 20–35s 钩子走单条因果线（前 3 秒先丢最狠冲突或反差，钩子原声不与正文重复）；每 3–5 分钟设一个小高潮或悬念回收。
- **写稿规则**：旁白每句一件事（12–35 字，按停顿加逗号），自然说书口吻兼顾趣味与事实；原声对手戏放完整（删死停顿后一般 8–20s，最长约 30s），坚持**垫半句、让半句、接半句**——前句不剧透台词，后句接反应与后果不复述。
- **收尾**：讲完结局停在兑现本身；讲到中途则先收住最后一场，再用 1–3 句抛前文已埋下的具体悬念，不用“敬请期待”。
- **通读改稿（必做）**：用 `plan.py script timeline.json` 导出旁白连原声全文，从零背景观众视角排查：**删戏留下的半截（人或物件前文没交代）**、长定语拗口句、重复词与复述画面句。

## 3. `recap` 编译、断点续跑与分抽 QA

1. 在 `timeline.json` 写 `recap` 段（支持 `focus`/`crop` 按整段或逐镜透传；默认换气约 0.32s、转折/换场 `"beat": "turn"` 约 0.48s；默认减速下限 0.90x，仅非开口空镜可用 `"slow": true` 放宽至 0.75x）。
2. 按步执行支持断点续跑：`plan.py voice` → `tts.py --update-timeline` → `frames.py --shots` 定镜与 `focus` → `plan.py build --probe media/probe.json`（处理所有 `ERROR`/`HINT`）→ `render.py` / `check.py`。
3. 验收：跑 `plan.py qa timeline.json --out qa` 抽 40 个正文小句，并用 `check.py out/final.mp4 --timeline timeline.json --probe media/probe.json --transcript ep1=... --inspect-dir out/qa` 查看单文件 `report.html`、5 点封面候选与 `review_hints`（声画对上 ≥36 处，无切脸/暗脸/张嘴配旁白），另原速复看开头 3 分钟与随机 3 段原声前后 30 秒，并核对 `PROMO.md`。
