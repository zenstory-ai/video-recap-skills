# `timeline.json` v3 与 `check.json` v1 契约

`timeline.json` 为全链路唯一契约；除 `schema_version`/`canvas`/`sources`/`video` 外均可选。

```json
{
  "schema_version": 3, "end_fade_s": 0.6,
  "meta": {"title": "Demo", "language": "zh", "voice": {"engine": "local", "voice_id": "default", "consent": "synthetic"}},
  "canvas": {"width": 1080, "height": 1920, "fps": "30000/1001", "backdrop": {"kind": "blur", "blur_sigma": 20}, "viewport": {"x": 0, "y": 0.18, "w": 1, "h": 0.56, "fit": "cover"}},
  "sources": {"s1": "ep1.mp4", "bgm1": "bgm.mp3", "sfx1": "hit.wav", "k1": "k1.png"},
  "video": [{"id": "v1", "source": "s1", "in": 12.4, "out": 18.2, "crop": {"x": 420, "y": 0, "w": 608, "h": 1080}, "focus": [0.5, 0.35], "reframe_hint": {"keep": "auto", "crop_bottom": 0.11, "locked": false}, "same_camera_join": false, "speaker": "A", "role": "main", "locked": false, "color": {"dehaze_luma": 0.08}, "audio": "keep", "audio_gain": 1.0, "keep_windows": [[13.1, 15.0]]}],
  "audio": {
    "narration": [{"id": "n1", "at": 0.3, "file": "n1.wav", "text": "2026开篇", "spoken_text": "二零二六开篇", "gain": 1.0, "duration": 2.75}],
    "bgm": [{"id": "b1", "source": "bgm1", "in": 0, "at": 0, "out": 42, "loop": true, "gain": 0.25, "fade_in": 0.3, "fade_out": 1.5}],
    "sfx": [{"id": "x1", "source": "sfx1", "at": 5.8, "gain": 0.7}]
  },
  "overlays": [{"id": "k1", "source": "k1", "start": 0.4, "end": 2.2, "rect": {"x": 0.06, "y": 0.08, "w": 0.48, "h": 0.13}, "motion": "slide_up", "kinetic": {"kind": "keyword_pop", "text": "当场掀桌", "color": "#FFD56BFF", "slot": "top_left"}}],
  "subtitles": [{"start": 0.3, "end": 3.05, "text": "2026开篇", "style": "narration"}],
  "subtitle_style": {"font_name": "PingFang SC", "font_size": 46, "primary_color": "#FFFFFF", "narration_color": "#FFE600", "dialogue_color": "#FFFFFF", "outline": 2.5, "max_chars": 16, "safe_y": [0.74, 0.88], "strip_trailing_punct": true},
  "mix": {"target_lufs": -14.0, "true_peak_dbtp": -1.5, "auto_balance_voices": true, "duck": {"under_narration": 0.18}}
}
```

## 约定与 `check.json`

- `in/out`/`keep_windows`/`audio_in` 为源秒数，余为成片秒数；`audio_source`/`audio_in` 支持分离人声与 J/L-Cut 反应镜（`role: "reaction_insert"`）；`locked: true` 防覆盖；`color.dehaze_luma`（0–0.35）仅校亮度不动色相。
- `focus` 为源（或 `crop` 后）归一化坐标，`cover` 居中并导出剪映 `scale`/`transform`/`crop`；`overlays[].kinetic` 供 PNG/剪映/Remotion 共用；混排旁白/原声默认暖黄/白双色，ASS 兼容 RTL 与多语断行。
- `check.json` 含 `ok`、物理体检 `checks`、`review_hints` 与 `limitations`；`--inspect-dir` 产出 `report.html`（`--compare` A/B 盲评）。
