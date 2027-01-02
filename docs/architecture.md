# 仓库架构说明

本仓库采用 `1 + 1` 自包含技能结构：单一总编排主技能 `skills/video-recap/`（按「极简拉片摸底 → 四大片型 Playbook 与公共心法 → 视听原子 CLI 与本地小模型 → 全维度双层质检」四层解耦，围绕同一份 `timeline.json` v3 协作），加上按需参考拆片技能 `skills/video-reference/`（1 支本地测量与抽帧 CLI，产出对齐四大片型的脱敏 `REFERENCE_NOTES.md`）。架构决策记录见 `.agents/notes/implemented/architecture/2026-12-19-v1-four-layer-architecture.md`。

## 技能拓扑与统一时间线

```text
源视频 ─▶ probe.py / transcribe.py (停顿分块 + 无声视觉活跃段) ─▶ 联网查脉络(可选) + frames.py 定向抽图 ─▶ MEDIA_NOTES.md
                                                                                                         │
                                                                                                         ▼
                                  4 套 Playbook + 公共心法 ─▶ EDIT_PLAN.md ─▶ timeline.json (v3 统一契约)
                                     ▲                                           │         │         │
                                     │                                           ▼         ▼         ▼
             separate.py / beats.py / tighten.py / reframe.py / packaging.py  render.py  check.py  export_jianying.py
                                   / plan.py / tts.py
```

- **单总入口 + 四层解耦**：`skills/video-recap/SKILL.md` 只负责片型路由、风险自检、单文档约定与统一契约；具体剪辑打法按需加载 `references/playbooks/`（`montage-short`、`dialogue-fastcut`、`commentary-short`、`long-form-recap`）与 `references/craft/`。
- **开箱即用主依赖 + 本地小模型缓存**：`pyproject.toml` 正式声明主依赖（`numpy`、`scipy`、`opencv-python-headless`、`onnxruntime`、`demucs`、`Pillow`）；轻量 Apache-2.0/MIT 开源 ONNX 权重由 `_models.py` 首次按 SHA-256 自动下载到本机缓存目录（默认 `~/.cache/video-recap/models`），大文件不进 git。
- **核心与配套单向隔离**：核心模块（`_common.py`、`_audio.py`、`_subtitles.py`、`_models.py`、`_vision.py`、`_qc_probes.py` 及 6 支核心 CLI）不导入配套工具（`export_jianying.py`、`packaging.py`、`plan.py`、`separate.py`、`beats.py`、`tighten.py`、`reframe.py`）；配套工具之间互不导入，统一通过 `timeline.json` 交接。剪映导出器的私有模块 `_jy_media.py` 负责素材打包、透明度转换、调用 `render.py --audio-only` 和成片核验。
- **技能彼此自包含**：`skills/video-recap/` 与 `skills/video-reference/` 均可独立拷贝安装，互不导入或引用对方路径。

## 模块划分

| 技能 | 层次 | 脚本与文档资产 | 职责 |
|---|---|---|---|
| `video-recap` | 核心内部模块（6） | `_common.py`、`_audio.py`、`_subtitles.py`、`_models.py`、`_vision.py`、`_qc_probes.py` | 媒体封装/原子 I/O、闪避与响度拉齐、双色 SRT/ASS 字幕、SHA-256 开源模型缓存、YuNet+YOLOX-s ONNX 视觉与安全区、非阻断质检探针与单文件看片页 |
| `video-recap` | 核心本地 CLI（6） | `probe.py`、`frames.py`、`transcribe.py`、`tts.py`、`render.py`、`check.py` | 探测与分片型自检、定向抽帧与重取景预览、停顿分块与视觉活跃段、配音测时、渲染（含 J/L-Cut 与自动响度）、双层质检与 `report.html` A/B 对比 |
| `video-recap` | 按需配套工具（7 + 1 私有） | `plan.py`、`separate.py`、`beats.py`、`tighten.py`、`reframe.py`、`packaging.py`、`export_jianying.py`（及私有 `_jy_media.py`） | 长篇逐句配镜、原乐分离与能量守卫、BGM 起段与重拍吸附、去空隙与反应插入镜、VLM+小模型横转竖、动态花字与防撞音效、剪映导出 |
| `video-recap` | 片型与心法文档 | `references/playbooks/*.md`、`references/craft/*.md` | 四大片型独立工作流与验收尺子、跨片型公共剪辑心法 |
| `video-reference` | 独立拆片技能（1 + 1 私有） | `analyze_reference.py`（及私有 `_baseline.py`） | 本地实测单片或多片基线：前 3 秒钩子细抽帧、画幅版式、压缩密度、删废话空隙、音频起伏、镜长切点与拼图 |

## 自动化架构约束与预算检查

运行 `python3 scripts/test.py orchestrator` 自动核验以下约束：

- **技能文档预算**：单份 `SKILL.md <= 4,300` 字符、单份参考 `<= 2,500` 字符、全仓 `skills/**/*.md <= 26,000` 字符。
- **运行时 Python 预算**：单文件 `<= 550` 行、全仓 `skills/*/scripts/**/*.py <= 9,900` 行、单技能 `<= 20` 个 `.py` 文件、环境变量总数 `<= 25` 个。
- **隔离与代码规范**：禁止跨技能导入或路径引用、技能内 import 图无环、核心模块不导入配套工具、所有脚本可在 `python -I` 隔离拷贝下独立导入、所有文本 I/O 显式指定 `encoding="utf-8"`。
