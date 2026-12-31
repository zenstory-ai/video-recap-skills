# Agent Note: 1.2.0 发版前修正缓移、字幕对齐与切点预览

Status: implemented

## Problem

1.2.0 的新功能各自可用，接到一起会出错：最后一个片段的缓移走到片尾时，`check.py --inspect-dir` 越过流末尾取帧而崩溃；接缝四连帧常取到切点另一侧的画面；`tighten.py`、`reframe.py`、`beats.py` 剪短片段后留下越界的 `pan`，`render.py` 拒绝渲染；剪映草稿忽略 `pan` 且不提示。`transcribe.py --align` 遇到 Whisper 超时会丢掉整份字幕，密集配音没有停顿可依，原本准确的时间反而被改偏。

## Decision

- `_common.slice_pan` 按同一条 smoothstep 曲线把 `pan` 换算到剪短后的窗口，不足 0.35 秒时改为定镜 `focus`，所有剪短片段的配套工具共用。
- 取帧时间比目标帧提前四分之一帧，片尾上限取时间线与成片时长的较小值。
- 剪映草稿按 `pan` 起止中点定镜，在导出提示里点名片段。
- `--align` 只采信完整落在窗口内、长度接近字幕的语句，匹配不到就只跟随整体偏移。重叠或双语字幕互不夹断。识别失败时保留原字幕并提示。
- 混音渲染失败时给出 `render.py` 的原因和 `--audio-mode editable`。

## Alternatives considered

- 剪映用位置关键帧还原缓移最贴近成片，但没有在剪映里核对过坐标与缓动，先不写入草稿。
- 混音失败时自动改用分轨可以少一步操作，但片段音轨已按混音模式拆出且不带变速，直接回退会音画错位。

## Consequences

- 缓移在剪映里要手动补。密集且整体偏移的外语配音会保持原样，不再尝试修正。
- 运行时 Python 正好用满 9,900 行预算，下一次加功能要先删代码。

## Verification

`tests/core` 与 `tests/companions` 为每项修正各加回归测试。
