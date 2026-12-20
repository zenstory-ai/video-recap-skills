<!-- Last synced with README.md: 2026-12-20 -->
<p align="center">
  <img src="https://raw.githubusercontent.com/zenstory-ai/zenstory/main/apps/web/public/brand/zenstory-ai-mark.svg" alt="ZenStory AI" width="76" height="76">
</p>

<h1 align="center">Video Recap Skills</h1>

<p align="center">
  <b>Video editing and narration skill pack for coding agents: footage review, story cutting, voiceover mixing, subtitle & motion packaging, physical QC, and JianYing/CapCut draft export for Claude Code, Google Antigravity (AGY), Codex CLI, OpenCode, and OpenClaw.</b>
</p>

<p align="center">
  <a href="https://zenstory.ai/video-recap"><b>Project page</b></a>
  &nbsp;·&nbsp;
  <a href="#editorial--post-production-craft"><b>Editorial Craft</b></a>
  &nbsp;·&nbsp;
  <a href="#install"><b>Install</b></a>
  &nbsp;·&nbsp;
  <a href="#quick-start"><b>Quick start</b></a>
  &nbsp;·&nbsp;
  <a href="#how-it-works"><b>Architecture</b></a>
  &nbsp;·&nbsp;
  <a href="README.md"><b>中文</b></a>
</p>

<p align="center">
  <a href="https://github.com/zenstory-ai/video-recap-skills/stargazers"><img alt="Stars" src="https://img.shields.io/github/stars/zenstory-ai/video-recap-skills?style=flat-square&color=22D3EE&logo=github&logoColor=white&label=Stars"></a>
  <a href="https://github.com/zenstory-ai/video-recap-skills/releases/latest"><img alt="Release" src="https://img.shields.io/github/v/release/zenstory-ai/video-recap-skills?style=flat-square&color=081431&label=Release"></a>
  <img alt="Skills 2" src="https://img.shields.io/badge/Skills-2-081431?style=flat-square">
  <a href="https://www.python.org/"><img alt="Python 3.10%2B" src="https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white"></a>
  <a href="https://github.com/zenstory-ai/video-recap-skills/actions/workflows/skill-validate.yml"><img alt="CI" src="https://img.shields.io/github/actions/workflow/status/zenstory-ai/video-recap-skills/skill-validate.yml?style=flat-square&label=CI"></a>
  <a href="./LICENSE"><img alt="License MIT" src="https://img.shields.io/badge/License-MIT-1F6FEB?style=flat-square"></a>
</p>

https://github.com/user-attachments/assets/f3c2df0c-6869-4f5b-8f4c-cce70b58b667

> The 59-second showcase above (*Guohuo*) was made with v0.7; see the archive note in [examples/guohuo-60s/](examples/guohuo-60s/).

## Editorial & Post-Production Craft

Most automated editing failures come from tangling format rules, editorial judgment, A/V primitives, and QA together. `video-recap-skills` keeps one top-level orchestrator (`skills/video-recap/SKILL.md`) and one `timeline.json` v3 bus, cleanly decoupled into four layers: **Minimal Digest → Four Format Playbooks & Shared Craft → Atomic A/V CLIs + Local ONNX Models → Dual-Layer QC & Single-File Review Report**:

### 1. Four Independent Format Playbooks (`references/playbooks/`)
- **Montage (`montage-short`, 30–60s)**: Muted/music-driven edits; `beats.py` uses `numpy`/`scipy` low-band drum + spectral-flux analysis to skip flat intros, snap cuts to downbeats without crossing native cuts, and optionally cut into chorus lifts; hook-first opening, avoiding silent talking close-ups (with crying/screaming/shock exemption).
- **Dialogue Fast-Cut (`dialogue-fastcut`, 30–90s)**: Original dialogue with `separate.py` (Demucs + dialogue energy guard) replacing source music; `tighten.py` trims dead gaps per source with acoustic-valley snapping and triggers 0–3 J/L-cut reaction inserts only on long (>5s) single shots.
- **Short Commentary (`commentary-short`, 1–2m)**: High-conflict hook + vivid colloquial narration + 1–3 intact original punchline scenes; supports `tts.py --speed` (≤1.15x), automatic voice loudness balancing, and face/subtitle-safe kinetic callouts.
- **Long-Form Multi-Episode Recap (`long-form-recap`, 15–40m)**: Unified 10–20 line per-episode `MEDIA_NOTES.md` → `plan.py` clause-to-shot build, read-through script & QA sampling → chunked rendering with voice balance & chapter cards.

### 2. Layer 1 Minimal Digest & Upfront Guardrails
- **Pause-chunked transcripts + silent visual-active gaps**: `transcribe.py` chunks subtitles at natural pauses and pairs with `probe.py --scenes` to flag dialogue-free high-cut action windows; `frames.py` pulls targeted contact sheets only for candidate segments.
- **Subtitle-duration mismatch preflight**: `probe.py --preflight` and `transcribe.py` compare sidecar `.srt`/`.vtt` end timestamps against video duration to catch cut/version mismatches before downstream alignment.
- **Cheap checkpoint & anti-hallucination rule**: Align hook, story spine, and plain-text narration script before running TTS/separation/render; web search is for character/plot orientation only — every delivered event and quote must come from actual transcripts and inspected frames.

### 3. Atomic A/V Capabilities, Portrait Reframing & Generic Kinetic Text
- **VLM semantics + local ONNX reframing**: `reframe.py` combines YuNet (5-point face landmarks) and `onnxruntime` YOLOX-s (person/head-shoulder boxes) for static portrait centering, top-watermark immunity, crop-local coordinate alignment, `--split-on-cuts`, and `locked: true` protection; `export_jianying.py` exports exact `cover`/`focus`/`crop` framing to JianYing/CapCut.
- **Audio balance, dual-color captions & luma-only dehaze**: `mix.auto_balance_voices` (including >48-clip chunked long-form renders) aligns narration & original dialogue loudness and reports `voice_bgm_snr_db`; mixed narration/dialogue cues auto-render in distinct colors; optional `color.dehaze_luma` adjusts luma contrast only without touching hue or skin tones.
- **Generic open-source kinetic text + Remotion bridge**: `packaging.py kinetic` offers `keyword_pop`, `emphasis`, and `chapter_card` primitives that automatically dodge faces, bottom subtitles, and corner/logo `avoid_rects`, syncing natively to both JianYing text tracks and Remotion `PackagingOverlay.tsx`.

### 4. Dual-Layer Non-Blocking QC & Local Review Page
- **Hard physical fail vs. contextual hints**: `check.py` fails only deterministic breakage; flash frames, ±3f residual native cuts, outro speech cutoffs, multi-source subtitle offsets, dual-frame talking mouths, source-vs-output cropped-out faces, 5-point 4D cover scoring, whip-pan/luma jumps, and >2-line captions surface in `review_hints` (with transparent `limitations` if vision models degrade).
- **Zero-dependency single-file `out/qa/report.html`**: `--inspect-dir` emits a local review page with embedded video player, one-click `review_hints` seeking, and all QA sheets; pass `--compare prev.mp4` for synced A/B blind review.

## How it works

The pack ships two self-contained skills: **`video-recap`** (four-layer editing & recap orchestrator) and **`video-reference`** (local breakdown of reference videos into `craft_signals`, pacing/energy structure, and playbook-aligned `REFERENCE_NOTES.md`).

- **Out-of-the-box main deps + cached open-source weights**: `pyproject.toml` declares `[project]` dependencies (`numpy`, `scipy`, `opencv-python-headless`, `onnxruntime`, `demucs`, `torchaudio`, `soundfile`, `Pillow`); lightweight Apache-2.0/MIT ONNX models (`yunet`, `yolox_s`) are downloaded on first demand and SHA-256 verified by `_models.py` into `~/.cache/video-recap/models` (never committed to git). Core cutting, rendering, and physical checks also degrade cleanly to Python stdlib + `ffmpeg`; remote requests happen only when cloud ASR/TTS is explicitly configured (see [Remote Services](skills/video-recap/references/remote-services.md)).
- **Markdown for planning, `timeline.json` for execution**: `BRIEF.md`, `MEDIA_NOTES.md`, `EDIT_PLAN.md`, and `PROMO.md` stay human-readable Markdown while all 13 CLIs coordinate through canonical `timeline.json` v3.

```mermaid
flowchart LR
    src(["Source Media / Subs / BGM"]) --> l1["Layer 1 · Minimal Digest<br/>probe · transcribe · frames"]
    l1 --> l2["Layer 2 · Format Playbooks<br/>MEDIA_NOTES · EDIT_PLAN"]
    l2 --> tl["timeline.json v3"]
    l3a["Layer 3 · Cut & Audio<br/>tighten · separate · beats · tts"] -.-> tl
    l3b["Layer 3 · Frame & Text<br/>reframe · packaging · plan"] -.-> tl
    tl --> render["Final Render (-14 LUFS)<br/>render.py → final.mp4"]
    tl --> check["Layer 4 · Dual-Layer QC<br/>check.py → check.json + report.html"]
    tl --> jy["JianYing Multi-Track Draft<br/>export_jianying.py"]
```

| Skill | Components | Core Deliverables |
|---|---|---|
| [`video-recap`](skills/video-recap/) | 6 core CLIs (`probe.py`, `frames.py`, `transcribe.py`, `tts.py`, `render.py`, `check.py`) + 7 companion tools (`plan.py`, `tighten.py`, `separate.py`, `beats.py`, `reframe.py`, `packaging.py`, `export_jianying.py`) + 4 Playbooks & 3 Craft guides | `out/final.mp4`, `timeline.json`, `check.json`, `out/qa/report.html`, `out/jianying/` |
| [`video-reference`](skills/video-reference/) | 1 local-only analyzer CLI (`analyze_reference.py`): outputs `craft_signals` (first-3s hook, compression ratio, gap/energy profile & playbook hints) and contact sheet | `reference_metrics.json`, `contact_sheet.jpg`, `REFERENCE_NOTES.md` |

## Install

### 1. Prerequisites & main dependencies

Requires **Python 3.10+** and **`ffmpeg` / `ffprobe`** on `PATH`. Install the project dependencies to unlock local vocal separation, spectral beat snapping, and ONNX face/person reframing out of the box:

```bash
brew install ffmpeg          # macOS (for burned-in libass subtitles, install ffmpeg-full)
pip install -e .             # installs numpy, scipy, opencv-python-headless, onnxruntime, demucs, Pillow, etc.
python3 scripts/smoke_models.py --download yunet yolox_s   # optional: pre-cache & SHA-256 verify ONNX weights
```

For optional remote ASR or TTS backends, set the corresponding environment variables (`ASR_API_URL` + `ASR_API_KEY`, or `FISH_API_KEY` / `OPENAI_API_KEY` / `INDEX_TTS_ENDPOINT`); see [Remote Services](skills/video-recap/references/remote-services.md).

### 2. Add to your coding agent

In **Claude Code**:

```text
/plugin marketplace add zenstory-ai/video-recap-skills
/plugin install video-recap-skills@video-recap
```

<details>
<summary><strong>Google Antigravity (AGY) · Codex CLI · OpenCode · OpenClaw installation</strong></summary>

**Google Antigravity (AGY)**: install via the `agy` CLI (imports `.claude-plugin/plugin.json` into `~/.gemini/config/plugins/`, syncs across Antigravity CLI and Antigravity App, and exposes `/video-recap` and `/video-reference`; see the [official Agent Skills docs](https://antigravity.google/docs/skills)):

```bash
agy plugin install https://github.com/zenstory-ai/video-recap-skills
agy plugin list
```

Alternatively, place `skills/video-recap` and `skills/video-reference` in `<workspace>/.agents/skills/` (workspace-scoped) or `~/.gemini/config/skills/` (global across Antigravity App, CLI, and IDE).

**Codex CLI**

```bash
codex plugin marketplace add zenstory-ai/video-recap-skills
codex plugin add video-recap-skills@video-recap
```

**OpenCode**: per the [official Agent Skills documentation](https://opencode.ai/docs/skills/), project skills live under `.opencode/skills/<name>/SKILL.md`:

```bash
git clone https://github.com/zenstory-ai/video-recap-skills.git
cd video-recap-skills
mkdir -p .opencode
ln -s ../skills .opencode/skills
opencode debug skill
```

**OpenClaw**: clone the repository and import the plugin bundle:

```bash
openclaw plugins install ./video-recap-skills
openclaw skills list
```

</details>

ClawHub packages are tracked in [.clawhub/publish.json](.clawhub/publish.json); release history lives in [CHANGELOG.md](CHANGELOG.md).

## Quick start

Describe your footage paths and editing goals in plain language:

```text
# 1. High-energy beat-synced montage (montage-short, 30–60s, hook-first + chorus lift)
Cut /path/to/ep1..ep4.mp4 with /path/to/bgm.flac into a 45s 3:4 vertical montage, front-load the climax in the first 3s, snap cuts to downbeats without crossing native cuts, and generate report.html.

# 2. Dialogue fast-cut (dialogue-fastcut, 30–90s, Demucs music swap + gap tighten + J/L-cut)
Edit /path/to/ep2.mp4 into a 60s original-dialogue fast-cut: separate source BGM via Demucs, trim dead gaps at acoustic valleys, add reaction inserts only on >5s shots, and export a JianYing draft.

# 3. Short narrated commentary (commentary-short, 1–2m, dual-color captions + kinetic text)
Make an 80s 3:4 punchy commentary from ep1.mp4 and ep2.mp4 with 2 intact original punchlines, dual-color narration/dialogue captions, face/logo-safe kinetic callouts, and JianYing export.

# 4. Multi-episode long-form recap or reference breakdown (long-form-recap / video-reference)
Turn ep1..ep10.mp4 into a 20-minute continuous recap; or analyze /path/to/reference.mp4 first to distill hook pacing and format signals into REFERENCE_NOTES.md.
```

## JianYing export preview

Beyond rendering the final MP4, export a multi-track JianYing/CapCut draft for fine-tuning:

<img alt="Exported JianYing multi-track draft: source clips, narration, BGM, SFX, and captions on separate tracks" src="docs/jianying-export.jpg" width="100%">

## Documentation

| Category | Links |
|---|---|
| **Format Playbooks & Craft** | [Montage 30-60s](skills/video-recap/references/playbooks/montage-short.md) · [Dialogue Fast-Cut 30-90s](skills/video-recap/references/playbooks/dialogue-fastcut.md) · [Commentary Short 1-2m](skills/video-recap/references/playbooks/commentary-short.md) · [Long-Form Recap 15-40m](skills/video-recap/references/playbooks/long-form-recap.md) · [Pacing & Story](skills/video-recap/references/craft/pacing-and-story.md) · [Framing & Text](skills/video-recap/references/craft/framing-and-text.md) · [Sound & Music](skills/video-recap/references/craft/sound-and-music.md) |
| **Contracts & Boundaries** | [timeline.json v3 Contract](skills/video-recap/references/timeline-schema.md) · [Packaging & SFX](skills/video-recap/references/packaging-and-sfx.md) · [JianYing Export](skills/video-recap/references/jianying-export.md) · [Remote Services](skills/video-recap/references/remote-services.md) |
| **Architecture & Boundaries** | [Architecture Overview (ZH)](docs/architecture.md) · [Production Boundaries (ZH)](docs/production-boundaries.md) · [Multi-track Timeline & JianYing Protocol](docs/timeline-and-jianying.md) · [Test Suite (ZH)](tests/README.md) |
| **Case Study & Guides** | [*Guohuo* Archived Showcase](examples/guohuo-60s/) · [Recap Script Writing (ZH)](docs/video-recap-script-writing.md) · [Grounding Analysis Without Invented Plot (ZH)](docs/ai-video-analysis-without-invented-plot.md) |

## Acknowledgements & License

- Thanks to the [LINUX DO](https://linux.do) community; JianYing protocol skeletons reference [pyJianYingDraft](https://github.com/GuanYixuan/pyJianYingDraft), [capcut-mate](https://github.com/Hommy-master/capcut-mate), and [duo-video](https://github.com/duoec/duo-video).
- MIT License — see [LICENSE](LICENSE).

## Part of ZenStory AI

| Project | What it does |
| --- | --- |
| [oh-story-claudecode](https://github.com/zenstory-ai/oh-story-claudecode) | Web-fiction writing skill pack: chart scanning, deconstruction, drafting, de-AI-flavor polish, and cover design |
| [drama-skills](https://github.com/zenstory-ai/drama-skills) | AI short-drama / motion-comic suite: scripts, character assets, storyboards, prompts, and independent review |
| [novel-to-game](https://github.com/zenstory-ai/novel-to-game) | Agent skills for source-grounded novel adaptation, runtime builds, and blind-playtest QA |
| [video-recap-skills](https://github.com/zenstory-ai/video-recap-skills) | General-purpose AI video editing & recap skill pack with editorial craft, local execution tools, motion packaging, and JianYing export (this repo) |
| [oh-story-dsh](https://github.com/zenstory-ai/oh-story-dsh) | Community DeepSeek Harness plugin integrating novel, short-drama, game, and video-recap workbenches |
| [zenstory](https://github.com/zenstory-ai/zenstory) | Chat-to-create AI novel-writing workbench ([app.zenstory.ai](https://app.zenstory.ai)) |
