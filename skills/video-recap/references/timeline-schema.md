# `timeline.json` v3 与 `check.json` v1 契约

全链路唯一契约；除 `schema_version`/`canvas`/`sources`/`video` 外可选。

```json
{
  "schema_version": 3, "end_fade_s": 0.6,
  "meta": {"title": "Demo", "language": "zh", "voice": {"engine": "local", "voice_id": "default", "consent": "synthetic"}},
  "canvas": {"width": 1080, "height": 1920, "fps": "30000/1001", "backdrop": {"kind": "blur", "blur_sigma": 20}, "viewport": {"x": 0, "y": 0.18, "w": 1, "h": 0.56, "fit": "cover"}},
  "sources": {"s1": "ep1.mp4", "bgm1": "bgm.mp3", "sfx1": "hit.wav", "k1": "k1.png"},
  "video": [{"id": "v1", "source": "s1", "in": 12.4, "out": 18.2, "crop": {"x": 420, "y": 0, "w": 608, "h": 1080}, "focus": [0.5, 0.35], "pan": {"from": [0.35, 0.35], "to": [0.65, 0.35], "start_s": 0.4, "end_s": 2.4}, "reframe_hint": {"keep": "auto", "crop_bottom": 0.11}, "same_camera_join": false, "speaker": "A", "role": "main", "locked": false, "color": {"dehaze_luma": 0.08}, "audio": "keep", "keep_windows": [[13.1, 15.0]]}],
  "audio": {
    "narration": [{"id": "n1", "at": 0.3, "file": "n1.wav", "text": "开场亮牌", "spoken_text": "开场亮底牌", "gain": 1.0, "duration": 2.75}],
    "bgm": [{"id": "b1", "source": "bgm1", "in": 0, "at": 0, "out": 42, "loop": true, "gain": 0.25, "fade_in": 0.3, "fade_out": 1.5}],
    "sfx": [{"id": "x1", "source": "sfx1", "at": 5.8, "gain": 0.7}]
  },
  "overlays": [{"id": "k1", "source": "k1", "start": 0.4, "end": 2.2, "rect": {"x": 0.06, "y": 0.08, "w": 0.48, "h": 0.13}, "motion": "slide_up", "kinetic": {"kind": "keyword_pop", "text": "当场掀桌", "color": "#FFD56BFF", "slot": "top_left"}}],
  "subtitles": [{"start": 0.3, "end": 3.05, "text": "开场亮牌", "style": "narration"}],
  "subtitle_style": {"font_name": "PingFang SC", "font_size": 46, "primary_color": "#FFFFFF", "narration_color": "#FFE600", "dialogue_color": "#FFFFFF", "outline": 2.5, "max_chars": 16, "safe_y": [0.74, 0.88], "strip_trailing_punct": true},
  "mix": {"target_lufs": -14.0, "true_peak_dbtp": -1.5, "auto_balance_voices": true, "duck": {"under_narration": 0.18}}
}
```

## 约定与 `check.json`

- `in/out`/`keep_windows`/`audio_in` 为源秒，余为成片秒；`audio_source`/`audio_in` 支持分离人声与 J/L-Cut（`role: "reaction_insert"`）；`locked` 防覆盖；`dehaze_luma`（0–0.35）仅校亮度。
- `focus` 居中；`pan`（`end_s-start_s>=0.35s`）做 smoothstep 缓移；`under_narration` 压原声（BGM 仅设 `bgm_under_narration` 才压）；`kinetic` 跨 PNG/剪映/Remotion；ASS 支持双色与 RTL。
- `check.json` 含 `ok`/`checks`/`review_hints`/`limitations`；`--inspect-dir` 出 `report.html`、`transitions_preview.jpg` 与 `audio_qa_16k.wav`。
