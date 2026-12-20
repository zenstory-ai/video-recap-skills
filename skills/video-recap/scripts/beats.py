#!/usr/bin/env python3
"""Atomic BGM analyzer: high-energy entry / chorus lift detection, beat/downbeat grid, and timeline beat_snap."""

from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
from pathlib import Path
from typing import Any, Sequence

from _audio import pcm_rms_20ms
from _common import load_json, parse_fps, probe_media, resolve_source, save_json, timeline_video_spans

__all__ = [
    "analyze_bgm_beats",
    "main",
    "snap_timeline_to_beats",
]


def _smooth(values: Sequence[float], radius: int = 2) -> list[float]:
    n = len(values)
    if n == 0 or radius <= 0:
        return list(values)
    out: list[float] = []
    for i in range(n):
        lo, hi = max(0, i - radius), min(n, i + radius + 1)
        out.append(sum(values[lo:hi]) / (hi - lo))
    return out


def _estimate_bpm_and_grid(
    onsets: Sequence[float],
    hop_s: float,
    duration_s: float,
    *,
    min_bpm: float = 75.0,
    max_bpm: float = 175.0,
) -> tuple[float, list[float], list[float]]:
    n = len(onsets)
    if n < 12 or duration_s < 1.0:
        return 120.0, [], []
    min_lag = max(4, int(round(60.0 / max_bpm / hop_s)))
    max_lag = min(n // 2, int(round(60.0 / min_bpm / hop_s)))
    if max_lag <= min_lag:
        return 120.0, [], []

    best_lag, best_score = min_lag, -1.0
    for lag in range(min_lag, max_lag + 1):
        # Fundamental + 2x bar harmonic weighting prevents half/double-time collapse.
        acc = sum(onsets[i] * onsets[i - lag] for i in range(lag, n)) / max(1, n - lag)
        harm = (
            sum(onsets[i] * onsets[i - 2 * lag] for i in range(2 * lag, n)) / max(1, n - 2 * lag)
            if 2 * lag < n else 0.0
        )
        score = acc + 0.35 * harm
        if score > best_score:
            best_score, best_lag = score, lag

    period_s = best_lag * hop_s
    bpm = round(60.0 / period_s, 1)

    # Find best phase offset within one beat period.
    best_phase, best_phase_score = 0, -1.0
    for phase in range(best_lag):
        s = sum(onsets[idx] for idx in range(phase, n, best_lag))
        if s > best_phase_score:
            best_phase_score, best_phase = s, phase

    # Refine each beat slightly toward the strongest local onset within +/- 15% of a beat.
    search_r = max(1, int(round(best_lag * 0.15)))
    beats: list[float] = []
    idx = best_phase
    while idx < n:
        lo, hi = max(0, idx - search_r), min(n, idx + search_r + 1)
        peak_i = max(range(lo, hi), key=lambda k: onsets[k])
        t_s = round(peak_i * hop_s, 4)
        if t_s < duration_s and (not beats or t_s - beats[-1] >= period_s * 0.5):
            beats.append(t_s)
        idx += best_lag

    # Pick downbeat phase (0..3) maximizing summed onset energy on every 4th beat.
    if len(beats) >= 4:
        beat_energies = [onsets[min(n - 1, int(round(t / hop_s)))] for t in beats]
        down_phase = max(range(4), key=lambda p: sum(beat_energies[p::4]))
        downbeats = [beats[i] for i in range(down_phase, len(beats), 4)]
    else:
        downbeats = list(beats)
    return bpm, beats, downbeats


def _detect_energy_sections(
    rms_20ms: Sequence[float],
    hop_s: float,
    duration_s: float,
) -> tuple[float, list[float], list[dict[str, Any]]]:
    """Locate strong groove start (skipping flat intros) and chorus/climax energy lift points."""
    if not rms_20ms or duration_s <= 0:
        return 0.0, [], []
    win = max(1, int(round(1.0 / hop_s)))  # 1-second RMS buckets
    sec_db: list[float] = []
    for i in range(0, len(rms_20ms), win):
        chunk = rms_20ms[i:i + win]
        rms = math.sqrt(sum(v * v for v in chunk) / len(chunk))
        sec_db.append(round(20.0 * math.log10(max(rms, 1e-9) / 32768.0), 2))

    active = [db for db in sec_db if db > -55.0]
    if not active:
        return 0.0, [], []
    s_act = sorted(active)
    p75 = s_act[int(0.75 * (len(s_act) - 1))]
    med = statistics.median(active)
    groove_thr = max(s_act[0] + 6.0, med - 1.5)
    strong_thr = max(med + 1.0, p75 - 2.5)

    # First sustained groove entry (skip quiet/flat intro, stay within first 65% of track).
    max_intro_idx = max(1, int(len(sec_db) * 0.65))
    hook_start_s = 0.0
    for i in range(max_intro_idx):
        if sec_db[i] >= groove_thr and (i + 1 >= len(sec_db) or sec_db[i + 1] >= groove_thr - 1.5):
            hook_start_s = float(i)
            break

    # Chorus / climax lifts: jump >= 3.0 dB vs previous 2-second mean into strong zone.
    chorus_lifts: list[float] = []
    for i in range(2, len(sec_db)):
        prev_avg = (sec_db[i - 2] + sec_db[i - 1]) / 2.0
        if sec_db[i] >= strong_thr and (sec_db[i] - prev_avg) >= 3.0:
            if not chorus_lifts or (i - chorus_lifts[-1]) >= 6.0:
                chorus_lifts.append(float(i))

    # Segment energy into coarse high / build / low bands.
    sections: list[dict[str, Any]] = []
    for idx, db in enumerate(sec_db):
        band = "high" if db >= strong_thr else ("mid" if db >= med - 3.0 else "low")
        if sections and sections[-1]["energy"] == band:
            sections[-1]["end"] = min(round(duration_s, 3), float(idx + 1))
        else:
            sections.append({"start": float(idx), "end": min(round(duration_s, 3), float(idx + 1)), "energy": band})
    return round(hook_start_s, 3), chorus_lifts, sections


def analyze_bgm_beats(
    audio_path: str | Path,
    *,
    min_bpm: float = 75.0,
    max_bpm: float = 175.0,
) -> dict[str, Any]:
    """Analyze BGM energy envelope, high-energy hook start, chorus lifts, BPM, beats, and downbeats."""
    src = Path(audio_path)
    info = probe_media(src)
    dur_s = float(info.get("duration_s") or 0.0)
    if not info.get("has_audio") or dur_s <= 0:
        raise ValueError(f"Audio file has no playable audio stream: {src}")

    hop_s = 0.02
    rms = pcm_rms_20ms(src, 0.0, dur_s)
    smooth = _smooth(rms, radius=1)
    onsets = [0.0] + [max(0.0, smooth[i] - smooth[i - 1]) for i in range(1, len(smooth))]
    bpm, beats, downbeats = _estimate_bpm_and_grid(onsets, hop_s, dur_s, min_bpm=min_bpm, max_bpm=max_bpm)
    hook_start_s, chorus_lifts, sections = _detect_energy_sections(rms, hop_s, dur_s)

    # Align recommended hook start onto nearest beat/downbeat if within 1 beat.
    if downbeats and hook_start_s > 0:
        nearest = min(downbeats, key=lambda b: abs(b - hook_start_s))
        if abs(nearest - hook_start_s) <= 1.2:
            hook_start_s = round(nearest, 4)

    return {
        "audio": str(src),
        "duration_s": round(dur_s, 4),
        "bpm": bpm,
        "hook_start_s": hook_start_s,
        "chorus_lifts_s": chorus_lifts,
        "beats_s": beats,
        "downbeats_s": downbeats,
        "energy_sections": sections,
    }


def snap_timeline_to_beats(
    timeline: dict[str, Any],
    beats_data: dict[str, Any],
    *,
    base_dir: Path | None = None,
    max_shift_s: float = 0.35,
    lead_frames: int = 1,
    target: str = "downbeats",
    min_clip_s: float = 0.5,
    apply_hook_start: bool = False,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Snap montage cut boundaries onto nearest BGM downbeats/beats with visual lead, keeping JianYing compatibility."""
    tl = json.loads(json.dumps(timeline))
    fps = float(parse_fps((tl.get("canvas") or {}).get("fps")))
    lead_s = max(0, int(lead_frames)) / fps if fps > 0 else 0.0

    bgm_tracks = (tl.get("audio") or {}).get("bgm") or []
    bgm_offset = float(bgm_tracks[0].get("in", 0.0)) if bgm_tracks else 0.0
    bgm_at = float(bgm_tracks[0].get("at", 0.0)) if bgm_tracks else 0.0
    if apply_hook_start and bgm_tracks and beats_data.get("hook_start_s") is not None:
        bgm_offset = float(beats_data["hook_start_s"])
        bgm_tracks[0]["in"] = round(bgm_offset, 4)

    raw_grid = beats_data.get("downbeats_s" if target == "downbeats" else "beats_s") or beats_data.get("beats_s") or []
    tl_grid = [round(bgm_at + (float(t) - bgm_offset) - lead_s, 4) for t in raw_grid if float(t) >= bgm_offset]
    if not tl_grid:
        return tl, []

    src_durs: dict[str, float] = {}
    for clip in tl.get("video") or ():
        sref = str(clip["source"])
        if sref not in src_durs:
            p = resolve_source(tl, sref, base_dir)
            src_durs[sref] = float(probe_media(p)["duration_s"]) if p.is_file() else 1e9

    spans, _ = timeline_video_spans(tl)
    adjustments: list[dict[str, Any]] = []
    cursor = 0.0
    for idx, clip in enumerate(tl.get("video") or ()):
        speed = float(clip.get("speed") or 1.0)
        cur_dur = (float(clip["out"]) - float(clip["in"])) / speed
        natural_end = cursor + cur_dur
        if idx < len(spans) - 1:
            nearest = min(tl_grid, key=lambda b: abs(b - natural_end))
            delta = nearest - natural_end
            if abs(delta) <= max_shift_s and cur_dur + delta >= min_clip_s:
                new_out = round(float(clip["out"]) + delta * speed, 4)
                max_out = src_durs.get(str(clip["source"]), 1e9)
                if new_out <= max_out and new_out > float(clip["in"]) + min_clip_s * speed * 0.9:
                    old_out = float(clip["out"])
                    clip["out"] = new_out
                    cur_dur = (new_out - float(clip["in"])) / speed
                    adjustments.append({
                        "clip_id": clip.get("id", f"v{idx + 1}"),
                        "old_end_s": round(natural_end, 4),
                        "snapped_end_s": round(cursor + cur_dur, 4),
                        "beat_s": round(nearest + lead_s, 4),
                        "shift_s": round(delta, 4),
                        "old_out": old_out,
                        "new_out": new_out,
                    })
        cursor += cur_dur

    if bgm_tracks:
        bgm_tracks[0]["out"] = round(cursor, 4)
    return tl, adjustments


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Analyze BGM energy/beats and optionally snap timeline cuts to downbeats.")
    parser.add_argument("audio", help="Input BGM audio path.")
    parser.add_argument("--out", help="Output beats JSON path.")
    parser.add_argument("--min-bpm", type=float, default=75.0)
    parser.add_argument("--max-bpm", type=float, default=175.0)
    parser.add_argument("--snap-timeline", help="Optional timeline.json path to snap video cuts onto beats.")
    parser.add_argument("--out-timeline", help="Destination path for snapped timeline.json (defaults to --snap-timeline).")
    parser.add_argument("--target", choices=("downbeats", "beats"), default="downbeats")
    parser.add_argument("--max-shift", type=float, default=0.35, help="Max boundary shift (s) when snapping cuts.")
    parser.add_argument("--lead-frames", type=int, default=1, help="Visual lead frames before beat (default 1).")
    parser.add_argument("--apply-hook-start", action="store_true", help="Set audio.bgm[0].in to detected hook_start_s.")
    args = parser.parse_args(argv)

    beats_data = analyze_bgm_beats(args.audio, min_bpm=args.min_bpm, max_bpm=args.max_bpm)
    if args.snap_timeline:
        tl_path = Path(args.snap_timeline).resolve()
        snapped, adj = snap_timeline_to_beats(
            load_json(tl_path), beats_data, base_dir=tl_path.parent,
            max_shift_s=args.max_shift, lead_frames=args.lead_frames,
            target=args.target, apply_hook_start=args.apply_hook_start,
        )
        save_json(args.out_timeline or tl_path, snapped)
        beats_data["snap_adjustments"] = adj

    if args.out:
        save_json(args.out, beats_data)
    else:
        sys.stdout.write(json.dumps(beats_data, ensure_ascii=False, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
