# 远程调用披露与数据隐私说明

本技能默认本地优先；所有可能产生网络请求的路径均列于下表，未显式配置或指定云端引擎时绝不发起外发请求。

## 数据外发与联网清单

| 脚本 | 触发条件 | 发出数据 / 行为 | 接收方 | 如何关闭 |
|---|---|---|---|---|
| `transcribe.py` | `--provider api`，或 `auto` 无本地字幕/Whisper 且配 `ASR_API_URL`+`ASR_API_KEY` | 源视频音频流与语种 | `ASR_API_URL` 端点 | 不设环境变量，或传 `srt`/`embedded`/`whisper` |
| `tts.py` | `--engine` 为 `fish`（默认 `s2.1-pro-free`，支持 `--whole-article`/标签/`spoken_text`）、`openai` 或 `indextts`；`auto` 依次看 Fish、`INDEX_TTS_ENDPOINT`、`OPENAI_API_KEY`+`TTS_API_URL` | 旁白文本、语速/采样参数与音色 ID（不传参考音频） | 对应 TTS 端点 | 传 `--engine local`（`say`/`espeak`）或无旁白剪辑 |
| `packaging.py`（`remotion-render`） | 显式跑 Remotion 且缺 `node_modules` | 仅 `npm install` 拉依赖；渲染本地无头完成，**不传素材或文稿** | npm（仅首次） | `--node-modules` 复用缓存，或改 `apply` 纯离线 |

## 严格离线脚本

`probe.py`、`frames.py`、`render.py`、`check.py`、`plan.py`、`export_jianying.py`、`dashboard.py`（仅 `127.0.0.1` 只读回环）与 `library.py` 全程离线，不上传素材或文稿。

## 密钥与授权约定

- 密钥（`ASR_API_KEY`、`OPENAI_API_KEY`、`FISH_API_KEY`/`FISH_AUDIO_API_KEY`）仅读环境变量，严禁写入工作区文件；日志自动脱敏 base64 与 `sk-`/`tp-` 密钥。
- 真人克隆音色须获授权并在 `timeline.json` 的 `meta.voice.consent` 如实登记。

## 环境变量

- ASR：`ASR_API_URL`、`ASR_API_KEY`、`ASR_MODEL`（默认 `whisper-1`）；本机 `whisper-cli` 模型路径 `WHISPER_MODEL_PATH`。
- Fish：`FISH_API_KEY` / `FISH_AUDIO_API_KEY`、`FISH_VOICE_ID`、`FISH_MODEL`（旧名 `FISH_TTS_MODEL` 仍认）、`FISH_TTS_URL`。
- OpenAI 兼容：`OPENAI_API_KEY`、`TTS_API_URL`（默认 OpenAI 官方端点）、`TTS_MODEL`（默认 `tts-1`）。
- IndexTTS：`INDEX_TTS_ENDPOINT`、`INDEX_TTS_VOICE`。

## 开工前自检（`probe.py --preflight`）

开剪前跑 `probe.py <media>... [--srt S] [--bgm B]`（无素材可单跑 `--preflight`），先将 `preflight.risks` 告知用户：缺字幕/ASR 难精准卡对白（建议给 `.srt`、装 Whisper 或配 `ASR_API_URL`+`ASR_API_KEY`）；缺 Fish/云端 TTS 退回机械系统音（建议配 `FISH_API_KEY`）；缺 `node`/`npx` 无法做 Remotion 动态包装（退回静态图或纯字幕）；缺独立 BGM 易削弱节奏张力。
