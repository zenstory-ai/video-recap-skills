# 远程调用披露与数据隐私说明

本技能默认本地优先；所有可能产生网络请求的路径均列于下表，未显式配置或未获 `BRIEF.md` 授权时绝不发起外发请求。

## 数据外发与联网清单

| 来源 / 脚本 | 触发条件 | 发出数据 / 行为 | 接收方 | 如何关闭 |
|---|---|---|---|---|
| 宿主联网搜索 | 仅 `BRIEF.md` 明确授权联网摸底时 | 剧名/角色/分集脉络检索词（不上传视频） | 宿主搜索引擎 | 在 `BRIEF.md` 设为离线，仅读本地字幕与抽帧 |
| `_models.py` | `probe.py --faces`/`reframe.py`/`packaging.py`/`check.py` 首次调用视觉模型且缓存缺失 | 下载开源 ONNX 权重（`yunet`/`yolox_s`）并按 SHA-256 校验落 `~/.cache/video-recap/models`（不上传素材） | OpenCV Zoo（GitHub / HF） | 预置缓存、设 `VIDEO_RECAP_MODEL_CACHE_DIR` 或传 `--no-download` |
| `separate.py` | 首次调用 `demucs` 且本机无模型缓存 | 下载开源 `htdemucs` 权重至本机缓存（不上传素材） | PyTorch / Demucs 源 | 预缓存模型或不做原乐分离 |
| `transcribe.py` | `--provider api`，或 `auto` 无本地字幕/Whisper 且配 `ASR_API_URL`+`ASR_API_KEY` | 源视频音频流与语种 | `ASR_API_URL` 端点 | 不设环境变量，或传 `srt`/`embedded`/`whisper` |
| `tts.py` | `--engine` 为 `fish`（默认 `s2.1-pro-free`）、`openai` 或 `indextts` | 旁白文本、语速/采样参数与音色 ID（不传参考音频） | 对应 TTS 端点 | 传 `--engine local`（`say`/`espeak`）或无旁白片型 |
| `packaging.py`（`remotion-render`） | 显式跑 Remotion 且缺 `node_modules` | 仅首次 `npm install` 拉依赖；渲染本地无头完成，**不传素材或文稿** | npm（仅首次） | `--node-modules` 复用缓存，或改 `apply` 纯离线 |

## 严格离线脚本

`probe.py`（非 `--faces`）、`frames.py`、`beats.py`、`tighten.py`、`render.py`、`plan.py` 与 `export_jianying.py` 全程离线；`check.py --no-download` 同样全程离线，均不上传素材或文稿。

## 密钥、环境变量与开工自检

- 密钥（`ASR_API_KEY`、`OPENAI_API_KEY`、`FISH_API_KEY`/`FISH_AUDIO_API_KEY`）仅读环境变量，严禁写入工作区文件；日志自动脱敏 base64 与 `sk-`/`tp-` 密钥；真人克隆音色须获授权并如实登记 `meta.voice.consent`。
- 模型缓存：`VIDEO_RECAP_MODEL_CACHE_DIR`（默认 `~/.cache/video-recap/models`）；ASR/TTS 变量：`ASR_API_URL`、`ASR_API_KEY`、`ASR_MODEL`、`WHISPER_MODEL_PATH`、`FISH_API_KEY`/`FISH_AUDIO_API_KEY`、`FISH_VOICE_ID`、`FISH_MODEL`/`FISH_TTS_MODEL`、`FISH_TTS_URL`、`OPENAI_API_KEY`、`TTS_API_URL`、`TTS_MODEL`、`INDEX_TTS_ENDPOINT`、`INDEX_TTS_VOICE`。
- 开工前跑 `probe.py <media>... --preflight --format <片型>`，先把 `preflight.risks` 告知用户确认再动工。
