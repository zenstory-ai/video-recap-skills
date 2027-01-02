<!-- Last synced with README.md: 2027-01-02 -->
<p align="center">
  <img src="https://raw.githubusercontent.com/zenstory-ai/zenstory/main/apps/web/public/brand/zenstory-ai-mark.svg" alt="ZenStory AI" width="76" height="76">
</p>

<h1 align="center">Video Recap Skills</h1>

<p align="center">
  <b>A video editing and narration skill pack for coding agents: review footage, structure a story, cut and mix audio, add captions and motion text, inspect a local review report, and export an editable JianYing / CapCut draft. Works with Claude Code, Google Antigravity (AGY), Codex CLI, OpenCode, and OpenClaw.</b>
</p>

<p align="center">
  <a href="https://zenstory.ai/video-recap"><b>Project page</b></a>
  &nbsp;·&nbsp;
  <a href="#what-you-can-edit"><b>Formats</b></a>
  &nbsp;·&nbsp;
  <a href="#how-an-edit-runs"><b>Workflow</b></a>
  &nbsp;·&nbsp;
  <a href="#install"><b>Install</b></a>
  &nbsp;·&nbsp;
  <a href="#quick-start"><b>Quick start</b></a>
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

Hand your local footage and editing brief to a coding agent, and it takes the edit from raw video to final delivery. It reads transcripts and targeted frames to understand what happens, checks the hook and script with you before generating voiceovers, then handles cutting, vocal separation, vertical reframing, mixing, and captions—outputting a finished MP4, a local review page, and an editable JianYing / CapCut draft. Editorial decisions stay with the multimodal agent, deterministic media work lives in local CLI scripts, and every step shares one `timeline.json` so small fixes only re-run the step you changed.

## What you can edit

Four dedicated format playbooks guide pacing, audio balance, and acceptance criteria; the agent picks the matching workflow up front:

- **Beat-synced montage (30–60s)**: Music-driven edits with original audio muted. Front-loads the strongest payoff in the first 3 seconds, uses spectral analysis to skip flat intros, snaps cuts to downbeats, lifts into the chorus at the climax, and avoids silent talking close-ups.
- **Dialogue fast-cut (30–90s)**: Keeps original actor dialogue while separating out source music with Demucs so new background music never clashes. Trims dead air at acoustic valleys, cuts filler lines, and inserts brief listener reaction shots only when a single shot runs long.
- **Short narrated commentary (1–2 min)**: Pairs a high-conflict hook and brisk storytelling narration with 1–3 intact original punchline moments. Automatically separates narration and dialogue captions by color, supports synthesis-time voiceover speed up to 1.15x (never post-warping rendered speech), balances voice loudness, and places kinetic callouts away from faces and subtitles.
- **Long-form multi-episode recap (15–40 min)**: Built for 10–40 episode drama recaps. Summarizes each episode into 10–20 lines of Markdown notes to trace the main plot and character arcs, drafts a read-through script, matches each narration clause to real shots by measured voiceover length, and renders in chunks with chapter cards.

## How an edit runs

1. **Digest footage and check the script first**: Before editing, the tools verify local dependencies, flag subtitle-duration mismatches against the video, and optionally word-align shifted external `.srt` files via local Whisper. Transcripts are chunked at natural pauses alongside dialogue-free high-cut action windows, and frames are extracted only for candidate moments. If web search is enabled, the agent may look up character relations and episode arcs, while every event and quote in the final cut must come from the actual transcripts and frames. You review the hook, spine, and plain-text script before running TTS, vocal separation, or rendering.
2. **Cut, mix, and reframe for vertical screens**: Format-specific tools trim dialogue gaps, insert J/L-cut reactions, separate vocals with local dropout patching, and snap cuts to music beats. For horizontal-to-vertical framing, the agent decides which subject each clip keeps, then local open-source ONNX models—YuNet for facial landmarks and YOLOX-s for head-and-shoulder bounds—refine subject centering, support smoothstep in-shot `pan` easing, and optionally split clips across interior native cuts so shot/reverse-shot scenes stay centered on the active speaker; manually tuned clips can be locked against overwrites. Mixing automatically aligns narration and original dialogue loudness over a steady music bed, with optional luma-only contrast cleanup that leaves skin tones untouched.
3. **Kinetic text and Remotion overlays**: Three built-in motion text styles—keyword pops, short emphasis titles, and chapter cards—automatically dodge faces, bottom subtitles, and corner logos. When Node is available, the same entries feed directly into the Remotion template for smooth animation; otherwise they render cleanly as static RGBA plates.
4. **Local review report and JianYing / CapCut export**: `check.py` fails only on real file breakage while collecting contextual items—flash frames, stray boundary frames, clipped speech, talking mouths under narration, cropped-out faces, cover candidates, motion/exposure jumps, and long subtitle lines—alongside 4-frame transition and focus-seam previews and a self-contained `out/qa/report.html` page with an embedded player, one-click timestamp seeking, contact sheets, synced A/B blind comparison, and reference baseline diffs. When you want to polish by hand, `export_jianying.py` generates a multi-track JianYing / CapCut draft preserving vertical crop framing, editable kinetic text, an optional loudness-matched master track with muted editable stems, and a post-export frame/AAC alignment check.

## Architecture and the two skills

The repository ships two self-contained skills: **`video-recap`** runs the full editing and narration pipeline, while **`video-reference`** analyzes one or more finished reference videos locally to extract opening 3s hook strips, framing layout, story compression density, pause trimming, and music rhythm into a spoiler-free `REFERENCE_NOTES.md` and `reference_metrics.json` baseline.

Human plans live in readable Markdown (`BRIEF.md`, `MEDIA_NOTES.md`, `EDIT_PLAN.md`, `PROMO.md`), and every CLI coordinates through canonical `timeline.json` v3.

```mermaid
flowchart LR
    src(["Source Media / Subs / Music"]) --> l1["1. Digest Footage<br/>probe · transcribe · frames"]
    l1 --> l2["2. Format & Script<br/>MEDIA_NOTES · EDIT_PLAN"]
    l2 --> tl["timeline.json v3"]
    l3a["Cut & Audio<br/>tighten · separate · beats · tts"] -.-> tl
    l3b["Frame & Packaging<br/>reframe · packaging · plan"] -.-> tl
    tl --> render["Final Render (-14 LUFS)<br/>render.py → final.mp4"]
    tl --> check["QC & Review Page<br/>check.py → check.json + report.html"]
    tl --> jy["JianYing Multi-Track Draft<br/>export_jianying.py"]
```

| Skill | What is inside | Main outputs |
|---|---|---|
| [`video-recap`](skills/video-recap/) | 6 core CLIs (probe, frames, transcribe, tts, render, check), 7 companion tools (long-form planner, vocal separation, beat snapping, dialogue tightening, vertical reframing, packaging, JianYing export), 4 format playbooks, and 3 craft guides | `out/final.mp4`, `timeline.json`, `check.json`, `out/qa/report.html`, `out/jianying/` |
| [`video-reference`](skills/video-reference/) | Local-only analyzer `analyze_reference.py` supporting single-video breakdown and multi-video style baselines, opening 3s strips, contact sheets, and pacing/audio metrics | `reference_metrics.json`, `hook_3s.jpg`, `contact_sheet.jpg`, `REFERENCE_NOTES.md` |

## Install

### 1. Prerequisites

Requires **Python 3.10+** and **`ffmpeg` / `ffprobe`** on `PATH`. Installing the project dependencies unlocks Demucs vocal separation, spectral beat analysis, and local ONNX face/person reframing; core cutting, rendering, and physical checks also work with Python stdlib and `ffmpeg` alone. Open-source ONNX weights (YuNet and YOLOX-s) are downloaded on first demand, verified by SHA-256, and cached in `~/.cache/video-recap/models`.

```bash
brew install ffmpeg          # macOS (install ffmpeg-full if you need burned-in libass subtitles)
pip install -e .             # installs numpy, scipy, opencv-python-headless, onnxruntime, demucs, Pillow, etc.
python3 scripts/smoke_models.py --download yunet yolox_s   # optional: pre-cache and verify ONNX weights
```

The core pipeline runs locally by default; outbound network calls happen only when you explicitly configure cloud ASR or TTS environment variables (`ASR_API_URL` / `ASR_API_KEY`, `FISH_API_KEY`, `OPENAI_API_KEY`, `INDEX_TTS_ENDPOINT`). See [Remote Services](skills/video-recap/references/remote-services.md) for the full disclosure.

### 2. Add to your coding agent

In **Claude Code**:

```text
/plugin marketplace add zenstory-ai/video-recap-skills
/plugin install video-recap-skills@video-recap
```

<details>
<summary><strong>Google Antigravity (AGY) · Codex CLI · OpenCode · OpenClaw installation</strong></summary>

**Google Antigravity (AGY)**: install with the `agy` CLI to import `.claude-plugin/plugin.json` across both Antigravity CLI and Antigravity App, exposing `/video-recap` and `/video-reference` (see the [official Agent Skills docs](https://antigravity.google/docs/skills)):

```bash
agy plugin install https://github.com/zenstory-ai/video-recap-skills
agy plugin list
```

You can also place `skills/video-recap` and `skills/video-reference` directly under `<workspace>/.agents/skills/` or globally in `~/.gemini/config/skills/`.

**Codex CLI**

```bash
codex plugin marketplace add zenstory-ai/video-recap-skills
codex plugin add video-recap-skills@video-recap
```

**OpenCode**: per the [official Agent Skills docs](https://opencode.ai/docs/skills/), link the skills into `.opencode/skills/`:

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

ClawHub packages are tracked in [.clawhub/publish.json](.clawhub/publish.json); full release history lives in [CHANGELOG.md](CHANGELOG.md).

## Quick start

Describe your footage paths and what you want to cut in plain language:

```text
# 1. Beat-synced montage (30–60s)
Cut /path/to/ep1..ep4.mp4 with /path/to/bgm.flac into a 45s 3:4 vertical montage.
Put the biggest punch in the first 3 seconds, snap cuts to the beat with a chorus lift, and give me the review report.

# 2. Dialogue fast-cut (30–90s)
Turn the confrontation scene in /path/to/ep2.mp4 into a 60s vertical fast-cut.
Strip out the original background music and replace it with a new track, cut dead air without clipping words, and export a JianYing draft.

# 3. Short narrated commentary (1–2 min)
Make an 80s 3:4 commentary from /path/to/ep1.mp4 and ep2.mp4.
Show me the hook and narration script before generating voiceover, keep 2 intact original punchlines, color-code narration vs. dialogue captions, and add subtle kinetic callouts.

# 4. Long-form multi-episode recap or reference breakdown
Turn /path/to/ep1..ep10.mp4 into a 20-minute continuous recap;
or analyze /path/to/reference.mp4 first to write reusable pacing notes before editing in that style.
```

## JianYing export preview

Beyond rendering the final MP4, export a multi-track JianYing / CapCut draft with vertical framing, editable kinetic text, and loudness-matched master + muted editable stems:

<img alt="Exported JianYing multi-track draft: source clips, narration, BGM, SFX, and captions on separate tracks" src="docs/jianying-export.jpg" width="100%">

## Documentation

| Category | Links |
|---|---|
| **Format Playbooks & Craft** | [Montage 30-60s](skills/video-recap/references/playbooks/montage-short.md) · [Dialogue Fast-Cut 30-90s](skills/video-recap/references/playbooks/dialogue-fastcut.md) · [Short Commentary 1-2m](skills/video-recap/references/playbooks/commentary-short.md) · [Long-Form Recap 15-40m](skills/video-recap/references/playbooks/long-form-recap.md) · [Pacing & Story](skills/video-recap/references/craft/pacing-and-story.md) · [Framing & Text](skills/video-recap/references/craft/framing-and-text.md) · [Sound & Music](skills/video-recap/references/craft/sound-and-music.md) |
| **Contracts & Boundaries** | [timeline.json v3 Contract](skills/video-recap/references/timeline-schema.md) · [Kinetic Text & SFX](skills/video-recap/references/packaging-and-sfx.md) · [JianYing Export](skills/video-recap/references/jianying-export.md) · [Remote Services](skills/video-recap/references/remote-services.md) |
| **Architecture & Specs** | [Architecture Overview (ZH)](docs/architecture.md) · [Production Boundaries (ZH)](docs/production-boundaries.md) · [Multi-track Timeline & JianYing Protocol](docs/timeline-and-jianying.md) · [Test Suite (ZH)](tests/README.md) |
| **Practical Guides** | [Recap Script Writing (ZH)](docs/video-recap-script-writing.md) · [Grounding Analysis Without Invented Plot (ZH)](docs/ai-video-analysis-without-invented-plot.md) · [JianYing / CapCut Draft Export (ZH)](docs/capcut-jianying-draft-export.md) · [Open-Source AI Video Recap Tools Comparison (ZH)](docs/open-source-ai-video-recap-tools.md) |

## Acknowledgements & License

- Thanks to the [LINUX DO](https://linux.do) community; JianYing protocol skeletons reference [pyJianYingDraft](https://github.com/GuanYixuan/pyJianYingDraft), [capcut-mate](https://github.com/Hommy-master/capcut-mate), and [duo-video](https://github.com/duoec/duo-video).
- MIT License — see [LICENSE](LICENSE).

## Part of ZenStory AI

| Project | What it does |
| --- | --- |
| [oh-story](https://github.com/zenstory-ai/oh-story) | Web-fiction writing skill pack: chart scanning, deconstruction, drafting, de-AI-flavor polish, and cover design |
| [drama-skills](https://github.com/zenstory-ai/drama-skills) | AI short-drama / motion-comic suite: scripts, character assets, storyboards, prompts, and independent review |
| [novel-to-game](https://github.com/zenstory-ai/novel-to-game) | Agent skills for source-grounded novel adaptation, runtime builds, and blind-playtest QA |
| [video-recap-skills](https://github.com/zenstory-ai/video-recap-skills) | General-purpose AI video editing & recap skill pack with editorial craft, local execution tools, motion packaging, and JianYing export (this repo) |
| [oh-story-dsh](https://github.com/zenstory-ai/oh-story-dsh) | Community DeepSeek Harness plugin integrating novel, short-drama, game, and video-recap workbenches |
| [zenstory](https://github.com/zenstory-ai/zenstory) | Chat-to-create AI novel-writing workbench ([app.zenstory.ai](https://app.zenstory.ai)) |
