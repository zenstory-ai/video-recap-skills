# v1.0 Four-Layer Architecture, Main Dependencies & Guardrail Budgets

- **Date**: 2026-12-19
- **Status**: Implemented (Milestone 1 landed; Milestones 2–5 staged on `feat/v1.0-architecture`)

## Decision

Reorganize `skills/video-recap/` around a single orchestrator entrypoint (`SKILL.md`) and four decoupled layers over canonical `timeline.json` v3:

1. **Layer 1 (Minimal Digest)**: Pause-chunked subtitle reading blocks and dialogue-free visually active gap hints (`transcribe.py`, `probe.py`), paired with optional web-searched character/episode maps under a strict anti-hallucination rule and targeted `frames.py` spot-checks.
2. **Layer 2 (4 Format Playbooks + Shared Craft)**: Replace the merged `editorial-craft.md` + `long-form*.md` with 4 lazy-loaded `references/playbooks/` (`montage-short`, `dialogue-fastcut`, `commentary-short`, `long-form-recap`) and 3 cross-cutting `references/craft/` cards (`pacing-and-story`, `framing-and-text`, `sound-and-music`). Upgrade `video-reference` so craft signals (information density, 3s hook, pause trimming, audio rhythm, text emphasis) precede raw shot stats.
3. **Layer 3 (Atomic Media Primitives)**: Declare out-of-the-box main dependencies in `pyproject.toml` (`numpy`, `scipy`, `opencv-python-headless`, `onnxruntime`, `demucs`, `Pillow`) and add `_models.py` for SHA-256-verified local caching of lightweight Apache-2.0/MIT ONNX weights (never committed to git). Future milestones add `separate.py`, `beats.py`, `tighten.py`, `reframe.py`, and upgraded generic kinetic text in `packaging.py`.
4. **Layer 4 (Dual-Layer QA)**: Shift deterministic checks left into compile/render while expanding `check.py` with structured `warn` / `review_hints` for flash frames, residual cuts, clipped speech, mouth-clash, reframing defects, and promo alignment.

## Budget Adjustments (Milestone 1)

- Keep per-file caps unchanged: `MAX_SCRIPT_MODULE_LINES = 550`, `SKILL_MD_CHAR_BUDGET = 4300`, `REFERENCE_CHAR_BUDGET = 2500`, `MAX_PY_FILES_PER_SKILL = 20`.
- Raise `SKILL_TOTAL_CHAR_BUDGET` from `22000` to `26000` because four format playbooks are lazy-loaded one at a time instead of read simultaneously.
- Raise `SKILL_TOTAL_PY_LOC_BUDGET` from `5600` to `6200` for Milestone 1 (`_models.py`, pause-block digest & visual-active gap hints in `probe.py`/`transcribe.py`, and `craft_signals` in `analyze_reference.py`).
- Add `"_models"` to `CORE_MODULES`.
