"""Deterministic & local-model QC probes consumed by check.py (never hard-blocks subjective craft).

Provides non-blocking structured `review_hints[]` with timestamps and evidence for:
1. Flash frames (isolated short slivers & A->X->A anomalies)
2. Residual cuts (+/- 3 frames from native source scene cuts)
3. Clipped speech / outro abrupt speech cut / subtitle offset & bleed
4. Talking faces under muted/narration beds, portrait cut-face / empty-frame, edge black bars
5. Cover candidate face-centering & brightness verification
"""

from __future__ import annotations

import math
import subprocess
from pathlib import Path
from typing import Any, Callable, Sequence

from _audio import detect_subtitle_offset_hints, pcm_rms_20ms
from _common import canvas_cover_aspect, has_tool, load_json, parse_fps, resolve_source
from _vision import detect_faces_bgr, extract_bgr_frame

__all__ = [
    "check_cover_candidates",
    "probe_border_bars",
    "probe_flash_and_residual",
    "probe_portrait_and_mouth",
    "probe_speech_tail_and_offset",
]


def _cuts_by_source(probe_path: str | Path | None, timeline: dict[str, Any]) -> dict[str, list[float]]:
    if not probe_path or not Path(probe_path).is_file():
        return {}
    rows = (load_json(probe_path) or {}).get("sources") or []
    by_name = {Path(str(r.get("path", ""))).name: [float(c) for c in (r.get("cuts") or ())] for r in rows if r.get("path")}
    return {
        sid: by_name[Path(str(raw)).name]
        for sid, raw in (timeline.get("sources") or {}).items()
        if Path(str(raw)).name in by_name
    }


def probe_flash_and_residual(
    spans: Sequence[dict[str, Any]],
    timeline: dict[str, Any],
    *,
    probe_path: str | Path | None = None,
    residual_frames: int = 3,
) -> list[dict[str, Any]]:
    """Detect isolated short clips, A->X->A flash anomalies, and +/-3 frame residual native cut bleeds."""
    hints: list[dict[str, Any]] = []
    fps = float(parse_fps((timeline.get("canvas") or {}).get("fps")))
    edge_tol = max(0.06, residual_frames / max(1.0, fps))
    cuts_map = _cuts_by_source(probe_path, timeline)

    for i, sp in enumerate(spans):
        dur = float(sp["duration"])
        # 1a. Isolated short flash frame (< 0.25s; <0.1s already flagged as flash_sliver).
        if 0.10 <= dur < 0.25:
            hints.append({
                "check": "visual_health", "code": "flash_frame_short_clip",
                "clip_id": sp["id"], "at_s": round(sp["timeline_start"], 3), "duration_s": round(dur, 4),
                "detail": f"clip {sp['id']} at {sp['timeline_start']:.2f}s is only {dur:.3f}s (suspected flash frame)",
            })
        # 1b. A -> X -> A flash anomaly: short middle clip flanked by same source/continuous context.
        if 0 < i < len(spans) - 1 and dur < 0.45:
            prev_s, nxt_s = spans[i - 1], spans[i + 1]
            if prev_s["source"] == nxt_s["source"] and (sp["source"] != prev_s["source"] or abs(sp["in"] - prev_s["out"]) > 2.0):
                hints.append({
                    "check": "visual_health", "code": "flash_frame_axa",
                    "clip_id": sp["id"], "at_s": round(sp["timeline_start"], 3), "duration_s": round(dur, 4),
                    "detail": f"A->X->A flash anomaly at {sp['timeline_start']:.2f}s ({sp['id']}, {dur:.3f}s between same-source {prev_s['id']}/{nxt_s['id']})",
                })
        # 2. Residual shot bleed: native source cut falls inside (in, in+3f] or [out-3f, out).
        src_cuts = cuts_map.get(str(sp["source"]), ())
        for cut_t in src_cuts:
            if sp["in"] < cut_t <= sp["in"] + edge_tol:
                hints.append({
                    "check": "visual_health", "code": "residual_cut_bleed",
                    "clip_id": sp["id"], "edge": "in", "at_s": round(sp["timeline_start"], 3),
                    "source_cut_s": round(cut_t, 4), "bleed_s": round(cut_t - sp["in"], 4),
                    "detail": f"{sp['id']} cut-in {sp['in']:.3f}s leaks {cut_t - sp['in']:.3f}s before native cut at {cut_t:.3f}s",
                })
            if sp["out"] - edge_tol <= cut_t < sp["out"]:
                hints.append({
                    "check": "visual_health", "code": "residual_cut_bleed",
                    "clip_id": sp["id"], "edge": "out", "at_s": round(sp["timeline_end"], 3),
                    "source_cut_s": round(cut_t, 4), "bleed_s": round(sp["out"] - cut_t, 4),
                    "detail": f"{sp['id']} cut-out {sp['out']:.3f}s leaks {sp['out'] - cut_t:.3f}s past native cut at {cut_t:.3f}s",
                })
    return hints


def probe_speech_tail_and_offset(
    media: Path,
    dur: float,
    timeline: dict[str, Any] | None,
    spans: Sequence[dict[str, Any]],
    *,
    base_dir: Path | None = None,
    transcript_path: str | Path | None = None,
    separate_report: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Flag abrupt end-of-video speech cutoff, external subtitle shift/bleed, and separation drops."""
    hints: list[dict[str, Any]] = []
    # 3a. Outro abrupt cutoff: final 100ms still loud speech when no end_fade_s.
    if media.is_file() and dur >= 0.5 and float((timeline or {}).get("end_fade_s") or 0.0) <= 0.0:
        tail_rms = pcm_rms_20ms(media, max(0.0, dur - 0.14), dur)
        if tail_rms:
            tail_db = 20.0 * math.log10(max(math.sqrt(sum(v * v for v in tail_rms) / len(tail_rms)), 1e-9) / 32768.0)
            if tail_db > -20.0:
                hints.append({
                    "check": "audio_health", "code": "outro_abrupt_speech_cut",
                    "at_s": round(max(0.0, dur - 0.12), 3), "tail_dbfs": round(tail_db, 1),
                    "detail": f"final 140ms audio ends loudly at {tail_db:.1f} dBFS (possible abrupt speech cut at outro)",
                })

    # 3b. External/multi-lang subtitle offset & previous-line bleed check.
    if transcript_path and Path(transcript_path).is_file() and timeline and spans:
        raw_tr = load_json(transcript_path)
        segs = list(raw_tr.get("segments") or []) if isinstance(raw_tr, dict) else list(raw_tr or [])
        by_src: dict[str, list[tuple[str, list[dict[str, Any]]]]] = {}
        for sp in spans:
            if str(sp["clip"].get("audio", "keep")).lower() == "mute":
                continue
            inside = [s for s in segs if float(s["end"]) > sp["in"] and float(s["start"]) < sp["out"]]
            if inside:
                by_src.setdefault(str(sp["source"]), []).append((str(sp["id"]), [{"in": sp["in"], "out": sp["out"], "segs": inside}]))
        for sid, blocks in by_src.items():
            spath = resolve_source(timeline, sid, base_dir)
            for msg in detect_subtitle_offset_hints(spath, blocks, segs, sid):
                hints.append({"check": "audio_health", "code": "subtitle_offset_or_bleed", "source": sid, "detail": msg})

    # 3c. Forward dialogue-energy drop hints from separate.py report when provided.
    if separate_report and Path(separate_report).is_file():
        sdata = load_json(separate_report)
        for h in (sdata.get("review_hints") or ()):
            hints.append({"check": "audio_health", **h})
    return hints


def probe_border_bars(media: Path, dur: float) -> list[dict[str, Any]]:
    """Sample mid-frame grayscale edges to flag unintended black letterbox/pillarbox bars."""
    if not has_tool("ffmpeg") or not media.is_file() or dur < 0.2:
        return []
    res = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", f"{dur * 0.5:.3f}", "-i", str(media),
         "-frames:v", "1", "-vf", "scale=64:64,format=gray", "-f", "rawvideo", "-"],
        capture_output=True, timeout=30,
    )
    raw = res.stdout or b""
    if res.returncode != 0 or len(raw) < 4096:
        return []
    top_mean = sum(raw[:64 * 4]) / (64 * 4)
    bot_mean = sum(raw[64 * 60:4096]) / (64 * 4)
    center_mean = sum(raw[64 * 16:64 * 48]) / (64 * 32)
    left_mean = sum(raw[y * 64 + x] for y in range(64) for x in range(4)) / (64 * 4)
    right_mean = sum(raw[y * 64 + x] for y in range(64) for x in range(60, 64)) / (64 * 4)
    hints: list[dict[str, Any]] = []
    if center_mean > 32.0:
        if top_mean < 10.0 and bot_mean < 10.0:
            hints.append({"check": "visual_health", "code": "black_letterbox_bars", "at_s": round(dur * 0.5, 2),
                          "detail": f"top/bottom dark bars detected (top={top_mean:.1f}, bot={bot_mean:.1f}, center={center_mean:.1f})"})
        if left_mean < 10.0 and right_mean < 10.0:
            hints.append({"check": "visual_health", "code": "black_pillarbox_bars", "at_s": round(dur * 0.5, 2),
                          "detail": f"left/right dark bars detected (left={left_mean:.1f}, right={right_mean:.1f}, center={center_mean:.1f})"})
    return hints


def probe_portrait_and_mouth(
    media: Path,
    dur: float,
    timeline: dict[str, Any] | None,
    spans: Sequence[dict[str, Any]],
    *,
    transcript_path: str | Path | None = None,
    allow_download: bool = False,
    face_detector: Callable[[Path, float], list[dict[str, Any]]] | None = None,
) -> list[dict[str, Any]]:
    """Spot-check rendered portrait frames for half-cut faces, empty face frames & talking faces under muted/narration."""
    if not timeline or not spans or dur <= 0:
        return []
    det_fn = face_detector or (lambda p, t: detect_faces_bgr(extract_bgr_frame(p, t), allow_download=allow_download))
    hints: list[dict[str, Any]] = []
    aspect = canvas_cover_aspect(timeline)
    is_portrait = aspect is not None and aspect < 0.9
    narrs = [(float(n.get("at", 0.0)), float(n.get("at", 0.0)) + float(n.get("duration") or 0.0))
             for n in (timeline.get("audio") or {}).get("narration") or ()]
    tr_segs: list[dict[str, Any]] = []
    if transcript_path and Path(transcript_path).is_file():
        raw_tr = load_json(transcript_path)
        tr_segs = list(raw_tr.get("segments") or []) if isinstance(raw_tr, dict) else list(raw_tr or [])

    sample_spans = spans if len(spans) <= 8 else [spans[int(i * len(spans) / 8)] for i in range(8)]
    empty_face_clips: list[str] = []
    any_face_seen = False

    for sp in sample_spans:
        mid_t = round((sp["timeline_start"] + sp["timeline_end"]) / 2.0, 3)
        faces = det_fn(media, mid_t)
        if faces:
            any_face_seen = True
            for f in faces:
                bx, by, bw, bh = (float(v) for v in f["bbox"])
                # Half-cut face: prominent face touches left/right/top edge closely.
                if bw * bh >= 0.015 and (bx <= 0.015 or (bx + bw) >= 0.985 or by <= 0.01):
                    hints.append({
                        "check": "visual_health", "code": "cut_half_face",
                        "clip_id": sp["id"], "at_s": mid_t, "bbox": f["bbox"],
                        "detail": f"clip {sp['id']} at {mid_t:.2f}s has a face touching the frame edge (possible cut face)",
                    })
                # Talking face under muted montage or narration bed (close-up face + active source dialogue).
                muted = str(sp["clip"].get("audio", "keep")).lower() == "mute"
                under_narr = any(a <= mid_t <= b for a, b in narrs)
                src_mid = sp["in"] + (mid_t - sp["timeline_start"]) * sp["speed"]
                src_talking = any(float(s["start"]) <= src_mid <= float(s["end"]) and str(s.get("text") or "").strip() for s in tr_segs)
                if (muted or under_narr) and bw * bh >= 0.035 and (src_talking or float(f.get("mouth_width_ratio", 0.0)) >= 0.36):
                    hints.append({
                        "check": "visual_health", "code": "talking_face_under_muted_or_narration",
                        "clip_id": sp["id"], "at_s": mid_t, "bbox": f["bbox"],
                        "detail": f"clip {sp['id']} at {mid_t:.2f}s shows a prominent talking close-up under muted/narration track",
                    })
                    break
        elif is_portrait and sp["clip"].get("focus") is not None:
            empty_face_clips.append(str(sp["id"]))

    if is_portrait and any_face_seen and empty_face_clips:
        hints.append({
            "check": "visual_health", "code": "empty_face_frame",
            "clip_ids": empty_face_clips[:6],
            "detail": f"{len(empty_face_clips)} focused portrait clip(s) had no detected face at midpoint; verify framing",
        })
    return hints


def check_cover_candidates(
    media: Path,
    dur: float,
    *,
    allow_download: bool = False,
    face_detector: Callable[[Path, float], list[dict[str, Any]]] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Evaluate 3 candidate cover timestamps (hook/early/mid) for centered, uncropped, well-lit subject face."""
    if dur <= 0:
        return {"candidates": [], "recommended_s": None}, []
    det_fn = face_detector or (lambda p, t: detect_faces_bgr(extract_bgr_frame(p, t), allow_download=allow_download))
    ts = [round(min(max(0.05, dur * r), max(0.05, dur - 0.05)), 3) for r in (0.05, 0.25, 0.55)]
    cands: list[dict[str, Any]] = []
    for t in ts:
        faces = det_fn(media, t)
        if not faces:
            cands.append({"at_s": t, "has_face": False, "centered": False, "uncropped": False, "score": 0.0})
            continue
        top = max(faces, key=lambda f: float(f["bbox"][2]) * float(f["bbox"][3]))
        bx, by, bw, bh = (float(v) for v in top["bbox"])
        cx = bx + bw / 2.0
        centered = 0.28 <= cx <= 0.72 and 0.12 <= by <= 0.55
        uncropped = bx >= 0.03 and (bx + bw) <= 0.97 and by >= 0.02
        sc = round((1.0 if centered else 0.3) * (1.0 if uncropped else 0.3) * min(1.0, bw * bh * 12.0), 3)
        cands.append({"at_s": t, "has_face": True, "centered": centered, "uncropped": uncropped, "score": sc, "bbox": top["bbox"]})

    best = max(cands, key=lambda c: c["score"]) if cands else None
    hints: list[dict[str, Any]] = []
    if best and best["has_face"] and (not best["centered"] or not best["uncropped"]):
        hints.append({
            "check": "visual_health", "code": "cover_candidate_offcenter_or_cropped",
            "at_s": best["at_s"], "detail": f"best cover candidate at {best['at_s']:.2f}s has off-center or edge-cropped face",
        })
    return {"candidates": cands, "recommended_s": best["at_s"] if (best and best["score"] > 0) else None}, hints
