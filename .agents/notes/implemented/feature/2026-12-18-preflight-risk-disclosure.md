# Pre-Edit Preflight Risk Disclosure in `probe.py` and `SKILL.md`

Status: implemented

## Problem
First-time users frequently try `video-recap` once without providing subtitles/ASR, configuring Fish Audio (or another natural TTS engine), installing Node/Remotion for dynamic packaging, or supplying BGM. Because scripts silently fall back to robotic OS TTS (`say`/`espeak`), static PNGs or plain subtitles, or blind cuts without dialogue timestamps, the resulting first cut underperforms expectations without warning the user beforehand.

## Decision
- Add pure-local, zero-network `preflight_report(...)` to `skills/video-recap/scripts/probe.py` and include `"preflight"` in `probe_sources(...)` output (plus standalone `probe.py --preflight [media...] [--srt ...] [--bgm ...] [--remotion-dir ...]`).
- Reuse the exact environment variable names already scanned in `transcribe.py` and `tts.py` (0 new env vars, 0 new script modules, stays within existing 6200 total Python LOC budget).
- Require the agent in `SKILL.md` Step 1 (and `references/remote-services.md` / `references/long-form.md`) to surface `preflight.risks` and degradation impacts to the user and get explicit confirmation before starting formal editing.
