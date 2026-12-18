# 长篇连续解说（多集、几十分钟）

把多集剧情剪成 20–60 分钟「一口气看完」：按原片时间顺序讲完整条故事线，旁白段与完整原声对手戏交替。30–240 秒短片的切换次数、人名上限不适用；`recap` 段与 `plan.py` 短片也能用。

## 1. 素材笔记

- **开工前先告风险**：跑 `probe.py` 看 `preflight.risks`，把缺字幕/ASR、缺 Fish Audio（机械音）、缺 Remotion 或 BGM 风险先向用户确认再动工。
- 有外部逐场描述（分镜/剧本稿：场次、画面动作、说话人）先读它作 `MEDIA_NOTES.md` 底稿，再抽拼图核对；没有就按集逐场写：时间段、地点、人物、画面事实（`frames.py --shots` 拼图看完再写）、关键台词（标说话人）。
- 只记看到听到的；推断单独标出，写稿时不当事实用。

## 2. 大纲与写稿

- 大纲、名场面清单、写稿和通读改稿见 `long-form-script.md`。改完的稿可用 `plan.py script timeline.json` 打出旁白连原声台词的全文来读。

## 3. `recap` 段与 `plan.py`

在 `timeline.json` 写 `recap`（`plan.py build` 展开 `video`、`subtitles` 与旁白 `at`；支持 `crop` 与 `focus` 按整段/单条/逐句 `{"in": a, "out": b, "focus": [cx, cy]}` 独立透传，竖屏 `cover` 不再只能全居中）：

```json
{"transcripts": {"s1": "media/ep1.transcript.json"}, "focus": [0.5, 0.35],
 "items": [{"type": "narr", "id": "n1", "seg": "hook", "source": "s1", "text": "他刚丢了工作，回老家却撞见当年的对头", "window": [10.0, 36.0], "shots": [[12.0, 14.6], {"in": 30.2, "out": 33.0, "focus": [0.35, 0.3]}]},
           {"type": "orig", "id": "o1", "source": "s1", "in": 40.1, "out": 52.6}]}
```

- `window` 框住这句讲的事在原片里的时段，旁白按逗号切小句对应 `shots`。用 `frames.py --shots --window`（配 `--marks`/`--notes`/`--far`，竖屏可用 `--aspect 3:4 --focus cx,cy` 预览）选镜头，**同源删停顿跳接相邻段保持相同 `focus`/`crop` 防左右一跳**。
- **换气与减速边界**：句间默认留约 0.32s 换气，转折（`"beat": "turn"`）或跨场自动留 ~0.48s；默认仅允许 0.90x 温和补齐，**不在说话特写/眨眼近景上机械减速到 0.75x**（仅非开口空镜可用 `"slow": true` 放宽至 0.75x）。
- 流程：`plan.py voice` → `tts.py --update-timeline` → `frames.py --shots` 定 `shots`/`focus` → `plan.py build --probe media/probe.json` → `render.py` / `check.py`。
- `build` 遇到外挂/多语字幕整体偏移或切入点提前带进上一句残词时出 `HINT` 提醒对齐；`ERROR`/其余 `HINT` 逐条复核后再渲染。

## 4. 验收

- `plan.py qa timeline.json --out qa` 抽 40 个正文小句（`sample_*.jpg` + `sample.json`，按实际竖屏 `cover`+`focus` 裁切），并同步输出片头 `head_3s.jpg` 与片尾 `tail_3s.jpg`；逐条核对画面时刻、防切脸/暗脸、旁白底下避开正脸张嘴说话（对上 ≥36 个）。
- 另完整看开头 3 分钟和随机 3 段原声前后 30 秒，并核对 `PROMO.md` 与实际台词画面一致。

## 5. 配乐与响度

- 原片自带配乐会和 BGM 打架：原声段先分离对白轨混回视频作为源。
- 解说和原声对齐：各抽片段用 `ffmpeg -af ebur128` 量，差 1 dB 以上设 `recap.narration_gain`（如 `1.6` 约 +4 dB）。
- BGM 选纯音乐全片连续循环：渲染默认保持恒定垫底电平（旁白/原声下都不压低；仅显式设低于 `gain` 的 `bgm_under_narration` 才闪避），起伏靠选歌选段与副歌接段（`fade_in`/`fade_out`），不靠空档推音量；音量比人声低约 18 dB。
