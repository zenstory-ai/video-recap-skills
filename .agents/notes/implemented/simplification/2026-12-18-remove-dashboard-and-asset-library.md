# Agent Note: Remove review dashboard and cross-project asset library

Status: implemented

## Problem

`video-recap` 此前包含两支偏周边运维/展示向的配套工具：`dashboard.py`（静态 `review.html` 与 `127.0.0.1` 只读审片服务，配套 `assets/dashboard.html` 与两张截图）和 `library.py`（跨项目素材目录 `catalog.json`、频道预设、分析缓存与版权审计，配套 `references/material-library.md` 与 `examples/resource-library/`）。两者既不在核心视频解说生产链路上，也持续增加维护面、前端安全边界与代码预算（合计 839 行 Python + 407 行 HTML + 演示素材目录 + 两组单测），与本仓库聚焦核心视频解说 Agent Skills 的定位偏离。本决定取代早期 `.agents/notes/implemented/architecture/2026-09-27-resource-template-library-and-dashboard.md` 中在技能包内维护审片台与素材库的方案。

## Decision

彻底移除可视化审片看板与跨项目素材库：

- 删除 `skills/video-recap/scripts/dashboard.py`、`skills/video-recap/assets/dashboard.html`、`skills/video-recap/scripts/library.py`、`skills/video-recap/references/material-library.md`。
- 删除演示素材库 `examples/resource-library/`、截图 `docs/dashboard-film.png` / `docs/dashboard-templates.png`、仅服务于 `dashboard.html` 的 `.gitattributes`，以及 `tests/companions/test_dashboard.py` / `tests/companions/test_library.py`。
- 保留全部核心视频解说流水线：6 支核心原子 CLI（`probe.py`、`frames.py`、`transcribe.py`、`tts.py`、`render.py`、`check.py`）+ 3 个内部模块（`_common.py`、`_audio.py`、`_subtitles.py`）+ 3 支核心制作配套工具（`packaging.py` 及其 `assets/themes/*.json` / `assets/remotion/*`、`export_jianying.py` 及其 `references/jianying/*`、`plan.py`）+ `skills/video-reference/`。
- 同步清理 `SKILL.md`、参考文档、双语 `README`、`AGENTS.md`、`docs/`、`tests/README.md` 与 `tests/orchestrator/test_test_suite_architecture.py` 中的废弃入口与例外条款，并将 `SKILL_TOTAL_PY_LOC_BUDGET` 从 `6200` 收紧回 `5600`（实测 5,284 行）。
- 同步升级 `.clawhub/publish.json` 中 `video-recap` 的 semver（`2.4.0 → 3.0.0`）并重新锁定 `packageDigest`。

## Alternatives considered

- **保留静态 `review.html` 生成，只删 HTTP server 和 `library.py`**：优点是仍能产出单文件浏览器审片页；但 `assets/dashboard.html` 与 `dashboard.py` 仍是独立 UI 维护面，与 `check.py --inspect-dir` / `plan.py qa` 的多模态抽帧审片及 `export_jianying.py` 的专业时间轴查看职责重叠，故连同静态页一并移除。
- **保留 `library.py` 中的素材缓存或授权审计，只删 `catalog.json`**：优点是跨项目复用转写与审计命令仍在；但缓存/素材库管理属于用户工作区或宿主环境事务，并非解说 Skill 核心契约，移除后工具面更纯粹。

## Consequences

- 收益：运行时 Python 代码减少 839 行（6,123 → 5,284 行），删除前端静态页、HTTP 服务安全面与演示音频图片资产，Skill 说明与文档完全聚焦视频解说核心能力。
- 代价：依赖 `dashboard.py` 生成 `review.html` 或依赖 `library.py` 管理跨项目素材目录/频道预设/版权审计的工作流不再可用，需改用 `check.py --inspect-dir`、`plan.py qa`、`frames.py`、剪映导出或外部资产管理工具。
