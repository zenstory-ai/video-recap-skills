# Smoothstep `pan`, Seam `transitions_preview.jpg`, Structural QA, `audio_qa_16k.wav`, SRT `--align`, and Upstream `probe.py --faces`

Status: implemented

## Problem
- Horizontal-to-vertical framing only supported static `focus`, lacking an explicit opt-in `pan` primitive and a rendered post-crop 4-frame seam inspection sheet (`transitions_preview.jpg`) for agent visual sign-off.
- `check.py` did not yet flag cold-open hook hollowing in the body, >12s subtitle gaps in speech/narration zones, or `<40ms` truncated final subtitles without terminal punctuation, nor export a lightweight 16kHz mono WAV (`audio_qa_16k.wav`) for multimodal audio listening review.
- Manual external `.srt` files (especially dubbed/foreign audio) can sit 0.2–0.4s off actual speech onset/offset unless aligned to local Whisper word timestamps (`transcribe.py --align`).
- Upstream YuNet face hints (`eye_cx` / `face_pair`) were not directly exposed from `probe.py --faces` into `probe.json`.

## Decision
- Add `parse_pan` + FFmpeg smoothstep `crop` expression in `_common.py` / `render.py` (`end_s - start_s >= 0.35s`, strictly opt-in, zero auto-reframe override in `render.py`).
- Add `build_transitions_preview` and `probe_video_faces` in `_vision.py` (wired into `check.py --inspect-dir` and `probe.py --faces` only; `render.py` never imports `_vision`).
- Add `check_cold_open_hollow` (`_common.py`), `check_subtitle_structure` (`_subtitles.py`), `<0.24s` short-clip flash alignment (`_qc_probes.py`), and `audio_qa_16k.wav` export (`check.py --inspect-dir`).
- Add `align_cues_with_words` (`_subtitles.py`) and `--align` in `transcribe.py` using local Whisper word-level timestamps with graceful fallback.
- Raise `SKILL_TOTAL_PY_LOC_BUDGET` from `9500` to `9900` while keeping every module `<= 550` lines and `<= 20` scripts per skill.
