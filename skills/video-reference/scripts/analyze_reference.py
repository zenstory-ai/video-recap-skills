#!/usr/bin/env python3
"""Atomic reference-video analyzer: craft signals, shot rhythm, loudness/audio density, and contact sheet.

Stdlib + ffmpeg/ffprobe only. Runs 100% locally with zero remote calls.
"""
from __future__ import annotations

import argparse
import bisect
import json
import math
import os
import re
import subprocess
from pathlib import Path

from _baseline import aggregate_reference_metrics, build_recap_hints, probe_layout

__all__ = [
    "aggregate_reference_metrics", "analyze_reference", "analyze_reference_batch", "build_craft_signals",
    "detect_cuts", "main", "parse_ebur128", "parse_scdet", "parse_silences", "parse_srt_cues",
    "probe_video", "render_contact_sheet", "render_hook_strip", "shot_stats",
]

DEFAULT_HARD_SCORE, DEFAULT_SOFT_SCORE = 10.0, 4.0
ISOLATION_RATIO, ISOLATION_WINDOW_S, SCORE_FLOOR = 2.0, 0.3, 2.0
EDGE_S, CURVE_WINDOW_S, SILENT_LUFS = 0.05, 10.0, -70.0

_SCDET_RE = re.compile(
    r"lavfi\.scd\.score\s*[:=]\s*(-?\d+(?:\.\d+)?)\s*,?\s*lavfi\.scd\.time\s*[:=]\s*(-?\d+(?:\.\d+)?)"
)
_EBU_FRAME_RE = re.compile(r"\bt:\s*(\d+(?:\.\d+)?)\s.*?\bS:\s*(-?\d+(?:\.\d+)?|-?inf|nan)")
_SUMMARY_I_RE = re.compile(r"\bI:\s*(-?\d+(?:\.\d+)?)\s*LUFS")
_SUMMARY_LRA_RE = re.compile(r"\bLRA:\s*(-?\d+(?:\.\d+)?)\s*LU\b")
_SUMMARY_PEAK_RE = re.compile(r"True peak:\s*\n\s*Peak:\s*(-?\d+(?:\.\d+)?|-inf)")
_SILENCE_START_RE = re.compile(r"silence_start:\s*(-?\d+(?:\.\d+)?)")
_SILENCE_END_RE = re.compile(r"silence_end:\s*(-?\d+(?:\.\d+)?)")
_SRT_TIME_RE = re.compile(
    r"(?:(\d+):)?(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*(?:(\d+):)?(\d{2}):(\d{2})[,.](\d{3})"
)


def _number(text: str) -> float | None:
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def _run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(item) for item in cmd],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
    )


def _parse_fps(raw: str | None) -> float | None:
    if not raw or raw in {"0/0", "0"}:
        return None
    if "/" in raw:
        num_s, _, den_s = raw.partition("/")
        num, den = _number(num_s), _number(den_s)
        return round(num / den, 4) if num and den and den > 0 else None
    return _number(raw)


def probe_video(video: str | Path) -> dict:
    """Return geometry, frame rate, duration, and audio presence via ffprobe."""
    path = Path(video)
    if not path.is_file():
        raise FileNotFoundError(f"Video not found: {path}")
    result = _run([
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration:stream=codec_type,width,height,avg_frame_rate,r_frame_rate",
        "-of", "json", str(path),
    ])
    if result.returncode != 0:
        raise RuntimeError(f"ffprobe failed: {result.stderr.strip()[-400:]}")
    data = json.loads(result.stdout or "{}")
    streams = data.get("streams") or []
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    if v_stream is None:
        raise RuntimeError(f"No video stream found in {path}")
    duration = _number(str((data.get("format") or {}).get("duration", ""))) or 0.0
    fps = _parse_fps(v_stream.get("avg_frame_rate")) or _parse_fps(v_stream.get("r_frame_rate"))
    return {
        "path": str(path), "bytes": path.stat().st_size, "duration_s": round(duration, 3),
        "width": int(v_stream.get("width") or 0), "height": int(v_stream.get("height") or 0),
        "fps": fps, "has_audio": any(s.get("codec_type") == "audio" for s in streams),
    }


def parse_scdet(stderr: str, duration: float | None = None) -> list[list[float]]:
    """Extract sorted [time_s, score] pairs from ffmpeg scdet stderr."""
    scores: dict[float, float] = {}
    for match in _SCDET_RE.finditer(stderr or ""):
        score, t = float(match.group(1)), round(float(match.group(2)), 3)
        if t <= EDGE_S or (duration is not None and t >= duration - EDGE_S):
            continue
        scores[t] = max(score, scores.get(t, score))
    return [[t, round(scores[t], 3)] for t in sorted(scores)]


def _side_peaks(series: list[list[float]], times: list[float], idx: int, adjacent: float) -> float:
    t = series[idx][0]
    lo = bisect.bisect_left(times, t - ISOLATION_WINDOW_S - 1e-9)
    hi = bisect.bisect_right(times, t + ISOLATION_WINDOW_S + 1e-9)
    before = max((v for u, v in series[lo:idx] if t - u > adjacent), default=0.0)
    after = max((v for u, v in series[idx + 1:hi] if u - t > adjacent), default=0.0)
    return max(before, after)


def detect_cuts(
    scores: list[list[float]], fps: float | None, *,
    hard: float = DEFAULT_HARD_SCORE, soft: float = DEFAULT_SOFT_SCORE,
) -> tuple[list[float], list[list[float]]]:
    """Return (cut_times_s, review_windows) using hard + isolated-soft scdet thresholds."""
    adjacent = 1.5 / fps if fps else 0.06
    times = [t for t, _ in scores]
    cuts: list[tuple[float, float]] = []
    suppressed: list[float] = []
    for idx, (t, score) in enumerate(scores):
        if score < soft:
            continue
        if score < hard and score < ISOLATION_RATIO * _side_peaks(scores, times, idx, adjacent):
            suppressed.append(t)
            continue
        if cuts and t - cuts[-1][0] <= adjacent:
            if score > cuts[-1][1]:
                cuts[-1] = (t, score)
            continue
        cuts.append((t, score))
    cut_times = [t for t, _ in cuts]
    windows: list[list[float]] = []
    for t in sorted(set(suppressed)):
        if any(abs(t - c) <= adjacent for c in cut_times):
            continue
        if windows and t - windows[-1][1] <= 0.5:
            windows[-1][1] = t
        else:
            windows.append([t, t])
    return cut_times, [[round(max(0.0, a - 0.2), 2), round(b + 0.2, 2)] for a, b in windows]


def _percentile(sorted_vals: list[float], q: float) -> float | None:
    if not sorted_vals:
        return None
    pos = (len(sorted_vals) - 1) * q
    lo = math.floor(pos)
    hi = min(lo + 1, len(sorted_vals) - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo)


def shot_stats(cuts: list[float], duration: float) -> dict:
    """Compute shot-length percentiles and 10-second cut density curve."""
    bounds = [0.0, *[c for c in cuts if 0.0 < c < duration], duration]
    lengths = sorted(b - a for a, b in zip(bounds, bounds[1:]) if b > a)
    count = len(lengths)
    minutes = duration / 60.0 if duration > 0 else 0.0
    win_count = max(1, math.ceil(duration / CURVE_WINDOW_S)) if duration > 0 else 1
    curve = [0] * win_count
    for cut in cuts:
        if 0.0 <= cut < duration:
            curve[min(win_count - 1, int(cut // CURVE_WINDOW_S))] += 1
    curve_cpm = [
        round(c * 60.0 / max(1.0, min(CURVE_WINDOW_S, max(0.0, duration - i * CURVE_WINDOW_S))), 1)
        for i, c in enumerate(curve)
    ]
    return {
        "cuts": list(cuts), "shot_count": count,
        "mean_s": round(sum(lengths) / count, 3) if count else None,
        "median_s": round(_percentile(lengths, 0.5), 3) if count else None,
        "p10_s": round(_percentile(lengths, 0.1), 3) if count else None,
        "p90_s": round(_percentile(lengths, 0.9), 3) if count else None,
        "share_under_1s": round(sum(1 for x in lengths if x < 1.0) / count, 3) if count else None,
        "share_over_8s": round(sum(1 for x in lengths if x > 8.0) / count, 3) if count else None,
        "cuts_per_min": round(len(cuts) / minutes, 2) if minutes > 0 else None,
        "density_curve_10s_cpm": curve_cpm,
    }


def parse_ebur128(stderr: str, duration: float) -> dict | None:
    """Parse integrated LUFS, LRA, true peak dBTP, and 1-second short-term LUFS series."""
    head, marker, summary = (stderr or "").rpartition("Summary:")
    if not marker:
        return None
    seconds = max(1, math.ceil(duration))
    series: list[float | None] = [None] * seconds
    for match in _EBU_FRAME_RE.finditer(head):
        bucket, val = int(float(match.group(1))), _number(match.group(2))
        if 0 <= bucket < seconds:
            series[bucket] = None if val is None or val < SILENT_LUFS else round(val, 1)

    def pick(pattern: re.Pattern[str]) -> float | None:
        m = pattern.search(summary)
        return None if m is None else _number(m.group(1))

    return {
        "integrated_lufs": pick(_SUMMARY_I_RE), "lra_lu": pick(_SUMMARY_LRA_RE),
        "true_peak_dbtp": pick(_SUMMARY_PEAK_RE), "short_term_1s": series,
    }


def parse_silences(stderr: str, duration: float) -> list[list[float]]:
    """Parse silencedetect start/end spans from ffmpeg stderr."""
    spans: list[list[float]] = []
    pending: float | None = None
    for line in (stderr or "").splitlines():
        if m := _SILENCE_START_RE.search(line):
            pending = _number(m.group(1))
        elif (m := _SILENCE_END_RE.search(line)) and pending is not None:
            end = _number(m.group(1))
            if end is not None and end > pending:
                spans.append([round(max(0.0, pending), 3), round(min(duration, end), 3)])
            pending = None
    if pending is not None and duration > pending:
        spans.append([round(max(0.0, pending), 3), round(duration, 3)])
    return spans


def parse_srt_cues(srt_path: str | Path) -> list[dict]:
    """Parse local SRT/VTT cues to estimate dialogue/narration density and gap tightening."""
    text = Path(srt_path).read_text(encoding="utf-8", errors="replace").lstrip("\ufeff")
    cues: list[dict] = []
    for block in re.split(r"\r?\n\s*\r?\n", text.strip()):
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        t_idx = next((i for i, ln in enumerate(lines) if "-->" in ln), None)
        if t_idx is None:
            continue
        m = _SRT_TIME_RE.search(lines[t_idx])
        if not m:
            continue
        h1, m1, s1, ms1, h2, m2, s2, ms2 = (int(v or 0) for v in m.groups())
        start = h1 * 3600 + m1 * 60 + s1 + ms1 / 1000.0
        end = h2 * 3600 + m2 * 60 + s2 + ms2 / 1000.0
        body = " ".join(lines[t_idx + 1:]).strip()
        if body and end > start:
            cues.append({"start": round(start, 3), "end": round(end, 3), "text": body})
    return cues


def build_craft_signals(
    *,
    duration_s: float,
    shots: dict,
    loudness: dict | None,
    silences: list[list[float]],
    active_audio_share: float | None,
    cues: list[dict] | None = None,
    source_duration_s: float | None = None,
) -> dict:
    """Summarize hook structure, information density, pause trimming, audio surges, and format alignment."""
    cuts = list(shots.get("cuts") or [])
    opening_cuts = [c for c in cuts if c <= 3.0]
    ending_cuts = [c for c in cuts if c >= max(0.0, duration_s - 3.0)]
    st_series = list((loudness or {}).get("short_term_1s") or [])
    opening_lufs = st_series[:3]
    tail_silence = round(sum(max(0.0, b - max(a, duration_s - 3.0)) for a, b in silences if b >= duration_s - 3.0), 3)
    energy_rises = [
        i for i in range(1, len(st_series))
        if st_series[i] is not None and st_series[i - 1] is not None and (st_series[i] - st_series[i - 1]) >= 3.0
    ]

    speech_density = None
    if cues:
        ordered = sorted(cues, key=lambda c: c["start"])
        gaps = sorted(max(0.0, b["start"] - a["end"]) for a, b in zip(ordered, ordered[1:]))
        total_chars = sum(len(re.sub(r"\s+", "", c["text"])) for c in ordered)
        speech_density = {
            "line_count": len(ordered),
            "lines_per_min": round(len(ordered) * 60.0 / duration_s, 1) if duration_s > 0 else None,
            "chars_per_sec": round(total_chars / duration_s, 2) if duration_s > 0 else None,
            "median_gap_s": round(_percentile(gaps, 0.5), 3) if gaps else None,
            "p90_gap_s": round(_percentile(gaps, 0.9), 3) if gaps else None,
            "gaps_over_1s": sum(1 for g in gaps if g > 1.0),
        }

    compression = round(source_duration_s / duration_s, 2) if (source_duration_s and duration_s > 0) else None
    if duration_s >= 420:
        aligned = ["long-form-recap"]
    elif duration_s <= 65 and not cues and (shots.get("cuts_per_min") or 0) >= 24:
        aligned = ["montage-short", "dialogue-fastcut"]
    elif duration_s <= 95:
        aligned = ["dialogue-fastcut", "commentary-short", "montage-short"]
    else:
        aligned = ["commentary-short", "long-form-recap"]

    return {
        "opening_3s": {
            "cuts_in_3s": len(opening_cuts),
            "first_cut_s": opening_cuts[0] if opening_cuts else (cuts[0] if cuts else None),
            "short_term_lufs_1s": opening_lufs,
        },
        "ending_3s": {"cuts_in_3s": len(ending_cuts), "tail_silence_s": tail_silence},
        "pacing_profile": {
            "source_compression_ratio": compression,
            "speech_density": speech_density,
            "share_under_1s": shots.get("share_under_1s"),
            "share_over_8s": shots.get("share_over_8s"),
        },
        "audio_rhythm": {
            "active_audio_share": active_audio_share,
            "silence_count": len(silences),
            "max_silence_s": round(max((b - a for a, b in silences), default=0.0), 3),
            "lra_lu": (loudness or {}).get("lra_lu"),
            "energy_rise_points_s": energy_rises[:20],
        },
        "format_alignment_hints": aligned,
    }


def render_contact_sheet(
    video: str | Path, out_path: str | Path, *,
    duration: float, cols: int = 4, rows: int = 4, cell_width: int = 320,
) -> dict:
    """Render an evenly sampled CxR contact sheet JPG and return its tile timestamps."""
    count = max(1, cols * rows)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    step = duration / count if duration > 0 else 1.0
    times = [round(min(max(0.0, (i + 0.5) * step), max(0.0, duration - 0.05)), 2) for i in range(count)]
    vf = f"fps={count / max(duration, 0.5):.6f},scale={cell_width}:-2,tile={cols}x{rows}"
    result = _run([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(video), "-vf", vf, "-frames:v", "1", str(out),
    ])
    if result.returncode != 0 or not out.is_file():
        raise RuntimeError(f"Contact sheet render failed: {result.stderr.strip()[-400:]}")
    return {"path": str(out), "grid": f"{cols}x{rows}", "tile_times_s": times}


def render_hook_strip(
    video: str | Path, out_path: str | Path, *,
    duration: float, window_s: float = 3.0, frames: int = 6, cell_width: int = 240,
) -> dict:
    """Render a 6-frame strip across the opening 3 seconds so hook cuts and text overlays are legible."""
    span = max(0.3, min(float(window_s), float(duration or window_s)))
    count = max(2, int(frames))
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    times = [round(min(max(0.0, (i + 0.5) * span / count), max(0.0, duration - 0.04)), 2) for i in range(count)]
    vf = f"trim=0:{span:.3f},setpts=PTS-STARTPTS,fps={count / span:.6f},scale={cell_width}:-2,tile={count}x1"
    result = _run([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(video), "-vf", vf, "-frames:v", "1", str(out),
    ])
    if result.returncode != 0 or not out.is_file():
        raise RuntimeError(f"Hook strip render failed: {result.stderr.strip()[-400:]}")
    return {"path": str(out), "window_s": round(span, 2), "frames": count, "tile_times_s": times}


def _atomic_write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        fh.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def analyze_reference(
    video: str | Path, out_dir: str | Path, *,
    hard: float = DEFAULT_HARD_SCORE, soft: float = DEFAULT_SOFT_SCORE,
    cols: int = 4, rows: int = 4, no_sheet: bool = False,
    srt: str | Path | None = None, source_duration_s: float | None = None,
) -> dict:
    """Measure craft signals, shot rhythm, loudness/audio density, and optional contact sheet."""
    if not SCORE_FLOOR * ISOLATION_RATIO <= soft <= hard:
        raise ValueError(f"Expected {SCORE_FLOOR * ISOLATION_RATIO:g} <= soft <= hard")
    source = probe_video(video)
    cmd = ["ffmpeg", "-hide_banner", "-nostats", "-i", str(video),
           "-map", "0:v:0", "-vf", f"scale=320:-2,scdet=threshold={SCORE_FLOOR:g}"]
    if source["has_audio"]:
        cmd += ["-map", "0:a:0", "-af", "ebur128=peak=true:framelog=info,silencedetect=noise=-42dB:d=0.4"]
    result = _run(cmd + ["-f", "null", "-"])
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg analysis failed: {result.stderr.strip()[-600:]}")

    duration = source["duration_s"]
    cuts, review_windows = detect_cuts(parse_scdet(result.stderr, duration), source["fps"], hard=hard, soft=soft)
    loudness = parse_ebur128(result.stderr, duration) if source["has_audio"] else None
    silences = parse_silences(result.stderr, duration) if source["has_audio"] else []
    silent_total = sum(b - a for a, b in silences)
    active_share = round(max(0.0, 1.0 - silent_total / duration), 3) if source["has_audio"] and duration > 0 else None
    shots = {**shot_stats(cuts, duration), "review_windows": review_windows}
    cues = parse_srt_cues(srt) if srt else None
    craft_signals = build_craft_signals(
        duration_s=duration, shots=shots, loudness=loudness, silences=silences,
        active_audio_share=active_share, cues=cues, source_duration_s=source_duration_s,
    )

    layout = probe_layout(video, source["width"], source["height"], duration)
    out_root = Path(out_dir).resolve()  # sheet paths are read later from other directories
    sheet = None if no_sheet else render_contact_sheet(
        video, out_root / "contact_sheet.jpg", duration=duration, cols=cols, rows=rows,
    )
    hook_strip = None if no_sheet else render_hook_strip(
        video, out_root / "hook_3s.jpg", duration=duration,
    )
    audio_block = {"loudness": loudness, "silences": silences, "active_audio_share": active_share}
    recap_hints = build_recap_hints(
        duration_s=duration, layout=layout, craft_signals=craft_signals, shots=shots, audio=audio_block,
    )
    payload = {
        "schema_version": 2, "mode": "single_reference", "reference_count": 1, "source": source,
        "layout": layout,
        "craft_signals": craft_signals,
        "shots": shots,
        "audio": audio_block,
        "recap_hints": recap_hints,
        "hook_strip": hook_strip,
        "contact_sheet": sheet,
    }
    _atomic_write_json(out_root / "reference_metrics.json", payload)
    return payload


def analyze_reference_batch(
    videos: list[str | Path], out_dir: str | Path, *,
    hard: float = DEFAULT_HARD_SCORE, soft: float = DEFAULT_SOFT_SCORE,
    cols: int = 4, rows: int = 4, no_sheet: bool = False,
    srts: list[str | Path] | None = None, source_duration_s: float | None = None,
) -> dict:
    """Analyze 1 reference video directly, or 2+ videos into per-ref folders + a merged style baseline."""
    if len(videos) == 1:
        srt = srts[0] if srts else None
        return analyze_reference(
            videos[0], out_dir, hard=hard, soft=soft, cols=cols, rows=rows,
            no_sheet=no_sheet, srt=srt, source_duration_s=source_duration_s,
        )
    out_root = Path(out_dir)
    items = []
    for idx, vid in enumerate(videos, start=1):
        srt = srts[idx - 1] if srts and idx - 1 < len(srts) else None
        items.append(analyze_reference(
            vid, out_root / "refs" / f"ref_{idx:02d}",
            hard=hard, soft=soft, cols=cols, rows=rows, no_sheet=no_sheet,
            srt=srt, source_duration_s=source_duration_s,
        ))
    merged = aggregate_reference_metrics(items)
    _atomic_write_json(out_root / "reference_metrics.json", merged)
    return merged


def _parse_grid(raw: str) -> tuple[int, int]:
    match = re.fullmatch(r"(\d+)x(\d+)", raw.strip().lower())
    if not match or int(match.group(1)) < 1 or int(match.group(2)) < 1:
        raise argparse.ArgumentTypeError("Grid must look like CxR with positive integers (e.g. 4x4)")
    return int(match.group(1)), int(match.group(2))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Analyze 1+ finished reference videos locally into craft signals & style baseline.")
    parser.add_argument("videos", nargs="*", help="One or more finished reference video paths.")
    parser.add_argument("--aggregate", nargs="+", help="Aggregate existing reference_metrics.json files into a style baseline without re-running ffmpeg.")
    parser.add_argument("--out-dir", required=True, help="Output directory for metrics, hook_3s.jpg, and contact_sheet.jpg.")
    parser.add_argument("--srt", action="append", default=[], help="Optional subtitle file(s) (.srt/.vtt) aligned by order to videos.")
    parser.add_argument("--source-duration", type=float, help="Optional original source duration (s) to compute compression ratio.")
    parser.add_argument("--hard", type=float, default=DEFAULT_HARD_SCORE, help="Hard scdet threshold.")
    parser.add_argument("--soft", type=float, default=DEFAULT_SOFT_SCORE, help="Isolated soft scdet threshold.")
    parser.add_argument("--grid", type=_parse_grid, default=(4, 4), help="Contact sheet CxR grid.")
    parser.add_argument("--no-sheet", action="store_true", help="Skip contact sheet and hook strip rendering.")
    args = parser.parse_args(argv)
    cols, rows = args.grid
    if args.aggregate:
        items = [json.loads(Path(p).read_text(encoding="utf-8")) for p in args.aggregate]
        payload = aggregate_reference_metrics(items)
        _atomic_write_json(Path(args.out_dir) / "reference_metrics.json", payload)
    elif args.videos:
        payload = analyze_reference_batch(
            args.videos, args.out_dir, hard=args.hard, soft=args.soft, cols=cols, rows=rows,
            no_sheet=args.no_sheet, srts=args.srt or None, source_duration_s=args.source_duration,
        )
    else:
        parser.error("Provide at least one video path or --aggregate metrics JSON paths.")
    shots = payload["shots"]
    print(
        f"Analyzed {payload.get('reference_count', 1)} ref(s) ({payload['source']['duration_s']:.1f}s): "
        f"{shots.get('cuts_per_min')} cuts/min, median shot {shots.get('median_s')}s -> "
        f"{Path(args.out_dir) / 'reference_metrics.json'}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
