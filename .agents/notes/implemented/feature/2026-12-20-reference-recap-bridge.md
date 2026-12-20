# Agent Note: 打通 video-reference 与 video-recap 的产物契约闭环

Status: implemented

## Problem

`video-reference` 虽然产出了 `reference_metrics.json` 与 `REFERENCE_NOTES.md`，但存在三处断层：一是仅输出全片 4×4 均分拼图和原始切点/响度，缺少前 3 秒钩子细抽帧、画幅黑边检测与下游起点参数建议，也不支持一次拆解多条同风格参考片沉淀稳定基线；二是 `video-recap` 全链路从未消费这两份产物；三是 `check.py` 与 `report.html` 缺少成片与参考基线的并排对照复盘。

## Decision

保持 `1 + 1` 自包含技能拓扑（两个 skill 仍互不 import 且不在文档里直呼兄弟 skill 名），通过 `REFERENCE_NOTES.md` + `reference_metrics.json`（v2）产物契约实现端到端强连接：

- `video-reference` 新增私有辅助模块 `_baseline.py`，扩展 `analyze_reference.py` 输出 `hook_3s.jpg`（前 3 秒 6 格细抽帧）、`layout`（画幅分类/黑边检测/建议画布与 `safe_y`）、`recap_hints`（推荐片型、时长、气口、语速与片尾淡出软起点），并支持多视频输入与 `--aggregate` 纯离线聚合为中位数+区间基线。
- `video-recap` 的 `SKILL.md` 与 `probe.py --reference` 消费 `REFERENCE_NOTES.md` / `reference_metrics.json` 的 `recap_hints` 预填立项起点；`check.py --reference`（或在同目录自动发现 `reference_metrics.json`）在 `check.json` 与 `out/qa/report.html` 渲染非阻断的「成片 vs 参考基线对照」表格与参考抽帧拼图。相对于 [2026-10-02-production-reference-binding.md](../architecture/2026-10-02-production-reference-binding.md) 确立的反机械绑定原则，这里进一步细化边界：所有剪辑/TTS/包装/渲染执行脚本仍严禁读取任何参考产物（且 `production_reference.json` 仍全仓禁用），仅允许立项建议脚本（`probe.py`）和只读复盘质检脚本（`check.py` / `_qc_probes.py`）以非阻断方式读取 `reference_metrics.json`。
- 实测全仓运行时 Python 行数从 9,115 行增至 ~9,446 行（单文件与单技能文件数均未超限），将 `SKILL_TOTAL_PY_LOC_BUDGET` 显式调高至 `9500`。

## Alternatives considered

把 `analyze_reference.py` 直接合并进 `video-recap` 可省去跨技能路由，但会破坏 `video-reference` 作为独立轻装拆片技能的复用形态，同时触及 `video-recap` 20 个脚本文件上限并改动 ClawHub 双包分发结构；通过产物契约衔接在不破坏隔离的前提下完整实现了「拆标杆 → 照着剪 → 对照复盘」闭环。

## Consequences

`video-reference` 与 `video-recap` 通过 `reference_metrics.json` v2 形成完整双向闭环且保持 100% 向后兼容 v1 指标文件；下游参考对照始终为非阻断信息，不引入主观硬门禁。代价是运行时总行数预算提高 300 行，以及单条参考片分析多跑一次 3 帧 `cropdetect` 与 `hook_3s.jpg` 抽帧（约 +0.5 秒）。
