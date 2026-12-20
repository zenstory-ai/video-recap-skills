# `timeline.json` v3 与 `check.json` v1 契约

`timeline.json` 为剪辑、配音、包装、体检与剪映导出的唯一契约；除 `schema_version`、`canvas`、`sources`、`video` 外均可选。

```json
{
  "schema_version": 3,
  "end_fade_s": 0.6,
  "meta": {"title": "Demo", "language": "zh", "voice": {"engine": "local", "voice_id": "default", "consent": "synthetic"}},
  "canvas": {"width": 1080, "height": 1920, "fps": "30000/1001", "backdrop": {"kind": "blur", "color": "#000000", "blur_sigma": 20}, "viewport": {"x": 0.0, "y": 0.18, "w": 1.0, "h": 0.56, "fit": "cover"}},
  "sources": {"s1": "raw/ep1.mp4", "bgm1": "assets/bgm.mp3", "sfx1": "assets/hit.wav", "p1": "work/overlay.mov"},
  "video": [{"id": "v1", "source": "s1", "in": 12.4, "out": 18.2, "crop": {"x": 420, "y": 0, "w": 608, "h": 1080}, "focus": [0.5, 0.35], "audio": "keep", "audio_gain": 1.0, "keep_windows": [[13.1, 15.0]]}],
  "audio": {
    "narration": [{"id": "n1", "at": 0.3, "file": "media/vo/n1.wav", "text": "2026年开篇", "spoken_text": "二零二六年开篇", "gain": 1.0, "duration": 2.75}],
    "bgm": [{"id": "b1", "source": "bgm1", "in": 0.0, "at": 0.0, "out": 42.0, "loop": true, "gain": 0.25, "fade_in": 0.3, "fade_out": 1.5}],
    "sfx": [{"id": "x1", "source": "sfx1", "at": 5.8, "gain": 0.7}]
  },
  "overlays": [{"id": "o1", "source": "p1", "start": 0.0, "end": 4.0, "rect": {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}, "fade_in": 0.0, "fade_out": 0.0, "motion": "none"}],
  "subtitles": [{"start": 0.3, "end": 3.05, "text": "2026年开篇", "style": "narration"}],
  "subtitle_style": {"font_name": "PingFang SC", "font_file": null, "font_size": 46, "primary_color": "#FFFFFF", "outline_color": "#000000", "outline": 2.5, "shadow": 1.0, "glow": 0.0, "max_chars": 16, "safe_y": [0.74, 0.88], "strip_trailing_punct": true},
  "mix": {"target_lufs": -14.0, "true_peak_dbtp": -1.5, "duck": {"under_narration": 0.18, "fade_s": 0.25, "bridge_s": 0.5}}
}
```

## 约定与 `check.json`

- `in/out`、`keep_windows`、`audio_in` 为源秒数，其余为成片秒数；`video[].audio_source` / `audio_in` 支持挂载分离后的人声轨或反应插入镜（J/L-Cut）；`end_fade_s` 为可选片尾淡出（仅在最后一句人声结束后起淡）；`bgm` 默认恒定垫底，`mix.auto_balance_voices`（默认 `true`）自动拉齐旁白与原声响度。
- `focus` 为主体在源（或 `crop` 后）画面的归一化坐标 `[cx, cy]`，`cover` 使其居中并贴边防黑边；`speed` 0.5–2 仅静音段可用。`subtitle_style` 自动检测 RTL 语种（如阿拉伯语）或按 `rtl`/`language`/`encoding` 输出 `Encoding=-1`。
- `check.json` v1 含 7 键（`container_valid`/`decode_integrity`/`geometry_and_cfr`/`av_sync`/`audio_health`/`visual_health`/`subtitle_and_timing`，`status`：`pass|warn|fail|skip`）与 `review_hints`（含暗头尾、竖屏缺 `focus` 跳窗、`PROMO.md` 核对）。
