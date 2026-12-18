# Agent Note: 剪辑实战沉淀落地（BGM 恒定垫底、换气与减速边界、片尾淡出、RTL 字幕、构图 `focus`、自检与方法论升级）

Status: implemented

## Problem

近一个月短片与长篇实战暴露了六类结构性问题：

1. **短片 BGM 忽大忽小**：`mix.duck.bgm_under_narration` 默认 `0.12`（低于 `bgm.gain=0.25`），导致旁白句间每次停顿都会推高再压下；
2. **换气过紧与近景僵硬减速**：`plan.py` 默认 `_HEAD=0.1`、`_TAIL=0.15`（句间仅 0.25s），且 `_MIN_SPEED=0.75` 无差别把说话特写/眨眼近景慢放；
3. **缺少成片片尾收束淡出**：只有单镜 12ms 边淡，最后一句说完常硬断；
4. **RTL 语种字幕错位**：`write_ass` 硬编码 `Encoding=1`，阿拉伯语等 RTL 语种标点错位与括号反转；
5. **`focus` 映射误解与长篇缺逐镜透传**：`render.py` 用 `(iw-ow)*fx` 导致主偏心，`plan.py` 不透传 `focus`，`frames.py` / `plan.py qa` 无法直接预览竖屏 `cover` 裁切；
6. **交付抽检与字幕偏移盲区**：缺片头/片尾 3 秒与竖屏裁切抽检、缺外挂字幕偏移检测、缺 `PROMO.md` 核对机制；参考拆片与写稿规范偏重机械刀速而忽略单位秒剧情推进密度。

## Decision

- **`_audio.py` / `render.py`**：新增 `bgm_duck_level`，默认保持 BGM 恒定垫底电平（仅显式设置低于 `bgm.gain` 的 `bgm_under_narration` 才压低）；`render.py` 与 `plan.py` 新增可选 `end_fade_s` / `--end-fade`，仅在最后一句人声结束后起淡。
- **`_subtitles.py`**：自动检测 RTL 脚本（或按 `rtl`/`language`/`encoding` 配置）输出 `Encoding=-1` 并保持 RTL 词不断行。
- **`plan.py`**：句间留白调整为普通 ~0.32s（`_HEAD=0.14`、`_TAIL=0.18`）、转折/换场 ~0.48s（`_TURN_TAIL=0.34`）；默认 `_MIN_SPEED=0.90`（`slow=true` 才放宽至 `0.75`）；支持逐句/逐条透传 `focus` 并检查同源跳接窗口一致；增加 `detect_subtitle_offset_hints` 检测外挂字幕偏移与切入残词；`qa` 补齐 `cover`+`focus` 裁切与 `head_3s.jpg`/`tail_3s.jpg`。
- **`_common.py` / `frames.py` / `check.py`**：`cover_crop_filter` / `fit_scale_filter` 改以 `min(iw-ow, max(0, iw*fx - ow/2))` 居中主体；`frames.py` 新增 `--aspect`/`--focus`；`check.py` 新增边缘暗帧、未对焦竖屏、跳窗、`PROMO.md` 核对与 `--inspect-dir`。
- **文档与方法论**：同步更新 `SKILL.md`、`editorial-craft.md`、`long-form.md`、`long-form-script.md`、`timeline-schema.md` 与 `video-reference/SKILL.md`，确立「节奏 = 每秒成片推进多少剧情」原则与交付清单。

## Consequences

- 所有运行时脚本均保持单模块 `<= 550` 行、Markdown 均控制在既有字符预算内；总 Python LOC 因新增音频偏移检测、片尾淡出、构图透传与交付自检上调至 `6,200`（实占约 `6,108` 行）。
