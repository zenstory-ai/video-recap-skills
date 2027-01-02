# Multi-track timeline (`timeline.json` v3) + optional 剪映 export

`timeline.json` (`schema_version: 3`) is the single backend-neutral machine contract shared by `render.py`, `check.py`, `plan.py`, `separate.py`, `beats.py`, `tighten.py`, `reframe.py`, `packaging.py`, and the standalone 剪映 / CapCut exporter `export_jianying.py`. `ffmpeg` (via `render.py`) remains the canonical renderer; `export_jianying.py` consumes the exact same `timeline.json` to emit an editable multi-track draft. All times are in seconds and volumes are linear gains, with zero editor-specific units.

## `timeline.json` schema v3

All top-level fields except `schema_version`, `canvas`, `sources`, and `video` are optional:

```json
{
  "schema_version": 3,
  "end_fade_s": 0.6,
  "meta": {
    "title": "Demo Edit",
    "language": "zh",
    "voice": {"engine": "fish", "voice_id": "voice-id", "consent": "licensed"}
  },
  "canvas": {
    "width": 1080, "height": 1440, "fps": "25",
    "backdrop": {"kind": "none", "color": "#09090C", "blur_sigma": 20},
    "viewport": {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0, "fit": "cover"}
  },
  "sources": {
    "s1": "raw/ep01.mp4",
    "bgm1": "assets/bgm.mp3",
    "sfx1": "assets/whoosh.wav",
    "pkg": "media/plates/remotion_overlay.mov"
  },
  "video": [
    {
      "id": "v1", "source": "s1", "in": 12.4, "out": 18.2,
      "focus": [0.5, 0.35],
      "pan": {"from": [0.38, 0.35], "to": [0.62, 0.35], "start_s": 0.4, "end_s": 2.4},
      "reframe_hint": {"keep": "auto", "crop_bottom": 0.11},
      "locked": false, "color": {"dehaze_luma": 0.08},
      "audio": "keep", "audio_gain": 1.0,
      "keep_windows": [[13.1, 15.0]]
    }
  ],
  "audio": {
    "narration": [
      {"id": "n1", "at": 0.3, "file": "media/vo/n1.wav", "text": "开场先亮底牌", "spoken_text": "开场先亮底牌", "gain": 1.0, "duration": 2.75}
    ],
    "bgm": [
      {"id": "b1", "source": "bgm1", "in": 0.0, "at": 0.0, "out": 42.0, "loop": true, "gain": 0.25, "fade_in": 0.3, "fade_out": 1.5}
    ],
    "sfx": [
      {"id": "x1", "source": "sfx1", "at": 5.8, "gain": 0.7}
    ]
  },
  "overlays": [
    {
      "id": "remotion_packaging", "source": "pkg", "start": 0.0, "end": 42.0,
      "rect": {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0},
      "fade_in": 0.0, "fade_out": 0.0, "motion": "none"
    }
  ],
  "subtitles": [
    {"start": 0.3, "end": 3.05, "text": "开场先亮底牌", "style": "narration"}
  ],
  "subtitle_style": {
    "font_name": "PingFang SC", "font_file": null, "font_size": 46,
    "primary_color": "#FFFFFF", "narration_color": "#FFE600", "dialogue_color": "#FFFFFF", "outline_color": "#000000",
    "outline": 2.0, "shadow": 1.5, "glow": 1.2, "max_chars": 15,
    "safe_y": [0.72, 0.82], "strip_trailing_punct": true
  },
  "mix": {
    "target_lufs": -14.0, "true_peak_dbtp": -1.5,
    "auto_balance_voices": true,
    "duck": {"under_narration": 0.18, "fade_s": 0.25, "bridge_s": 0.5}
  }
}
```

- **`video[]`** — sequential source clips (`in` / `out` and `keep_windows` in source seconds). `video[].crop` uses source pixels; `canvas.viewport`, `overlays[].rect`, and `subtitle_style.safe_y` use normalized `[0.0, 1.0]` top-left canvas coordinates, while `video[].focus` `[cx, cy]` is the subject's normalized position inside the source (or post-`crop`) frame that `fit="cover"` centers (clamped to avoid black bars). Optional `video[].pan` (`{"from": [cx0, cy0], "to": [cx1, cy1], "start_s": ..., "end_s": ...}`, clip-relative seconds with `end_s - start_s >= 0.35s`) eases smoothly between two focus points when `fit="cover"`. `export_jianying.py` converts `video[]` static framing (`viewport.fit`, `crop`, `focus` → JianYing `clip.scale`, `clip.transform`, `material.crop`) and `overlays[].rect` into JianYing's center-origin Y-up coordinates, holds `video[].pan` clips at their start/end midpoint with an export note to add keyframes in JianYing, maps `overlays[].kinetic` to editable text tracks, and uses `safe_y` for the subtitle track's vertical position. There are no `flash_guard` or `voice_over_bgm_db` fields: `check.py` flags clips shorter than 0.10 s as `flash_sliver` and 0.10–0.24 s clips as `flash_frame_short_clip` review hints, while `plan.py` aligns original-dialogue edges to nearby source cuts so no stray frames of the neighbouring shot slip in.
- **`audio.narration[]`** — synthesized TTS clips with measured `duration` (optional synthesis-time `--speed`, never post-render speed-warping). Optional `spoken_text` feeds TTS while clean `text` feeds subtitles.
- **`audio.bgm[]` & `audio.sfx[]`** — optional looped BGM and real-audio SFX tracks. BGM keeps a constant bed `gain` by default (only ducks if `mix.duck.bgm_under_narration` is explicitly set below `gain`), while `mix.duck.under_narration` ducks retained original clip audio. `render.py` builds ffmpeg `volume=` filters with `_audio.py::ducking_filters` and `export_jianying.py` emits volume keyframes with `_audio.py::ducking_keyframes`; both derive from the same coalesced narration windows, so the curve is identical.
- **`overlays[]`** — static RGBA PNG plates (from `packaging.py apply` / `packaging.py kinetic`) or transparent animated video overlays (`.mov` ProRes 4444 / `.webm` VP9 from `packaging.py remotion-render`). Overlay `motion` is `none` or `slide_up` (in-shot camera panning lives on `video[].pan`, not `overlays[]`).
- **`subtitles[]` & `subtitle_style`** — display-ready narration and original-dialogue subtitles with semantic balanced wrapping and `strip_trailing_punct` (default `true`). `font_file` makes `render.py` pass its directory to libass as `fontsdir`; `font_name` must match that file's font family name. RTL scripts (such as Arabic) are detected automatically (or configured via `rtl`, `language`, or `encoding`) to emit ASS `Encoding=-1`. Optional top-level `end_fade_s` applies smooth outro A/V fade-out after the final spoken line without dimming or ducking speech.

## Standalone 剪映 / JianYing export (`export_jianying.py`)

```bash
python3 skills/video-recap/scripts/export_jianying.py timeline.json --out-dir out/jianying_draft
# Prefer filesystem clones on macOS or external paths elsewhere
python3 skills/video-recap/scripts/export_jianying.py timeline.json --out-dir out/jianying_draft --no-bundle-media
```

`export_jianying.py` maps `timeline.json` into a folder with `draft_content.json`, `draft_info.json`, and `draft_meta_info.json`. The adapter aligns its local-draft contract with [`duoec/duo-video`](https://github.com/duoec/duo-video) commit `ef4eb46c823910553f901649f2f13fd7575e748f` (skeleton templates live under `skills/video-recap/references/jianying/`):

- root schema profile `version: 360000`, `new_version: 111.0.0`, and template `app_version: 5.9.5-beta1`, including `common_mask` in the material skeleton;
- all segment times converted to integer microseconds at one boundary;
- narration, BGM, and SFX exported as separate audio tracks; base video clips and image/animated-video overlays exported as video tracks; subtitles exported as `type: subtitle` text tracks with UTF-16 character ranges;
- native `KFTypeVolume` keyframes (from `_audio.py::ducking_keyframes`) and split BGM loops remain editable;
- framing & kinetic export: `video[].crop` / `focus` and `canvas.viewport.fit` map to JianYing `clip.scale`, `clip.transform`, and `material.crop` (`video[].pan` uses its midpoint focus and emits a note); `overlays[].kinetic` maps to native editable text segments; not exported: `video[].pan` animation keyframes, overlay `fade_in` / `fade_out` / `motion`, and every `subtitle_style` field except `safe_y` (subtitles are plain white text with no line wrapping or trailing-punctuation stripping);
- half-open interval allocation: adjacent segments reuse a track, while overlapping video/overlay/text material moves to a numbered sibling track.

The upstream README's “verified with 剪映 v10.1.0” is an application smoke-test claim; embedded `5.9.5-beta1` is the upstream JSON template profile, not a claim that this project installs or emulates 剪映 5.9.5.

### Portable media bundle

Bundling is on by default so a moved or cloned draft opens cleanly without machine-specific absolute paths. Files are copied once per real path (`os.path.realpath`) into:

```text
Resources/local/video/
Resources/local/audio/
Resources/local/image/
```

Material paths in `draft_content.json` use JianYing's `##_draftpath_placeholder_…_##/Resources/local/...` form, indexed in `draft_meta_info.json` with `file_Path`, `metetype` (`video` / `music` / `photo`), ID, the copied file's MD5 (recorded only, not used for dedup), duration, dimensions, and timestamps. Missing media aborts staging. On macOS, `--no-bundle-media` requests independent copy-on-write clones with a copy fallback. Other hosts register external paths. Converted MOV overlays and generated masters always stay in the draft. Existing non-empty draft folders are never overwritten (a numbered sibling is created instead), and staging + atomic rename prevents publishing half-written drafts.

The main video ends all tracks, with notes for clipped material. The adapter computes framing from the cropped image centre. Ordinary kinetic titles precede the subtitle. Chapter cards put the chapter number first. Straight-alpha MOV overlays are premultiplied in a separate ProRes 4444 file. Set `alpha_mode: "premultiplied"` on previously converted overlays.

With explicit loudness or true-peak targets, `--audio-mode auto` adds a rendered master and mutes the native audio tracks. Original sound moves to a separate editable track. To remix, mute the master and enable the required tracks, or export with `--audio-mode editable`. Use `--audio-mode master` to force the mix.

Run `export_jianying.py timeline.json --check-export movie.mp4 --master-wav path/to/master.wav` to compare picture length, rate and the opening audio. The optional `--repair-to new.mp4` remuxes a verified 2112-sample AAC delay into a new file and rechecks the result. Full-length review is still required.

### Duo-video protocol mapping

The adapter deep-copies the pinned MIT templates (`duo-video@ef4eb46`) before populating authored values:

| `timeline.json` v3 | JianYing draft output |
| --- | --- |
| `video[]` clips + original-audio ducking | `materials.videos` + base video track segments with `KFTypeVolume` keyframes |
| `audio.narration[]`, `audio.bgm[]`, `audio.sfx[]` | Separate `materials.audios` tracks; looped BGM split into windowed pieces (constant bed gain by default; ducking keyframes emitted only when `mix.duck.bgm_under_narration` is set) |
| `overlays[]` (PNG or `.mov`/`.webm` video) | `type: photo` (images) or `type: video` (animated overlays) bundled into `Resources/local/{image,video}/` on overlay track(s) with `rect` converted to center-origin transforms (fades and motion dropped) |
| `subtitles[]` + `subtitle_style.safe_y` | `type: subtitle` white text materials with UTF-16 ranges, placed vertically from `safe_y` |

## Isolation and failure behavior

- `export_jianying.py` is a strictly unidirectional leaf CLI: core primitives (`probe.py`, `frames.py`, `transcribe.py`, `tts.py`, `render.py`, `check.py`) never import it.
- `export_jianying.py` itself uses Python 3.10+ stdlib, `ffmpeg` and `ffprobe` (optional main dependencies in `pyproject.toml` are only needed by vision/audio tools such as `reframe.py`, `separate.py`, and `beats.py`).
- Export failure never invalidates an already-rendered `render.py` MP4.
- Source clips remain un-burned in the editable draft; `render.py`'s MP4 remains the authoritative final render.

## Verification boundary and manual smoke checklist

Automated tests verify `timeline.json` v3 export structure, media bundling, UTF-16 subtitle ranges, `audio.sfx` tracks, animated `.mov`/`.webm` overlay bundling, and shared `_audio.py` ducking keyframes. On macOS, JianYing Pro `10.8.7-beta1` detected and registered a generated bundled smoke draft (`copy_draft_external`, `errno: 0`) with online video/narration/BGM/subtitle/overlay tracks that survived save-close-reopen.

AutoJY is a separate desktop-automation pipeline in the duo-video ecosystem and is not shipped or claimed here. With a desktop 剪映 install, verify:

1. the draft appears in the draft list;
2. video, narration, BGM, SFX, subtitles, and image/video overlays are online and editable;
3. track order, overlap lanes, and UTF-16 subtitle styling survive reopening;
4. `KFTypeVolume` ducking automation is visible and audible;
5. no absolute-path or offline-media warning appears.

## Acknowledgements

The draft schema also references [pyJianYingDraft](https://github.com/GuanYixuan/pyJianYingDraft) and [capcut-mate](https://github.com/Hommy-master/capcut-mate) (Apache-2.0). Only the pinned MIT JSON protocol skeletons under `skills/video-recap/references/jianying/` are vendored; no upstream executable code, binaries, or credentials are included.
