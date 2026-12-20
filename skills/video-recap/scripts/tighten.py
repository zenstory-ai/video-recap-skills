#!/usr/bin/env python3
"""Atomic dialogue fast-cut tightener & J/L-cut reaction-insert compiler with anti-jump-cut guards."""

from __future__ import annotations

import argparse
import bisect
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from _common import load_json, save_json, timeline_video_spans

__all__ = [
    "apply_reaction_inserts",
    "main",
    "tighten_dialogue_clips",
]


def _shot_index(cuts: Sequence[float], t: float) -> int:
    return bisect.bisect_right(cuts, t)


def _same_shot(cuts: Sequence[float], t1: float, t2: float) -> bool:
    return bool(cuts) and _shot_index(cuts, t1) == _shot_index(cuts, t2)


def _clone_framing(clip: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if clip.get("crop") is not None:
        out["crop"] = dict(clip["crop"])
    if clip.get("focus") is not None:
        out["focus"] = list(clip["focus"])
    return out


def tighten_dialogue_clips(
    clips: Sequence[dict[str, Any]],
    segments: Sequence[dict[str, Any]],
    *,
    cuts_by_source: dict[str, list[float]] | None = None,
    max_gap_s: float = 0.28,
    pad_in_s: float = 0.08,
    pad_out_s: float = 0.10,
    min_cut_gap_s: float = 0.35,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Remove dead inter-dialogue gaps (> max_gap_s) while preserving natural breath and locking same-camera framing."""
    ordered_segs = sorted(
        (s for s in segments if str(s.get("text") or "").strip() and float(s["end"]) > float(s["start"])),
        key=lambda s: float(s["start"]),
    )
    cuts_map = cuts_by_source or {}
    out_clips: list[dict[str, Any]] = []
    report: list[dict[str, Any]] = []

    for idx, clip in enumerate(clips):
        if str(clip.get("audio", "keep")).lower() == "mute" or abs(float(clip.get("speed") or 1.0) - 1.0) > 1e-6:
            out_clips.append(dict(clip))
            continue

        c_in, c_out = float(clip["in"]), float(clip["out"])
        inside = [s for s in ordered_segs if float(s["end"]) > c_in + 0.02 and float(s["start"]) < c_out - 0.02]
        if not inside:
            out_clips.append(dict(clip))
            continue

        # Merge dialogue cues separated by <= max_gap_s + pad_in + pad_out; cut dead gaps wider than min_cut_gap_s.
        groups: list[list[float]] = []
        for s in inside:
            sa = max(c_in, float(s["start"]) - pad_in_s)
            sb = min(c_out, float(s["end"]) + pad_out_s)
            if sb <= sa:
                continue
            if groups and sa - groups[-1][1] < max(max_gap_s, min_cut_gap_s):
                groups[-1][1] = max(groups[-1][1], sb)
            else:
                groups.append([sa, sb])

        if len(groups) <= 1 and groups:
            # Trim excess leading/trailing dead air only if longer than min_cut_gap_s.
            ga, gb = groups[0]
            new_in = ga if (ga - c_in) >= min_cut_gap_s else c_in
            new_out = gb if (c_out - gb) >= min_cut_gap_s else c_out
            trimmed = dict(clip)
            trimmed["in"], trimmed["out"] = round(new_in, 4), round(new_out, 4)
            if (new_in - c_in) > 0.05 or (c_out - new_out) > 0.05:
                report.append({
                    "clip_id": clip.get("id", f"v{idx + 1}"), "action": "trimmed_edges",
                    "saved_s": round((c_out - c_in) - (new_out - new_in), 3),
                })
            out_clips.append(trimmed)
            continue

        # Multiple tightened sub-clips: keep identical crop/focus across same-camera jump joins!
        base_id = str(clip.get("id") or f"v{idx + 1}")
        framing = _clone_framing(clip)
        if not framing:
            framing = {"focus": [0.5, 0.38]}  # explicit static lock prevents downstream per-clip framing drift
        src_cuts = cuts_map.get(str(clip["source"]), [])
        saved = (c_out - c_in) - sum(b - a for a, b in groups)
        for sub_i, (ga, gb) in enumerate(groups, start=1):
            sub = {k: v for k, v in clip.items() if k not in {"id", "in", "out", "keep_windows"}}
            sub.update({"id": f"{base_id}_{sub_i}", "in": round(ga, 4), "out": round(gb, 4), **framing})
            if sub_i > 1 and (not src_cuts or _same_shot(src_cuts, groups[sub_i - 2][1], ga)):
                sub["same_camera_join"] = True
            if clip.get("keep_windows"):
                kws = [
                    [round(max(ga, float(kw[0])), 4), round(min(gb, float(kw[1])), 4)]
                    for kw in clip["keep_windows"]
                    if min(gb, float(kw[1])) > max(ga, float(kw[0]))
                ]
                if kws:
                    sub["keep_windows"] = kws
            out_clips.append(sub)
        report.append({
            "clip_id": base_id, "action": "split_dead_gaps",
            "parts": len(groups), "saved_s": round(max(0.0, saved), 3),
        })
    return out_clips, report


def _source_spans_used(clips: Sequence[dict[str, Any]]) -> list[tuple[str, float, float]]:
    return [(str(c["source"]), float(c["in"]), float(c["out"])) for c in clips]


def _overlaps_used(used: Sequence[tuple[str, float, float]], source: str, r_in: float, r_out: float) -> bool:
    return any(s == source and min(b, r_out) - max(a, r_in) > 0.05 for s, a, b in used)


def apply_reaction_inserts(
    timeline: dict[str, Any],
    inserts: Sequence[dict[str, Any]],
    *,
    cuts_by_source: dict[str, list[float]] | None = None,
    cold_open_s: float = 3.0,
    min_dur_s: float = 1.8,
    max_dur_s: float = 3.0,
    max_inserts: int = 3,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Compile reaction/J-L cut inserts into timeline.json with compile-time guards.

    Each insert item: `{"at": timeline_s, "source": "s1", "in": src_in, "out": src_out,
    "speaker": "optional_listener", "focus": [cx, cy]}` — keeps host dialogue playing via `audio_source` + `audio_in`.
    """
    tl = json.loads(json.dumps(timeline))
    cuts_map = cuts_by_source or {}
    results: list[dict[str, Any]] = []
    applied_count = 0

    for idx, ins in enumerate(sorted(inserts, key=lambda x: float(x.get("at", 0.0)))):
        ins_id = str(ins.get("id") or f"rx{idx + 1}")
        at_s = float(ins.get("at", 0.0))
        r_src = str(ins.get("source") or "")
        r_in, r_out = float(ins.get("in", 0.0)), float(ins.get("out", 0.0))
        r_dur = round(r_out - r_in, 4)

        def _reject(reason: str) -> None:
            results.append({"id": ins_id, "status": "rejected", "reason": reason, "at": at_s})

        if applied_count >= max_inserts:
            _reject(f"exceeds max_inserts ({max_inserts}) to prevent over-cutting")
            continue
        if not (min_dur_s - 1e-4 <= r_dur <= max_dur_s + 1e-4):
            _reject(f"reaction insert duration {r_dur:.2f}s outside [{min_dur_s:.1f}, {max_dur_s:.1f}]s")
            continue
        if at_s < cold_open_s - 1e-4:
            _reject(f"cannot place reaction insert inside cold open (< {cold_open_s:.1f}s)")
            continue

        spans, _ = timeline_video_spans(tl)
        host = next((sp for sp in spans if sp["timeline_start"] <= at_s + 1e-4 and sp["timeline_end"] >= at_s + r_dur - 1e-4), None)
        if host is None:
            _reject("insert window crosses clip boundary or exceeds timeline")
            continue
        host_clip = host["clip"]
        if host["speed"] != 1.0:
            _reject("cannot insert reaction over speed-adjusted clip")
            continue
        if ins.get("speaker") and host_clip.get("speaker") and str(ins["speaker"]) == str(host_clip["speaker"]):
            _reject("same speaker reaction insert blocked (would cause jump cut)")
            continue
        if r_src == host["source"]:
            src_cuts = cuts_map.get(r_src, [])
            if _same_shot(src_cuts, host["in"] + (at_s - host["timeline_start"]), r_in):
                _reject("same-camera shot reaction insert blocked (same source shot)")
                continue
        if _overlaps_used(_source_spans_used(tl.get("video") or ()), r_src, r_in, r_out):
            _reject("source frame overlap: reaction [in, out] already used in timeline")
            continue

        # Split host clip into [before?, reaction_picture_with_host_audio, after?]
        rel_a = round(at_s - host["timeline_start"], 4)
        rel_b = round(rel_a + r_dur, 4)
        host_audio_src = str(host_clip.get("audio_source") or host_clip["source"])
        host_audio_base = float(host_clip.get("audio_in") if host_clip.get("audio_in") is not None else host_clip["in"])

        replacement: list[dict[str, Any]] = []
        if rel_a > 0.05:
            before = dict(host_clip)
            before["id"] = f"{host['id']}_a"
            before["out"] = round(host["in"] + rel_a, 4)
            replacement.append(before)

        rx_clip: dict[str, Any] = {
            "id": ins_id,
            "source": r_src,
            "in": round(r_in, 4),
            "out": round(r_out, 4),
            "audio": host_clip.get("audio", "keep"),
            "audio_gain": float(host_clip.get("audio_gain", 1.0)),
            "audio_source": host_audio_src,
            "audio_in": round(host_audio_base + rel_a, 4),
            "role": "reaction_insert",
        }
        if ins.get("focus") is not None:
            rx_clip["focus"] = list(ins["focus"])
        if ins.get("crop") is not None:
            rx_clip["crop"] = dict(ins["crop"])
        replacement.append(rx_clip)

        if (host["out"] - host["in"]) - rel_b > 0.05:
            after = dict(host_clip)
            after["id"] = f"{host['id']}_b"
            after["in"] = round(host["in"] + rel_b, 4)
            if host_clip.get("audio_in") is not None:
                after["audio_in"] = round(host_audio_base + rel_b, 4)
            replacement.append(after)

        video = list(tl["video"])
        video[host["index"]:host["index"] + 1] = replacement
        tl["video"] = video
        applied_count += 1
        results.append({"id": ins_id, "status": "applied", "at": at_s, "duration_s": r_dur, "host_clip": host["id"]})

    return tl, results


def _cuts_map_from_probe(probe_path: str | Path | None, timeline: dict[str, Any]) -> dict[str, list[float]]:
    if not probe_path:
        return {}
    data = load_json(probe_path)
    rows = data.get("sources") if isinstance(data, dict) else []
    by_name = {Path(str(r.get("path", ""))).name: list(r.get("cuts") or []) for r in rows if r.get("path")}
    out: dict[str, list[float]] = {}
    for sid, raw_p in (timeline.get("sources") or {}).items():
        name = Path(str(raw_p)).name
        if name in by_name:
            out[sid] = by_name[name]
    return out


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Tighten dialogue dead gaps & compile J/L-cut reaction inserts.")
    parser.add_argument("timeline", help="Input timeline.json path.")
    parser.add_argument("--transcript", help="Optional transcript JSON for dialogue gap tightening.")
    parser.add_argument("--probe", help="Optional probe.json for same-camera cut detection.")
    parser.add_argument("--inserts", help="Optional reaction inserts JSON list.")
    parser.add_argument("--max-gap", type=float, default=0.28, help="Max dialogue gap (s) to keep without cutting.")
    parser.add_argument("--cold-open", type=float, default=3.0, help="Cold-open guard seconds (no reaction inserts inside).")
    parser.add_argument("--out", help="Output timeline.json path (defaults to input path).")
    parser.add_argument("--report", help="Optional report JSON path.")
    args = parser.parse_args(argv)

    tl_path = Path(args.timeline).resolve()
    tl = load_json(tl_path)
    cuts_map = _cuts_map_from_probe(args.probe, tl)
    tighten_rep: list[dict[str, Any]] = []
    if args.transcript:
        raw_tr = load_json(args.transcript)
        segs = list(raw_tr.get("segments") or []) if isinstance(raw_tr, dict) else list(raw_tr or [])
        tl["video"], tighten_rep = tighten_dialogue_clips(
            tl.get("video") or (), segs, cuts_by_source=cuts_map, max_gap_s=args.max_gap,
        )

    insert_rep: list[dict[str, Any]] = []
    if args.inserts:
        ins_data = load_json(args.inserts)
        ins_list = ins_data.get("inserts", ins_data) if isinstance(ins_data, dict) else ins_data
        tl, insert_rep = apply_reaction_inserts(
            tl, ins_list, cuts_by_source=cuts_map, cold_open_s=args.cold_open,
        )

    save_json(args.out or tl_path, tl)
    payload = {"timeline": str(args.out or tl_path), "tighten": tighten_rep, "inserts": insert_rep}
    if args.report:
        save_json(args.report, payload)
    else:
        sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
