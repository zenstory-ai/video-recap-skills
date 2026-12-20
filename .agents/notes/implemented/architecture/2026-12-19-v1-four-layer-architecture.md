# v1.0 Four-Layer Architecture, Main Dependencies & Guardrail Budgets

- **Date**: 2026-12-19
- **Status**: Implemented (Milestones 1–5 complete on `feat/v1.0-architecture`)

## Decision

Reorganize `skills/video-recap/` around a single orchestrator entrypoint (`SKILL.md`) and four decoupled layers over canonical `timeline.json` v3:

1. **Layer 1 (Minimal Digest)**: Pause-chunked subtitle reading blocks and dialogue-free visually active gap hints (`transcribe.py`, `probe.py`), paired with optional web-searched character/episode maps under a strict anti-hallucination rule and targeted `frames.py` spot-checks.
2. **Layer 2 (4 Format Playbooks + Shared Craft)**: Replace the merged `editorial-craft.md` + `long-form*.md` with 4 lazy-loaded `references/playbooks/` (`montage-short`, `dialogue-fastcut`, `commentary-short`, `long-form-recap`) and 3 cross-cutting `references/craft/` cards (`pacing-and-story`, `framing-and-text`, `sound-and-music`). Upgrade `video-reference` so craft signals (information density, 3s hook, pause trimming, audio rhythm, text emphasis) precede raw shot stats.
3. **Layer 3 (Atomic Media Primitives)**: Declare out-of-the-box main dependencies in `pyproject.toml` (`numpy`, `scipy`, `opencv-python-headless`, `onnxruntime`, `demucs`, `Pillow`), add `_models.py` for SHA-256-verified local caching of lightweight Apache-2.0/MIT ONNX weights, `_vision.py` for shared YuNet face/safe-rect geometry, and companion CLIs `separate.py`, `beats.py`, `tighten.py`, `reframe.py`, plus generic open-source `packaging.py kinetic` synced to `export_jianying.py`.
4. **Layer 4 (Dual-Layer QA)**: Add `_qc_probes.py` and upgrade `check.py` to surface structured non-blocking `review_hints` for flash frames (`A->X->A` & short slivers), +/-3 frame residual native cuts, abrupt outro speech cut & subtitle offset/bleed, vocal separation drops, muted/narration talking close-ups, portrait cut-face/empty-frame/letterbox bars, cover candidate verification, and `PROMO.md` alignment.

## Final v1.0 Budget Adjustments

- Keep strict per-file caps unchanged: `MAX_SCRIPT_MODULE_LINES = 550`, `SKILL_MD_CHAR_BUDGET = 4300`, `REFERENCE_CHAR_BUDGET = 2500`, `MAX_PY_FILES_PER_SKILL = 20`, `MAX_ENV_VARS_TOTAL = 25`.
- `SKILL_TOTAL_CHAR_BUDGET`: raised from `22000` to `26000` (4 playbooks are lazy-loaded one at a time).
- `SKILL_TOTAL_PY_LOC_BUDGET`: raised from `5600` to `8800` to cover the 7 new cohesive v1.0 modules (`_models.py`, `_vision.py`, `_qc_probes.py`, `separate.py`, `beats.py`, `tighten.py`, `reframe.py`) while keeping every single file `<= 550` lines.
