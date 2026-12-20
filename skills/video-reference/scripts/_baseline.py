"""Reference layout detection, soft recap_hints synthesis, and multi-video style baseline aggregation.

Pure Python 3.10+ stdlib + ffmpeg only; never touches remote endpoints or sibling skills.
"""
from __future__ import annotations

import re
import subprocess
from collections import Counter
from pathlib import Path
from typing import Any, Sequence

__all__ = [
    "aggregate_reference_metrics",
    "build_recap_hints",
    "classify_aspect",
    "probe_layout",
]

_CROP_RE = re.compile(r"crop=(\d+):(\d+):(\d+):(\d+)")
_KNOWN_ASPECTS = (
    ("9:16", 9 / 16), ("3:4", 3 / 4), ("4:5", 4 / 5), ("1:1", 1.0),
    ("4:3", 4 / 3), ("16:9", 16 / 9), ("21:9", 21 / 9),
)


def _median(vals: Sequence[float]) -> float | None:
    arr = sorted(float(v) for v in vals if v is not None)
    if not arr:
        return None
    mid = len(arr) // 2
    return round(arr[mid] if len(arr) % 2 else (arr[mid - 1] + arr[mid]) / 2.0, 3)


def _range_pair(vals: Sequence[float]) -> list[float] | None:
    arr = sorted(float(v) for v in vals if v is not None)
    return [round(arr[0], 3), round(arr[-1], 3)] if arr else None


def classify_aspect(width: int, height: int) -> dict[str, Any]:
    """Classify pixel dimensions into nearest canonical aspect ratio and orientation."""
    if width <= 0 or height <= 0:
        return {"label": "unknown", "ratio": None, "orientation": "unknown"}
    ratio = width / height
    label, nearest = min(_KNOWN_ASPECTS, key=lambda kv: abs(kv[1] - ratio))
    if abs(nearest - ratio) > 0.08:
        label = f"{width}x{height}"
    orient = "portrait" if ratio < 0.92 else ("landscape" if ratio > 1.08 else "square")
    return {"label": label, "ratio": round(ratio, 4), "orientation": orient}


def probe_layout(video: str | Path, width: int, height: int, duration: float) -> dict[str, Any]:
    """Detect aspect class, top/bottom letterbox bars, and suggested canvas/safe_y."""
    aspect = classify_aspect(width, height)
    top_r, bot_r = 0.0, 0.0
    if width > 0 and height > 0 and duration > 0.2:
        ts = [round(duration * f, 2) for f in (0.18, 0.5, 0.82)]
        tops, bots = [], []
        for t in ts:
            res = subprocess.run(
                ["ffmpeg", "-hide_banner", "-v", "info", "-ss", str(t), "-i", str(video),
                 "-frames:v", "2", "-vf", "cropdetect=24:2:0", "-f", "null", "-"],
                capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
            )
            matches = _CROP_RE.findall(res.stderr or "")
            if matches:
                _cw, ch, _cx, cy = (int(v) for v in matches[-1])
                if 0 < ch <= height:
                    tops.append(max(0.0, cy / height))
                    bots.append(max(0.0, (height - (cy + ch)) / height))
        if tops:
            top_r = round(min(tops), 3)
            bot_r = round(min(bots), 3)

    has_bars = (top_r >= 0.05) or (bot_r >= 0.05)
    framing = "letterboxed_bars" if has_bars else "full_bleed"
    if aspect["label"] == "3:4":
        canvas, safe_y = {"width": 1080, "height": 1440, "fit": "cover"}, [0.74, 0.88]
    elif aspect["orientation"] == "portrait":
        canvas, safe_y = {"width": 1080, "height": 1920, "fit": "contain" if has_bars else "cover"}, [0.76, 0.89]
    elif aspect["orientation"] == "square":
        canvas, safe_y = {"width": 1080, "height": 1080, "fit": "cover"}, [0.76, 0.88]
    else:
        canvas, safe_y = {"width": 1920, "height": 1080, "fit": "contain"}, [0.80, 0.92]

    return {
        "aspect": aspect,
        "framing_style": framing,
        "letterbox_bars": {"top_ratio": top_r, "bottom_ratio": bot_r, "has_bars": has_bars},
        "suggested_canvas": canvas,
        "suggested_safe_y": safe_y,
    }


def build_recap_hints(
    *,
    duration_s: float,
    layout: dict[str, Any],
    craft_signals: dict[str, Any],
    shots: dict[str, Any],
    audio: dict[str, Any],
) -> dict[str, Any]:
    """Translate raw reference metrics into soft starting parameters for downstream editing."""
    aligned = list(craft_signals.get("format_alignment_hints") or ())
    playbook = aligned[0] if aligned else "commentary-short"
    speech = (craft_signals.get("pacing_profile") or {}).get("speech_density") or {}
    opening = craft_signals.get("opening_3s") or {}
    ending = craft_signals.get("ending_3s") or {}
    med_gap = speech.get("median_gap_s")
    cps = speech.get("chars_per_sec")

    max_gap = round(min(0.45, max(0.18, float(med_gap) + 0.06)), 2) if isinstance(med_gap, (int, float)) else (
        0.26 if playbook in {"dialogue-fastcut", "commentary-short"} else None
    )
    tts_speed = None
    if playbook in {"commentary-short", "long-form-recap"}:
        if isinstance(cps, (int, float)) and cps >= 5.2:
            tts_speed = 1.1
        elif isinstance(cps, (int, float)) and cps >= 4.4:
            tts_speed = 1.05
        else:
            tts_speed = 1.0
    tail_s = float(ending.get("tail_silence_s") or 0.0)
    tail_fade = 0.6 if tail_s >= 0.4 else 0.4

    return {
        "recommended_playbook": playbook,
        "target_duration_s": [round(duration_s * 0.85, 1), round(duration_s * 1.15, 1)] if duration_s > 0 else None,
        "suggested_canvas": dict(layout.get("suggested_canvas") or {}),
        "suggested_safe_y": list(layout.get("suggested_safe_y") or [0.74, 0.88]),
        "suggested_hook_cuts_3s": opening.get("cuts_in_3s"),
        "suggested_max_gap_s": max_gap,
        "suggested_tts_speed": tts_speed,
        "suggested_tail_fade_s": tail_fade,
        "reference_median_shot_s": shots.get("median_s"),
        "reference_cuts_per_min": shots.get("cuts_per_min"),
        "reference_lra_lu": ((audio.get("loudness") or {}).get("lra_lu")),
        "note": "Soft starting hints derived from reference measurements; adapt to your footage, never enforce as hard gates.",
    }


def aggregate_reference_metrics(items: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate 2+ single-video reference_metrics payloads into one stable multi-video style baseline."""
    if not items:
        raise ValueError("At least one reference_metrics payload is required")
    if len(items) == 1:
        return dict(items[0])

    durs = [float((it.get("source") or {}).get("duration_s") or 0.0) for it in items]
    med_shots = [(it.get("shots") or {}).get("median_s") for it in items]
    cpms = [(it.get("shots") or {}).get("cuts_per_min") for it in items]
    under1 = [(it.get("shots") or {}).get("share_under_1s") for it in items]
    over8 = [(it.get("shots") or {}).get("share_over_8s") for it in items]
    hook_cuts = [((it.get("craft_signals") or {}).get("opening_3s") or {}).get("cuts_in_3s") for it in items]
    tail_sil = [((it.get("craft_signals") or {}).get("ending_3s") or {}).get("tail_silence_s") for it in items]
    lufs = [((it.get("audio") or {}).get("loudness") or {}).get("integrated_lufs") for it in items]
    lras = [((it.get("audio") or {}).get("loudness") or {}).get("lra_lu") for it in items]
    act_aud = [(it.get("audio") or {}).get("active_audio_share") for it in items]
    cps_vals = [(((it.get("craft_signals") or {}).get("pacing_profile") or {}).get("speech_density") or {}).get("chars_per_sec") for it in items]
    gap_vals = [(((it.get("craft_signals") or {}).get("pacing_profile") or {}).get("speech_density") or {}).get("median_gap_s") for it in items]

    playbooks = Counter(
        ((it.get("recap_hints") or {}).get("recommended_playbook")
         or ((it.get("craft_signals") or {}).get("format_alignment_hints") or ["commentary-short"])[0])
        for it in items
    )
    top_playbooks = [k for k, _ in playbooks.most_common()]
    aspect_counts = Counter(((it.get("layout") or {}).get("aspect") or {}).get("label", "unknown") for it in items)
    top_aspect = aspect_counts.most_common(1)[0][0]
    rep_layout = next(
        (it.get("layout") for it in items if ((it.get("layout") or {}).get("aspect") or {}).get("label") == top_aspect),
        items[0].get("layout") or {},
    )

    med_dur = _median(durs) or 0.0
    speech = None
    if any(v is not None for v in cps_vals) or any(v is not None for v in gap_vals):
        speech = {
            "chars_per_sec": _median([v for v in cps_vals if v is not None]),
            "median_gap_s": _median([v for v in gap_vals if v is not None]),
        }
    shots_agg = {
        "median_s": _median([v for v in med_shots if v is not None]),
        "cuts_per_min": _median([v for v in cpms if v is not None]),
        "share_under_1s": _median([v for v in under1 if v is not None]),
        "share_over_8s": _median([v for v in over8 if v is not None]),
    }
    audio_agg = {
        "loudness": {
            "integrated_lufs": _median([v for v in lufs if v is not None]),
            "lra_lu": _median([v for v in lras if v is not None]),
        },
        "active_audio_share": _median([v for v in act_aud if v is not None]),
    }
    craft_agg = {
        "opening_3s": {"cuts_in_3s": int(round(_median([v for v in hook_cuts if v is not None]) or 0))},
        "ending_3s": {"tail_silence_s": _median([v for v in tail_sil if v is not None]) or 0.0},
        "pacing_profile": {"speech_density": speech, "share_under_1s": shots_agg["share_under_1s"], "share_over_8s": shots_agg["share_over_8s"]},
        "audio_rhythm": {"active_audio_share": audio_agg["active_audio_share"], "lra_lu": audio_agg["loudness"]["lra_lu"]},
        "format_alignment_hints": top_playbooks,
    }
    hints = build_recap_hints(duration_s=med_dur, layout=rep_layout, craft_signals=craft_agg, shots=shots_agg, audio=audio_agg)

    refs = []
    hook_sheets = []
    for it in items:
        src = it.get("source") or {}
        hs = (it.get("hook_strip") or {}).get("path")
        if hs:
            hook_sheets.append(hs)
        refs.append({
            "path": src.get("path"),
            "duration_s": src.get("duration_s"),
            "aspect": ((it.get("layout") or {}).get("aspect") or {}).get("label"),
            "cuts_per_min": (it.get("shots") or {}).get("cuts_per_min"),
            "median_shot_s": (it.get("shots") or {}).get("median_s"),
            "lufs_i": ((it.get("audio") or {}).get("loudness") or {}).get("integrated_lufs"),
            "hook_strip": hs,
            "contact_sheet": (it.get("contact_sheet") or {}).get("path"),
        })

    return {
        "schema_version": 2,
        "mode": "multi_reference_baseline",
        "reference_count": len(items),
        "source": {"duration_s": med_dur, "width": (rep_layout.get("suggested_canvas") or {}).get("width"), "height": (rep_layout.get("suggested_canvas") or {}).get("height")},
        "layout": rep_layout,
        "craft_signals": craft_agg,
        "shots": shots_agg,
        "audio": audio_agg,
        "recap_hints": hints,
        "ranges": {
            "duration_s": _range_pair(durs),
            "median_shot_s": _range_pair([v for v in med_shots if v is not None]),
            "cuts_per_min": _range_pair([v for v in cpms if v is not None]),
            "hook_cuts_3s": _range_pair([v for v in hook_cuts if v is not None]),
            "lra_lu": _range_pair([v for v in lras if v is not None]),
        },
        "hook_sheets": hook_sheets,
        "references": refs,
    }
