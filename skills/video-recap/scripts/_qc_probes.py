"""Deterministic & local-model QC probes + single-file HTML review report consumed by check.py."""

from __future__ import annotations

import html
import json
import math
import os
import re
import subprocess
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Sequence

from _audio import detect_subtitle_offset_hints, pcm_rms_20ms
from _common import canvas_cover_aspect, has_tool, load_json, parse_fps, resolve_source
from _vision import detect_faces_bgr_with_status, extract_bgr_frame

__all__ = [
    "build_qa_report_html", "check_cover_candidates", "compare_with_reference",
    "parse_transcript_specs", "probe_border_bars", "probe_flash_and_residual",
    "probe_motion_and_luma", "probe_portrait_and_mouth", "probe_speech_tail_and_offset",
]


def _cuts_by_source(probe_path: str | Path | None, timeline: dict[str, Any]) -> dict[str, list[float]]:
    if not probe_path or not Path(probe_path).is_file():
        return {}
    rows = (load_json(probe_path) or {}).get("sources") or []
    paths = {sid: Path(str(raw)) for sid, raw in (timeline.get("sources") or {}).items()}
    probes = {Path(r["path"]): r.get("cuts") for r in rows if r.get("path")}
    # Only fall back to a basename when both sides identify one distinct file.
    left, right = Counter(p.name for p in set(paths.values())), Counter(p.name for p in probes)
    unique = {p.name: cuts for p, cuts in probes.items() if left[p.name] == right[p.name] == 1}
    matched = {}
    for sid, path in paths.items():
        cuts = probes.get(path, unique.get(path.name))
        if isinstance(cuts, list):
            matched[sid] = [float(c) for c in cuts]
    return matched


def parse_transcript_specs(transcript_spec: str | Path | Sequence[str | Path] | None, timeline: dict[str, Any] | None = None) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    """Parse single or repeatable (`path` or `sid=path`) transcript arguments into default + per-source maps."""
    if not transcript_spec:
        return [], {}
    items = [transcript_spec] if isinstance(transcript_spec, (str, Path)) else list(transcript_spec)
    default_segs: list[dict[str, Any]] = []
    by_source: dict[str, list[dict[str, Any]]] = {}
    sources = (timeline or {}).get("sources") or {}
    for raw in items:
        raw_s = str(raw)
        if "=" in raw_s and not Path(raw_s).is_file():
            sid, path_s = raw_s.split("=", 1)
            if Path(path_s).is_file():
                data = load_json(path_s)
                by_source[sid.strip()] = list(data.get("segments") or []) if isinstance(data, dict) else list(data or [])
        elif Path(raw_s).is_file():
            data = load_json(raw_s)
            segs = list(data.get("segments") or []) if isinstance(data, dict) else list(data or [])
            matched = None
            if isinstance(data, dict) and data.get("media"):
                mname = Path(str(data["media"])).name
                matched = next((k for k, v in sources.items() if Path(str(v)).name == mname), None)
            if matched:
                by_source[matched] = segs
            if len(items) == 1:
                default_segs = segs
    return default_segs, by_source


def probe_flash_and_residual(spans: Sequence[dict[str, Any]], timeline: dict[str, Any], *, probe_path: str | Path | None = None, residual_frames: int = 3, limitations: list[str] | None = None) -> list[dict[str, Any]]:
    """Detect isolated short clips, A->X->A flash anomalies, and +/-3 frame residual native cut bleeds."""
    hints: list[dict[str, Any]] = []
    fps = float(parse_fps((timeline.get("canvas") or {}).get("fps")))
    try:
        cuts_map = _cuts_by_source(probe_path, timeline)
    except (OSError, ValueError, TypeError, AttributeError):
        cuts_map = {}
    missing = {str(sp["source"]) for sp in spans} - cuts_map.keys()
    if missing and limitations is not None:
        limitations.append(f"{len(missing)} 个画面源缺少源切点对照，请核对 --probe 与 --scenes。仍检查成片。")

    for i, sp in enumerate(spans):
        dur = float(sp["duration"])
        if 0.10 <= dur < 0.24:
            hints.append({"check": "visual_health", "code": "flash_frame_short_clip", "clip_id": sp["id"], "at_s": round(sp["timeline_start"], 3), "duration_s": round(dur, 4), "detail": f"clip {sp['id']} at {sp['timeline_start']:.2f}s is only {dur:.3f}s (suspected flash frame)"})
        if 0 < i < len(spans) - 1 and dur < 0.45:
            prev_s, nxt_s = spans[i - 1], spans[i + 1]
            if prev_s["source"] == nxt_s["source"] and (sp["source"] != prev_s["source"] or abs(sp["in"] - prev_s["out"]) > 2.0):
                hints.append({"check": "visual_health", "code": "flash_frame_axa", "clip_id": sp["id"], "at_s": round(sp["timeline_start"], 3), "duration_s": round(dur, 4), "detail": f"A->X->A flash anomaly at {sp['timeline_start']:.2f}s ({sp['id']}, {dur:.3f}s between same-source {prev_s['id']}/{nxt_s['id']})"})
        speed = float(sp.get("speed") or 1)
        for cut_t in cuts_map.get(str(sp["source"]), ()):
            if not sp["in"] < cut_t < sp["out"]:
                continue
            for edge, anchor in (("in", "timeline_start"), ("out", "timeline_end")):
                bleed = abs(cut_t - sp[edge])
                length = bleed / speed
                # probe.py rounds source cuts to four decimal places.
                if bleed <= 0.00005 or length * fps > residual_frames + 1e-6:
                    continue
                start = sp[anchor] - (length if edge == "out" else 0)
                hints.append({"check": "visual_health", "code": "residual_cut_bleed", "clip_id": sp["id"],
                              "edge": edge, "at_s": round(sp[anchor], 3), "source_cut_s": round(cut_t, 4),
                              "preview_s": round(max(0, start), 6), "duration_s": round(length, 6),
                              "bleed_s": round(bleed, 4), "detail": f"{sp['id']} {edge} 距源切点约 {length*fps:.1f} 成片帧",
                              "repair_hint": f"对照源片 {cut_t:.4f}s 附近，确认跨镜后再贴齐源切点，保留连续动作。"})
    return hints


def probe_speech_tail_and_offset(media: Path, dur: float, timeline: dict[str, Any] | None, spans: Sequence[dict[str, Any]], *, base_dir: Path | None = None, transcript_path: str | Path | Sequence[str | Path] | None = None, separate_report: str | Path | None = None) -> list[dict[str, Any]]:
    """Flag abrupt end-of-video speech cutoff, per-source subtitle shift/bleed, and separation drops."""
    hints: list[dict[str, Any]] = []
    if media.is_file() and dur >= 0.5 and float((timeline or {}).get("end_fade_s") or 0.0) <= 0.0:
        tail_rms = pcm_rms_20ms(media, max(0.0, dur - 0.14), dur)
        if tail_rms:
            tail_db = 20.0 * math.log10(max(math.sqrt(sum(v * v for v in tail_rms) / len(tail_rms)), 1e-9) / 32768.0)
            if tail_db > -20.0:
                hints.append({"check": "audio_health", "code": "outro_abrupt_speech_cut", "at_s": round(max(0.0, dur - 0.12), 3), "tail_dbfs": round(tail_db, 1), "detail": f"final 140ms audio ends loudly at {tail_db:.1f} dBFS (possible abrupt speech cut at outro)"})

    if transcript_path and timeline and spans:
        default_segs, by_src_segs = parse_transcript_specs(transcript_path, timeline)
        by_src: dict[str, list[tuple[str, list[dict[str, Any]]]]] = {}
        for sp in spans:
            if str(sp["clip"].get("audio", "keep")).lower() == "mute":
                continue
            sid = str(sp["source"])
            segs = by_src_segs.get(sid, default_segs if not by_src_segs else [])
            inside = [s for s in segs if float(s["end"]) > sp["in"] and float(s["start"]) < sp["out"]]
            if inside:
                by_src.setdefault(sid, []).append((str(sp["id"]), [{"in": sp["in"], "out": sp["out"], "segs": inside}]))
        for sid, blocks in by_src.items():
            segs = by_src_segs.get(sid, default_segs)
            spath = resolve_source(timeline, sid, base_dir)
            for msg in detect_subtitle_offset_hints(spath, blocks, segs, sid):
                hints.append({"check": "audio_health", "code": "subtitle_offset_or_bleed", "source": sid, "detail": msg})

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
    top_mean, bot_mean = sum(raw[:256]) / 256.0, sum(raw[3840:4096]) / 256.0
    center_mean = sum(raw[1024:3072]) / 2048.0
    left_mean = sum(raw[y * 64 + x] for y in range(64) for x in range(4)) / 256.0
    right_mean = sum(raw[y * 64 + x] for y in range(64) for x in range(60, 64)) / 256.0
    hints: list[dict[str, Any]] = []
    if center_mean > 32.0:
        if top_mean < 10.0 and bot_mean < 10.0:
            hints.append({"check": "visual_health", "code": "black_letterbox_bars", "at_s": round(dur * 0.5, 2),
                          "detail": f"top/bottom dark bars detected (top={top_mean:.1f}, bot={bot_mean:.1f}, center={center_mean:.1f})"})
        if left_mean < 10.0 and right_mean < 10.0:
            hints.append({"check": "visual_health", "code": "black_pillarbox_bars", "at_s": round(dur * 0.5, 2),
                          "detail": f"left/right dark bars detected (left={left_mean:.1f}, right={right_mean:.1f}, center={center_mean:.1f})"})
    return hints


def _mouth_roi_diff(frame_a: Any, frame_b: Any, face: dict[str, Any]) -> float | None:
    if frame_a is None or frame_b is None:
        return None
    try:
        import cv2  # type: ignore[import-not-found]
        import numpy as np  # type: ignore[import-not-found]
    except ImportError:
        return None
    h, w = frame_a.shape[:2]
    if frame_b.shape[:2] != (h, w):
        return None
    bx, by, bw, bh = (float(v) for v in face["bbox"])
    x0, x1 = max(0, int((bx + bw * 0.15) * w)), min(w, int((bx + bw * 0.85) * w))
    y0, y1 = max(0, int((by + bh * 0.55) * h)), min(h, int((by + bh * 0.98) * h))
    if x1 - x0 < 6 or y1 - y0 < 6:
        return None
    ga = cv2.cvtColor(frame_a[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY).astype(np.float32)
    gb = cv2.cvtColor(frame_b[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY).astype(np.float32)
    return round(float(np.mean(np.abs(gb - ga))), 2)


def _face_luma_sharpness(frame_bgr: Any, bbox: Sequence[float]) -> tuple[float | None, float | None]:
    if frame_bgr is None:
        return None, None
    try:
        import cv2  # type: ignore[import-not-found]
    except ImportError:
        return None, None
    h, w = frame_bgr.shape[:2]
    x0, y0 = max(0, int(float(bbox[0]) * w)), max(0, int(float(bbox[1]) * h))
    x1, y1 = min(w, int((float(bbox[0]) + float(bbox[2])) * w)), min(h, int((float(bbox[1]) + float(bbox[3])) * h))
    if x1 - x0 < 4 or y1 - y0 < 4:
        return None, None
    gray = cv2.cvtColor(frame_bgr[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
    return round(float(gray.mean()), 1), round(float(cv2.Laplacian(gray, cv2.CV_64F).var()), 1)


def probe_portrait_and_mouth(media: Path, dur: float, timeline: dict[str, Any] | None, spans: Sequence[dict[str, Any]], *, base_dir: Path | None = None, transcript_path: str | Path | Sequence[str | Path] | None = None, allow_download: bool = True, face_detector: Callable[[Path, float], list[dict[str, Any]]] | None = None, limitations: list[str] | None = None) -> list[dict[str, Any]]:
    """Spot-check portrait frames for half-cut faces, source-vs-output cropped-out faces & dual-frame talking mouths."""
    if not timeline or not spans or dur <= 0:
        return []
    lim = limitations if limitations is not None else []
    hints: list[dict[str, Any]] = []
    aspect = canvas_cover_aspect(timeline)
    is_portrait = aspect is not None and aspect < 0.9
    narrs = [(float(n.get("at", 0.0)), float(n.get("at", 0.0)) + float(n.get("duration") or 0.0))
             for n in (timeline.get("audio") or {}).get("narration") or ()]
    default_segs, by_src_segs = parse_transcript_specs(transcript_path, timeline)

    max_n = 16 if dur <= 120.0 else 24
    sample_spans = spans if len(spans) <= max_n else [spans[int(i * len(spans) / max_n)] for i in range(max_n)]
    empty_face_clips: list[str] = []
    any_face_seen = False
    model_warns: set[str] = set()

    def _detect_with_frame(path: Path, t_s: float) -> tuple[list[dict[str, Any]], Any]:
        if face_detector is not None:
            return face_detector(path, t_s), None
        fr = extract_bgr_frame(path, t_s)
        faces_found, warns = detect_faces_bgr_with_status(fr, allow_download=allow_download)
        model_warns.update(warns)
        return faces_found, fr

    for sp in sample_spans:
        mid_t = round((sp["timeline_start"] + sp["timeline_end"]) / 2.0, 3)
        faces, fr1 = _detect_with_frame(media, mid_t)
        src_mid = sp["in"] + (mid_t - sp["timeline_start"]) * sp["speed"]
        if faces:
            any_face_seen = True
            for f in faces:
                bx, by, bw, bh = (float(v) for v in f["bbox"])
                if bw * bh >= 0.015 and (bx <= 0.015 or (bx + bw) >= 0.985 or by <= 0.01):
                    hints.append({"check": "visual_health", "code": "cut_half_face", "clip_id": sp["id"], "at_s": mid_t, "bbox": f["bbox"], "detail": f"clip {sp['id']} at {mid_t:.2f}s has a face touching the frame edge (possible cut face)"})
                muted = str(sp["clip"].get("audio", "keep")).lower() == "mute"
                under_narr = any(a <= mid_t <= b for a, b in narrs)
                tr_segs = by_src_segs.get(str(sp["source"]), default_segs if not by_src_segs else [])
                src_talking = any(float(s["start"]) <= src_mid <= float(s["end"]) and str(s.get("text") or "").strip() for s in tr_segs)
                if (muted or under_narr) and bw * bh >= 0.035:
                    mouth_active = src_talking
                    mouth_diff = None
                    if not mouth_active and sp["timeline_end"] - mid_t >= 0.20:
                        faces2, fr2 = _detect_with_frame(media, round(min(dur - 0.02, mid_t + 0.18), 3))
                        if fr1 is not None and fr2 is not None:
                            mouth_diff = _mouth_roi_diff(fr1, fr2, f)
                            mouth_active = (mouth_diff is not None and mouth_diff >= 10.0)
                        elif faces2 and f.get("mouth") and faces2[0].get("mouth"):
                            dy = abs(float(faces2[0]["mouth"][0][1]) - float(f["mouth"][0][1]))
                            mouth_active = dy >= 0.012
                        elif face_detector is not None:
                            mouth_active = float(f.get("mouth_width_ratio", 0.0)) >= 0.36
                    elif not mouth_active and face_detector is not None:
                        mouth_active = float(f.get("mouth_width_ratio", 0.0)) >= 0.36
                    if mouth_active:
                        hints.append({"check": "visual_health", "code": "talking_face_under_muted_or_narration", "clip_id": sp["id"], "at_s": mid_t, "bbox": f["bbox"], **({"mouth_diff": mouth_diff} if mouth_diff is not None else {}), "detail": f"clip {sp['id']} at {mid_t:.2f}s shows a prominent talking close-up under muted/narration track（注：若为哭喊、痛呼或震惊等非说话张嘴特写可豁免）"})
                        break
        elif is_portrait and sp["clip"].get("focus") is not None:
            spath = resolve_source(timeline, str(sp["source"]), base_dir)
            src_faces: list[dict[str, Any]] = []
            if spath.is_file() or face_detector is not None:
                src_faces, _ = _detect_with_frame(spath, src_mid)
            clear_src = [sf for sf in src_faces if float(sf.get("score", 1.0)) >= 0.6 and float(sf["bbox"][2]) * float(sf["bbox"][3]) >= 0.008]
            if clear_src:
                hints.append({"check": "visual_health", "code": "portrait_cropped_out_face", "clip_id": sp["id"], "at_s": mid_t, "source_face_bbox": clear_src[0]["bbox"], "detail": f"clip {sp['id']} at {mid_t:.2f}s has a clear face in source but none after portrait crop (possible reframing miss)"})
            elif not spath.is_file():
                empty_face_clips.append(str(sp["id"]))

    if is_portrait and any_face_seen and empty_face_clips:
        hints.append({"check": "visual_health", "code": "empty_face_frame", "clip_ids": empty_face_clips[:6], "detail": f"{len(empty_face_clips)} focused portrait clip(s) had no detected face at midpoint; verify framing"})
    for mw in sorted(model_warns):
        msg = f"Vision QC probe degraded ({mw}); face/mouth checks skipped or partial."
        if msg not in lim:
            lim.append(msg)
    return hints


def check_cover_candidates(media: Path, dur: float, *, allow_download: bool = True, face_detector: Callable[[Path, float], list[dict[str, Any]]] | None = None, limitations: list[str] | None = None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Evaluate 5 candidate cover timestamps on centering, crop safety, brightness, sharpness & face size."""
    if dur <= 0:
        return {"candidates": [], "recommended_s": None}, []
    lim = limitations if limitations is not None else []
    raw_ts = [min(1.5, dur * 0.05), dur * 0.15, dur * 0.35, dur * 0.55, dur * 0.75]
    ts = sorted({round(min(max(0.05, t), max(0.05, dur - 0.05)), 3) for t in raw_ts})
    cands: list[dict[str, Any]] = []
    model_warns: set[str] = set()

    for t in ts:
        fr = None if face_detector is not None else extract_bgr_frame(media, t)
        if face_detector is not None:
            faces = face_detector(media, t)
        else:
            faces, warns = detect_faces_bgr_with_status(fr, allow_download=allow_download)
            model_warns.update(warns)
        if not faces:
            cands.append({"at_s": t, "has_face": False, "centered": False, "uncropped": False, "score": 0.0})
            continue
        top = max(faces, key=lambda f: float(f["bbox"][2]) * float(f["bbox"][3]))
        bx, by, bw, bh = (float(v) for v in top["bbox"])
        area, cx = bw * bh, bx + bw / 2.0
        centered = 0.28 <= cx <= 0.72 and 0.12 <= by <= 0.55
        uncropped = bx >= 0.03 and (bx + bw) <= 0.97 and by >= 0.02
        luma, sharp = _face_luma_sharpness(fr, top["bbox"])
        if luma is None and top.get("luma") is not None:
            luma = float(top["luma"])
        if sharp is None and top.get("sharpness") is not None:
            sharp = float(top["sharpness"])
        bright_ok = True if luma is None else (55.0 <= luma <= 225.0)
        sharp_ok = True if sharp is None else (sharp >= 35.0)
        size_ok = area >= 0.025
        sc = (1.0 if centered else 0.35) * (1.0 if uncropped else 0.35) * (1.0 if bright_ok else 0.45) * (1.0 if sharp_ok else 0.45) * (1.0 if size_ok else 0.55) * min(1.0, area * 12.0)
        cands.append({"at_s": t, "has_face": True, "centered": centered, "uncropped": uncropped, "bright_ok": bright_ok, "sharp_ok": sharp_ok, "size_ok": size_ok, "face_area": round(area, 4), "luma": luma, "sharpness": sharp, "score": round(sc, 3), "bbox": top["bbox"]})

    for mw in sorted(model_warns):
        msg = f"Cover quality probe degraded ({mw})."
        if msg not in lim:
            lim.append(msg)

    best = max(cands, key=lambda c: c["score"]) if cands else None
    hints: list[dict[str, Any]] = []
    if best and best["has_face"]:
        issues = []
        if not best["centered"] or not best["uncropped"]:
            issues.append("off-center or edge-cropped")
        if not best.get("bright_ok", True):
            issues.append(f"dim/overexposed face (luma={best.get('luma')})")
        if not best.get("sharp_ok", True):
            issues.append(f"blurry face (sharpness={best.get('sharpness')})")
        if not best.get("size_ok", True):
            issues.append(f"face too small (area={best.get('face_area')})")
        if issues:
            code = "cover_candidate_offcenter_or_cropped" if ("off-center or edge-cropped" in issues) else "cover_candidate_low_quality"
            hints.append({"check": "visual_health", "code": code, "at_s": best["at_s"], "detail": f"best cover candidate at {best['at_s']:.2f}s has {', '.join(issues)}"})
    return {"candidates": cands, "recommended_s": best["at_s"] if (best and best["score"] > 0) else None}, hints


def probe_motion_and_luma(media: Path, dur: float, spans: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Detect severe handheld whip-pan/shake and abrupt exposure cliffs across adjacent clips."""
    if not media.is_file() or dur < 0.8 or not has_tool("ffmpeg"):
        return []
    try:
        import cv2  # type: ignore[import-not-found]
        import numpy as np  # type: ignore[import-not-found]
    except ImportError:
        return []
    hints: list[dict[str, Any]] = []
    sample_spans = spans if len(spans) <= 10 else [spans[int(i * len(spans) / 10)] for i in range(10)]
    prev_luma: float | None = None
    for sp in sample_spans:
        t0 = round(sp["timeline_start"] + min(0.2, sp["duration"] * 0.25), 3)
        fr0 = extract_bgr_frame(media, t0)
        if fr0 is None:
            continue
        g0 = cv2.resize(cv2.cvtColor(fr0, cv2.COLOR_BGR2GRAY), (96, 96)).astype(np.float32)
        cur_luma = float(g0.mean())
        if prev_luma is not None and abs(cur_luma - prev_luma) >= 58.0:
            hints.append({"check": "visual_health", "code": "luma_jump", "clip_id": sp["id"], "at_s": round(sp["timeline_start"], 3), "detail": f"abrupt exposure jump at {sp['timeline_start']:.2f}s ({prev_luma:.0f} -> {cur_luma:.0f} luma)"})
        prev_luma = cur_luma
        if sp["duration"] >= 0.45:
            fr1 = extract_bgr_frame(media, round(min(dur - 0.04, t0 + 0.12), 3))
            if fr1 is not None:
                g1 = cv2.resize(cv2.cvtColor(fr1, cv2.COLOR_BGR2GRAY), (96, 96)).astype(np.float32)
                (dx, dy), resp = cv2.phaseCorrelate(g0, g1)
                shift_mag = math.hypot(float(dx), float(dy))
                if resp >= 0.22 and shift_mag >= 14.0:
                    hints.append({"check": "visual_health", "code": "shaky_or_whip_pan", "clip_id": sp["id"], "at_s": t0, "shift_px": round(shift_mag, 1), "detail": f"clip {sp['id']} at {t0:.2f}s shows heavy handheld shake / whip-pan (shift={shift_mag:.1f}px/120ms)"})
    return hints


def compare_with_reference(
    ref_path: str | Path,
    *,
    info: dict[str, Any] | None,
    dur: float,
    spans: Sequence[dict[str, Any]],
    timeline: dict[str, Any] | None,
    loud: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """Build a non-blocking side-by-side rhythm/layout comparison against reference_metrics.json (v1 or v2)."""
    rp = Path(ref_path)
    if not rp.is_file():
        return None
    ref = load_json(rp)
    if not isinstance(ref, dict):
        return None
    r_src, r_shots, r_audio = ref.get("source") or {}, ref.get("shots") or {}, ref.get("audio") or {}
    r_craft, r_hints = ref.get("craft_signals") or {}, ref.get("recap_hints") or {}
    r_ranges = ref.get("ranges") or {}
    r_loud = r_audio.get("loudness") or {}
    r_speech = (r_craft.get("pacing_profile") or {}).get("speech_density") or {}
    w, h = int((info or {}).get("width") or 0), int((info or {}).get("height") or 0)
    out_aspect = f"{w}x{h}" if w and h else "unknown"
    ref_aspect = ((ref.get("layout") or {}).get("aspect") or {}).get("label") or (
        f"{r_src.get('width')}x{r_src.get('height')}" if r_src.get("width") else "unknown"
    )
    out_cuts = [round(float(sp["timeline_end"]), 3) for sp in spans[:-1]]
    out_open_3s = sum(1 for c in out_cuts if c <= 3.0)
    out_durs = sorted(float(sp["duration"]) for sp in spans)
    out_med = round(out_durs[len(out_durs) // 2], 2) if out_durs else None
    out_cpm = round(len(out_cuts) * 60.0 / dur, 1) if dur > 0 and spans else None
    subs = sorted([s for s in ((timeline or {}).get("subtitles") or ()) if str(s.get("text") or "").strip()], key=lambda s: float(s["start"]))
    out_cps = round(sum(len(re.sub(r"\s+", "", str(s["text"]))) for s in subs) / dur, 2) if subs and dur > 0 else None
    gaps = sorted(max(0.0, float(b["start"]) - float(a["end"])) for a, b in zip(subs, subs[1:]))
    out_gap = round(gaps[len(gaps) // 2], 3) if gaps else None

    def _fmt_ref(val: Any, rng: Any, unit: str = "") -> str:
        if val is None:
            return "-"
        base = f"{val}{unit}"
        return f"{base} ({rng[0]}–{rng[1]}{unit})" if isinstance(rng, list) and len(rng) == 2 else base

    rows = [
        {"metric": "画幅 / Aspect", "output": out_aspect, "reference": ref_aspect, "note": str((r_hints.get("suggested_canvas") or {}).get("fit") or "")},
        {"metric": "成片时长 / Duration", "output": f"{dur:.1f}s", "reference": _fmt_ref(r_src.get("duration_s"), r_ranges.get("duration_s"), "s"), "note": f"推荐片型: {r_hints.get('recommended_playbook') or '-'}"},
        {"metric": "前3秒切镜 / Hook cuts (3s)", "output": str(out_open_3s) if spans else "-", "reference": _fmt_ref((r_craft.get("opening_3s") or {}).get("cuts_in_3s"), r_ranges.get("hook_cuts_3s")), "note": "首段爆点节奏参照"},
        {"metric": "中位镜长 / Median shot", "output": f"{out_med}s" if out_med is not None else "-", "reference": _fmt_ref(r_shots.get("median_s"), r_ranges.get("median_shot_s"), "s"), "note": "仅供对照，非硬门禁"},
        {"metric": "切点密度 / Cuts per min", "output": str(out_cpm) if out_cpm is not None else "-", "reference": _fmt_ref(r_shots.get("cuts_per_min"), r_ranges.get("cuts_per_min")), "note": ""},
        {"metric": "语速 / Speech chars/s", "output": str(out_cps) if out_cps is not None else "-", "reference": str(r_speech.get("chars_per_sec")) if r_speech.get("chars_per_sec") is not None else "-", "note": f"中位句间空隙: {out_gap}s vs {r_speech.get('median_gap_s')}s" if (out_gap is not None or r_speech.get("median_gap_s") is not None) else ""},
        {"metric": "响度 / Loudness", "output": f"{loud['integrated']:.1f} LUFS" if loud and loud.get("integrated") is not None else "-", "reference": f"{r_loud['integrated_lufs']} LUFS (LRA {r_loud.get('lra_lu')})" if r_loud.get("integrated_lufs") is not None else "-", "note": ""},
    ]
    ref_sheets: dict[str, str] = {}
    for label, cand in (
        ("reference_hook_3s", (ref.get("hook_strip") or {}).get("path") or (rp.parent / "hook_3s.jpg")),
        ("reference_contact_sheet", (ref.get("contact_sheet") or {}).get("path") or (rp.parent / "contact_sheet.jpg")),
    ):
        cp = Path(str(cand))
        if not cp.is_absolute():
            cp = (rp.parent / cp).resolve() if (rp.parent / cp).is_file() else cp
        cp = cp if cp.is_file() else rp.parent / cp.name
        if cp.is_file():
            ref_sheets[label] = str(cp)
    for idx, hs in enumerate((ref.get("hook_sheets") or ())[:3], start=1):
        hp = Path(str(hs))
        hp = hp if hp.is_file() else rp.parent.joinpath(*hp.parts[-3:])  # refs/ref_NN/hook_3s.jpg after a move
        if hp.is_file() and f"reference_hook_3s_{idx}" not in ref_sheets:
            ref_sheets[f"reference_hook_3s_{idx}"] = str(hp)
    return {
        "reference_path": str(rp),
        "reference_count": int(ref.get("reference_count") or 1),
        "mode": ref.get("mode") or "single_reference",
        "rows": rows,
        "recap_hints": r_hints,
        "reference_sheets": ref_sheets,
    }


def build_qa_report_html(report: dict[str, Any], media: Path, inspect_dir: Path, *, compare_media: str | Path | None = None) -> str:
    """Write a zero-dependency local single-file QA review HTML page with seekable review_hints & A/B compare."""
    inspect_dir.mkdir(parents=True, exist_ok=True)
    out_html = inspect_dir / "report.html"
    rel_main = os.path.relpath(media.resolve(), inspect_dir.resolve()).replace("\\", "/")
    rel_prev = os.path.relpath(Path(compare_media).expanduser().resolve(), inspect_dir.resolve()).replace("\\", "/") if compare_media else ""

    checks = report.get("checks") or {}
    hints = report.get("review_hints") or []
    lims = report.get("limitations") or []
    sheets = dict((report.get("telemetry") or {}).get("inspect_sheets") or {})
    ref_cmp = (report.get("telemetry") or {}).get("reference_comparison") or {}
    sheets.update(ref_cmp.get("reference_sheets") or {})
    sheet_cards = []
    for name, spath in sheets.items():
        if spath and Path(spath).is_file():
            rimg = os.path.relpath(Path(spath).resolve(), inspect_dir.resolve()).replace("\\", "/")
            sheet_cards.append(f'<div class="card"><h3>{html.escape(name)}</h3><img src="{html.escape(rimg)}" alt="{html.escape(name)}"/></div>')
    ref_html = ""
    if ref_cmp.get("rows"):
        rrows = "".join(f'<tr><td>{html.escape(str(r["metric"]))}</td><td>{html.escape(str(r["output"]))}</td><td>{html.escape(str(r["reference"]))}</td><td>{html.escape(str(r.get("note") or ""))}</td></tr>' for r in ref_cmp["rows"])
        ref_html = f'<h2>成片 vs 参考基线对照（{ref_cmp.get("reference_count", 1)} 条参考 · 非阻断）</h2><table><thead><tr><th>指标</th><th>当前成片</th><th>参考基线</th><th>说明</th></tr></thead><tbody>{rrows}</tbody></table>'

    check_rows = "".join(
        f'<tr><td>{html.escape(k)}</td><td class="st-{html.escape(str(v.get("status")))}">{html.escape(str(v.get("status")))}</td><td>{html.escape(str(v.get("detail") or ""))}</td></tr>'
        for k, v in checks.items()
    )
    review = (report.get("telemetry") or {}).get("cut_review") or {}
    hints = [dict(h, preview=Path(h["sheet"]).name) if h.get("sheet") else h for h in hints]
    status, label = ("warn", "技术通过 · 待复核") if any(h.get("code") != "audio_qa_ready" for h in hints) else ("pass", "技术通过")
    if not report.get("ok"):
        status, label = "fail", "FAIL"
    hint_json = json.dumps(hints, ensure_ascii=False).replace("</", "<\\/")
    lim_html = (
        '<div class="lim"><strong>Limitations / Degraded Probes:</strong><ul>'
        + "".join(f"<li>{html.escape(str(x))}</li>" for x in lims)
        + "</ul></div>"
    ) if lims else ""

    compare_block = f"""
    <div class="ab-bar"><button id="syncBtn">同步播放 A/B</button><button id="blindBtn">盲评模式（隐藏版本名）</button></div>
    <div class="players ab">
      <div><h3 id="lblA">当前版本 (Current)</h3><video id="vidMain" controls src="{html.escape(rel_main)}"></video></div>
      <div><h3 id="lblB">对比版本 (Previous)</h3><video id="vidPrev" controls src="{html.escape(rel_prev)}"></video></div>
    </div>""" if rel_prev else f'<div class="players"><video id="vidMain" controls src="{html.escape(rel_main)}"></video></div>'

    doc = f"""<!doctype html><html lang="zh"><head><meta charset="utf-8"><title>QA Report — {html.escape(media.name)}</title>
<style>body{{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;background:#11151d;color:#eef2f7;margin:0;padding:20px}}
h1,h2,h3{{margin:8px 0}}video{{width:100%;max-height:65vh;background:#000;border-radius:10px}}.players.ab{{display:grid;grid-template-columns:1fr 1fr;gap:14px}}
.ab-bar{{margin:8px 0;display:flex;gap:10px}}button{{background:#263246;color:#fff;border:1px solid #3f506b;border-radius:6px;padding:6px 12px;cursor:pointer}}
button:hover{{background:#344663}}table{{width:100%;border-collapse:collapse;margin:12px 0;font-size:14px}}td,th{{border-bottom:1px solid #263042;padding:7px;text-align:left}}
.st-pass{{color:#4ade80;font-weight:700}}.st-warn{{color:#fbbf24;font-weight:700}}.st-fail{{color:#f87171;font-weight:700}}.st-skip{{color:#94a3b8}}
.lim{{background:#2a1f14;border:1px solid #8a5a19;padding:10px 14px;border-radius:8px;margin:10px 0}}.hints{{display:flex;flex-direction:column;gap:6px;margin:10px 0}}
.hint{{background:#19202d;border:1px solid #2a3447;border-radius:8px;padding:8px 10px;display:flex;gap:10px;align-items:center}}
.sheets{{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:14px;margin-top:14px}}.card{{background:#19202d;padding:10px;border-radius:10px}}
.card img{{width:100%;border-radius:6px}}</style></head><body>
<h1>QA Report: {html.escape(media.name)} <span class="st-{status}">({label})</span></h1>
<h2>切点复核</h2><p>已扫描 {review.get('frames_scanned', 0)} 帧 · 成片候选 {review.get('candidate_count', 0)} 处 · 时间线提示 {review.get('source_warnings', 0)} 条。橙框标出需复核的画面，技术检查通过仍可能有残镜。</p>
<button id="rate">切换到 0.25× 慢放</button>{compare_block}{lim_html}
<h2>Checks</h2><table><thead><tr><th>Check</th><th>Status</th><th>Detail</th></tr></thead><tbody>{check_rows}</tbody></table>{ref_html}
<h2>Review Hints ({len(hints)})</h2><div id="hints" class="hints"></div>
<h2>QA Contact Sheets</h2><div class="sheets">{''.join(sheet_cards)}</div>
<script>
const hints = {hint_json}, vMain = document.getElementById('vidMain'), vPrev = document.getElementById('vidPrev'), box = document.getElementById('hints');
document.getElementById('rate').onclick = function() {{
  vMain.playbackRate = vMain.playbackRate === 1 ? 0.25 : 1;
  if (vPrev) vPrev.playbackRate = vMain.playbackRate;
  this.textContent = vMain.playbackRate === 1 ? '切换到 0.25× 慢放' : '恢复原速';
}};
hints.forEach((h) => {{
  const row = document.createElement('div'); row.className = 'hint';
  const t = h.preview_s ?? h.at_s ?? h.at ?? (Array.isArray(h.span_s) ? h.span_s[0] : null);
  if (typeof t === 'number') {{
    const btn = document.createElement('button'); btn.textContent = '@' + t.toFixed(2) + 's';
    btn.onclick = () => {{ vMain.scrollIntoView({{block:'center'}}); vMain.currentTime = Math.max(0,t-0.4); vMain.play(); if (vPrev) {{ vPrev.currentTime = vMain.currentTime; vPrev.play(); }} }};
    row.appendChild(btn);
  }}
  const txt = document.createElement('span'); txt.textContent = '[' + (h.code || 'hint') + '] ' + (h.detail || JSON.stringify(h));
  if (h.repair_hint) txt.textContent += ' · ' + h.repair_hint;
  row.appendChild(txt); box.appendChild(row);
  if (h.preview) {{
    const img = document.createElement('img'); img.src = encodeURIComponent(h.preview); img.loading = 'lazy';
    img.style.maxWidth = '100%'; img.style.alignSelf = 'start'; img.alt = '切点前后逐帧对照'; box.appendChild(img);
  }}
}});
const syncBtn = document.getElementById('syncBtn'), blindBtn = document.getElementById('blindBtn'); let blind = false;
if (syncBtn && vPrev) syncBtn.onclick = () => {{ vPrev.currentTime = vMain.currentTime; vMain.play(); vPrev.play(); }};
if (blindBtn && vPrev) blindBtn.onclick = () => {{ blind = !blind; document.getElementById('lblA').textContent = blind ? '版本 A (Blind)' : '当前版本 (Current)'; document.getElementById('lblB').textContent = blind ? '版本 B (Blind)' : '对比版本 (Previous)'; }};
</script></body></html>"""
    out_html.write_text(doc, encoding="utf-8")
    return str(out_html)
