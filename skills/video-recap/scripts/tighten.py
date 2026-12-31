#!/usr/bin/env python3
"""Atomic dialogue fast-cut tightener & J/L-cut reaction-insert compiler with anti-jump-cut guards."""

from __future__ import annotations

import argparse
import bisect
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from _audio import pcm_rms_20ms
from _common import load_json, resolve_source, save_json, slice_pan, timeline_video_spans

__all__ = [
    "apply_reaction_inserts",
    "main",
    "tighten_dialogue_clips",
    "tighten_timeline",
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


def _snap_to_acoustic_valley(
    media_path: Path | None,
    target_t: float,
    lo_bound: float,
    hi_bound: float,
    window_s: float = 0.18,
) -> float:
    """Snap a dialogue cut boundary within +/- window_s to the lowest local 20ms RMS valley."""
    if media_path is None or not media_path.is_file():
        return target_t
    lo = max(lo_bound, target_t - window_s)
    hi = min(hi_bound, target_t + window_s)
    if hi - lo < 0.04:
        return target_t
    rms = pcm_rms_20ms(media_path, lo, hi)
    if not rms:
        return target_t
    best_i = min(range(len(rms)), key=lambda i: rms[i])
    return round(lo + (best_i + 0.5) * 0.02, 4)


def _remap_time(t: float, seg_map: Sequence[tuple[float, float, float, float]]) -> float:
    if not seg_map:
        return t
    for oa, ob, na, nb in seg_map:
        if t <= ob + 1e-6:
            if t <= oa:
                return round(na, 4)
            ratio = (t - oa) / max(1e-6, ob - oa)
            return round(na + ratio * (nb - na), 4)
    return round(seg_map[-1][3] + max(0.0, t - seg_map[-1][1]), 4)


def tighten_dialogue_clips(
    clips: Sequence[dict[str, Any]],
    segments: Sequence[dict[str, Any]] = (),
    *,
    segments_by_source: dict[str, Sequence[dict[str, Any]]] | None = None,
    cuts_by_source: dict[str, list[float]] | None = None,
    source_paths: dict[str, Path] | None = None,
    max_gap_s: float = 0.28,
    pad_in_s: float = 0.08,
    pad_out_s: float = 0.10,
    min_cut_gap_s: float = 0.35,
    valley_window_s: float = 0.18,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Remove dead inter-dialogue gaps with per-source transcripts, acoustic valley snapping, and static camera locks."""
    def _clean_segs(raw: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
        return sorted(
            (s for s in raw if str(s.get("text") or "").strip() and float(s["end"]) > float(s["start"])),
            key=lambda s: float(s["start"]),
        )

    default_segs = _clean_segs(segments)
    segs_map = {sid: _clean_segs(raw) for sid, raw in (segments_by_source or {}).items()}
    cuts_map = cuts_by_source or {}
    paths_map = source_paths or {}
    out_clips: list[dict[str, Any]] = []
    report: list[dict[str, Any]] = []

    for idx, clip in enumerate(clips):
        if bool(clip.get("locked")) or str(clip.get("audio", "keep")).lower() == "mute" or abs(float(clip.get("speed") or 1.0) - 1.0) > 1e-6:
            out_clips.append(dict(clip))
            continue

        sref = str(clip["source"])
        ordered_segs = segs_map.get(sref, default_segs if not segs_map else [])
        c_in, c_out = float(clip["in"]), float(clip["out"])
        inside = [s for s in ordered_segs if float(s["end"]) > c_in + 0.02 and float(s["start"]) < c_out - 0.02]
        if not inside:
            out_clips.append(dict(clip))
            continue

        # Merge dialogue cues separated by <= max_gap_s + pad_in + pad_out; cut dead gaps wider than min_cut_gap_s.
        groups: list[list[float]] = []
        group_core: list[list[float]] = []
        for s in inside:
            core_a, core_b = max(c_in, float(s["start"])), min(c_out, float(s["end"]))
            sa, sb = max(c_in, core_a - pad_in_s), min(c_out, core_b + pad_out_s)
            if sb <= sa:
                continue
            if groups and sa - groups[-1][1] < max(max_gap_s, min_cut_gap_s):
                groups[-1][1] = max(groups[-1][1], sb)
                group_core[-1][1] = max(group_core[-1][1], core_b)
            else:
                groups.append([sa, sb])
                group_core.append([core_a, core_b])

        media_p = paths_map.get(sref)
        if media_p is not None and valley_window_s > 0:
            for gi, (g, core) in enumerate(zip(groups, group_core)):
                prev_core_end = group_core[gi - 1][1] if gi > 0 else c_in
                next_core_start = group_core[gi + 1][0] if gi + 1 < len(group_core) else c_out
                g[0] = _snap_to_acoustic_valley(media_p, g[0], max(c_in, prev_core_end), core[0], window_s=valley_window_s)
                g[1] = _snap_to_acoustic_valley(media_p, g[1], core[1], min(c_out, next_core_start), window_s=valley_window_s)

        if len(groups) <= 1 and groups:
            ga, gb = groups[0]
            new_in = ga if (ga - c_in) >= min_cut_gap_s else c_in
            new_out = gb if (c_out - gb) >= min_cut_gap_s else c_out
            trimmed = dict(clip)
            trimmed["in"], trimmed["out"] = round(new_in, 4), round(new_out, 4)
            slice_pan(trimmed, c_out - c_in, new_in - c_in, new_out - c_in)
            if (new_in - c_in) > 0.05 or (c_out - new_out) > 0.05:
                report.append({
                    "clip_id": clip.get("id", f"v{idx + 1}"), "action": "trimmed_edges",
                    "saved_s": round((c_out - c_in) - (new_out - new_in), 3),
                })
            out_clips.append(trimmed)
            continue

        base_id = str(clip.get("id") or f"v{idx + 1}")
        framing = _clone_framing(clip) or {"focus": [0.5, 0.38]}
        src_cuts = cuts_map.get(sref, [])
        saved = (c_out - c_in) - sum(b - a for a, b in groups)
        for sub_i, (ga, gb) in enumerate(groups, start=1):
            sub = {k: v for k, v in clip.items() if k not in {"id", "in", "out", "keep_windows"}}
            sub.update({"id": f"{base_id}_{sub_i}", "in": round(ga, 4), "out": round(gb, 4), **framing})
            slice_pan(sub, c_out - c_in, ga - c_in, gb - c_in)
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


def tighten_timeline(
    timeline: dict[str, Any],
    segments: Sequence[dict[str, Any]] = (),
    *,
    segments_by_source: dict[str, Sequence[dict[str, Any]]] | None = None,
    cuts_by_source: dict[str, list[float]] | None = None,
    base_dir: Path | None = None,
    max_gap_s: float = 0.28,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Tighten dialogue clips on a full timeline and remap subtitles, overlays, sfx, and bgm.out."""
    tl = json.loads(json.dumps(timeline))
    old_video = list(tl.get("video") or ())
    src_paths = {sid: resolve_source(tl, sid, base_dir) for sid in (tl.get("sources") or ())}
    new_video: list[dict[str, Any]] = []
    report: list[dict[str, Any]] = []
    seg_map: list[tuple[float, float, float, float]] = []
    old_cur = new_cur = 0.0
    for clip in old_video:
        spd = float(clip.get("speed") or 1.0)
        old_dur = (float(clip["out"]) - float(clip["in"])) / max(1e-6, spd)
        parts, rep = tighten_dialogue_clips(
            [clip], segments, segments_by_source=segments_by_source,
            cuts_by_source=cuts_by_source, source_paths=src_paths, max_gap_s=max_gap_s,
        )
        new_dur = sum((float(p["out"]) - float(p["in"])) / max(1e-6, float(p.get("speed") or 1.0)) for p in parts)
        seg_map.append((old_cur, old_cur + old_dur, new_cur, new_cur + new_dur))
        old_cur += old_dur
        new_cur += new_dur
        new_video.extend(parts)
        report.extend(rep)
    tl["video"] = new_video
    if seg_map and abs(new_cur - old_cur) > 1e-4:
        for sub in tl.get("subtitles") or ():
            ns, ne = _remap_time(float(sub["start"]), seg_map), _remap_time(float(sub["end"]), seg_map)
            sub["start"], sub["end"] = ns, max(round(ns + 0.05, 4), ne)
        for ovl in tl.get("overlays") or ():
            ns, ne = _remap_time(float(ovl["start"]), seg_map), _remap_time(float(ovl["end"]), seg_map)
            ovl["start"], ovl["end"] = ns, max(round(ns + 0.05, 4), ne)
        for sfx in (tl.get("audio") or {}).get("sfx") or ():
            sfx["at"] = _remap_time(float(sfx.get("at", 0.0)), seg_map)
        for bgm in (tl.get("audio") or {}).get("bgm") or ():
            if bgm.get("out") is not None:
                bgm["out"] = round(min(float(bgm["out"]), new_cur) if float(bgm["out"]) >= old_cur - 0.1 else _remap_time(float(bgm["out"]), seg_map), 4)
    return tl, report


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
    min_host_shot_s: float = 5.0,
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
        host_dur = host["timeline_end"] - host["timeline_start"]
        if host_dur < min_host_shot_s - 1e-4:
            _reject(f"host clip too short ({host_dur:.2f}s < {min_host_shot_s:.1f}s); original pacing is already fast enough — skip reaction insert or lower --min-host-shot")
            continue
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
            slice_pan(before, host["duration"], 0.0, rel_a)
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
            slice_pan(after, host["duration"], rel_b, host["duration"])
            replacement.append(after)

        video = list(tl["video"])
        video[host["index"]:host["index"] + 1] = replacement
        tl["video"] = video
        nearby_cuts = sum(
            1 for c in cuts_map.get(host["source"], ())
            if host["in"] + rel_a - 3.0 <= c <= host["in"] + rel_b + 3.0
        )
        applied_count += 1
        rec: dict[str, Any] = {"id": ins_id, "status": "applied", "at": at_s, "duration_s": r_dur, "host_clip": host["id"]}
        if nearby_cuts >= 3:
            rec["advisory"] = f"source already has {nearby_cuts} native cuts within +/-3s; verify reaction insert is necessary"
        results.append(rec)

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


def _load_transcript_specs(specs: Sequence[str], timeline: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    """Parse repeatable `--transcript` args (`path` or `sid=path`) into default + per-source maps."""
    default_segs: list[dict[str, Any]] = []
    by_source: dict[str, list[dict[str, Any]]] = {}
    sources = timeline.get("sources") or {}
    for raw in specs:
        if "=" in raw and not Path(raw).is_file():
            sid, path_s = raw.split("=", 1)
            data = load_json(path_s)
            segs = list(data.get("segments") or []) if isinstance(data, dict) else list(data or [])
            by_source[sid.strip()] = segs
        else:
            data = load_json(raw)
            segs = list(data.get("segments") or []) if isinstance(data, dict) else list(data or [])
            matched_sid = None
            if isinstance(data, dict) and data.get("media"):
                mname = Path(str(data["media"])).name
                matched_sid = next((k for k, v in sources.items() if Path(str(v)).name == mname), None)
            if matched_sid:
                by_source[matched_sid] = segs
            elif len(specs) == 1:
                default_segs = segs
    return default_segs, by_source


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Tighten dialogue dead gaps & compile J/L-cut reaction inserts.")
    parser.add_argument("timeline", help="Input timeline.json path.")
    parser.add_argument("--transcript", action="append", default=[], help="Transcript JSON (`path` or `sid=path`; repeatable for multi-source timelines).")
    parser.add_argument("--probe", help="Optional probe.json for same-camera cut detection.")
    parser.add_argument("--inserts", help="Optional reaction inserts JSON list.")
    parser.add_argument("--max-gap", type=float, default=0.28, help="Max dialogue gap (s) to keep without cutting.")
    parser.add_argument("--cold-open", type=float, default=3.0, help="Cold-open guard seconds (no reaction inserts inside).")
    parser.add_argument("--min-host-shot", type=float, default=5.0, help="Min host clip duration (s) required to trigger reaction inserts (default 5.0).")
    parser.add_argument("--out", help="Output timeline.json path (defaults to input path).")
    parser.add_argument("--report", help="Optional report JSON path.")
    args = parser.parse_args(argv)

    tl_path = Path(args.timeline).resolve()
    tl = load_json(tl_path)
    cuts_map = _cuts_map_from_probe(args.probe, tl)
    tighten_rep: list[dict[str, Any]] = []
    if args.transcript:
        default_segs, by_src = _load_transcript_specs(args.transcript, tl)
        tl, tighten_rep = tighten_timeline(
            tl, default_segs, segments_by_source=by_src or None,
            cuts_by_source=cuts_map, base_dir=tl_path.parent, max_gap_s=args.max_gap,
        )

    insert_rep: list[dict[str, Any]] = []
    if args.inserts:
        ins_data = load_json(args.inserts)
        ins_list = ins_data.get("inserts", ins_data) if isinstance(ins_data, dict) else ins_data
        tl, insert_rep = apply_reaction_inserts(
            tl, ins_list, cuts_by_source=cuts_map, cold_open_s=args.cold_open, min_host_shot_s=args.min_host_shot,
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
