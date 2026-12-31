#!/usr/bin/env python3
"""VLM-guided + local vision model (YuNet + lightweight pose) landscape-to-portrait reframer.

VLM decides semantic intent per clip (`keep: auto|left|right|center|two_shot`, optional subtitle bottom trim);
local models refine static horizontal centering (eye-center alignment, anti half-face/back-of-head clipping,
two-person symmetry, no-face blurry-foreground fallback, same-camera & return-shot static alignment).
No unnecessary zoom-in and zero intra-shot panning.
"""

from __future__ import annotations

import argparse
import bisect
import json
import math
import statistics
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, Sequence

from _common import canvas_cover_aspect, has_tool, load_json, probe_media, resolve_source, run_cmd, save_json, slice_pan
from _vision import detect_faces_bgr_with_status, detect_persons_bgr

__all__ = [
    "compute_clip_focus",
    "detect_frame_subjects",
    "main",
    "reframe_timeline",
]


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(val)))


def _extract_bgr_frames(video: Path, timestamps: Sequence[float], *, crop: dict[str, Any] | None = None) -> tuple[list[Any], list[str]]:
    try:
        import cv2  # type: ignore[import-not-found]
    except ImportError as exc:
        return [], [f"vision_deps_missing: {exc}"]

    frames: list[Any] = []
    if not has_tool("ffmpeg"):
        return frames, ["ffmpeg_unavailable"]
    with tempfile.TemporaryDirectory(prefix="vr_reframe_") as tmp:
        for idx, ts in enumerate(timestamps):
            img_p = Path(tmp) / f"f_{idx}.jpg"
            res = run_cmd([
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                "-ss", f"{max(0.0, float(ts)):.4f}", "-i", str(video),
                "-frames:v", "1", "-q:v", "3", str(img_p),
            ])
            if res.returncode == 0 and img_p.is_file():
                arr = cv2.imread(str(img_p))
                if arr is not None:
                    if isinstance(crop, dict) and {"x", "y", "w", "h"} <= set(crop):
                        fh, fw = arr.shape[:2]
                        x0 = max(0, min(fw - 1, int(crop["x"])))
                        y0 = max(0, min(fh - 1, int(crop["y"])))
                        x1 = max(x0 + 1, min(fw, x0 + int(crop["w"])))
                        y1 = max(y0 + 1, min(fh, y0 + int(crop["h"])))
                        arr = arr[y0:y1, x0:x1]
                    frames.append(arr)
    return frames, ([] if frames else ["no_frames_decoded"])


def _sharpness_bands(frame_bgr: Any, bands: int = 5) -> list[float]:
    import cv2  # type: ignore[import-not-found]
    import numpy as np  # type: ignore[import-not-found]

    gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape[:2]
    # Focus on vertical middle band [14%..78%] to ignore top corner watermarks/logos and bottom burned-in subtitles.
    y0 = int(h * 0.14)
    y1 = max(y0 + 2, int(h * 0.78))
    roi = gray[y0:y1, :]
    bw = max(1, w // bands)
    scores: list[float] = []
    for i in range(bands):
        col = roi[:, i * bw: (w if i == bands - 1 else (i + 1) * bw)]
        lap = cv2.Laplacian(col, cv2.CV_64F)
        scores.append(round(float(np.var(lap)), 2))
    return scores


def detect_frame_subjects(
    frame_bgr: Any,
    *,
    allow_download: bool = True,
    score_threshold: float = 0.6,
) -> dict[str, Any]:
    """Run local YuNet face+landmark detector and ONNX Runtime YOLOX-s person detector on one BGR frame."""
    warnings: list[str] = []
    try:
        sharpness = _sharpness_bands(frame_bgr)
    except Exception as exc:  # noqa: BLE001
        sharpness = []
        warnings.append(f"sharpness_failed: {exc}")

    faces, f_warns = detect_faces_bgr_with_status(frame_bgr, allow_download=allow_download, score_threshold=score_threshold)
    persons, p_warns = detect_persons_bgr(frame_bgr, allow_download=allow_download)
    warnings.extend(f_warns)
    warnings.extend(p_warns)
    return {"faces": faces, "poses": persons, "sharpness_bands": sharpness, "warnings": list(dict.fromkeys(warnings))}


def _default_video_detector(
    video: Path,
    timestamps: Sequence[float],
    *,
    allow_download: bool = True,
    crop: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    frames, warns = _extract_bgr_frames(video, timestamps, crop=crop)
    if not frames:
        return [{"faces": [], "poses": [], "sharpness_bands": [], "warnings": warns}]
    return [detect_frame_subjects(fr, allow_download=allow_download) for fr in frames]


def _remap_det_to_crop(det: dict[str, Any], crop: dict[str, Any], src_w: int, src_h: int) -> dict[str, Any]:
    """Project full-source normalized detections into `crop`-local normalized `[0..1]` space."""
    if src_w <= 0 or src_h <= 0:
        return det
    cx0, cy0, cw, ch = float(crop["x"]) / src_w, float(crop["y"]) / src_h, float(crop["w"]) / src_w, float(crop["h"]) / src_h
    if cw <= 0 or ch <= 0:
        return det

    def _rx(v: float) -> float:
        return _clamp((v - cx0) / cw, 0.0, 1.0)

    def _ry(v: float) -> float:
        return _clamp((v - cy0) / ch, 0.0, 1.0)

    def _rbox(b: Sequence[float]) -> list[float] | None:
        x0, y0 = _rx(float(b[0])), _ry(float(b[1]))
        x1, y1 = _rx(float(b[0]) + float(b[2])), _ry(float(b[1]) + float(b[3]))
        return [round(x0, 4), round(y0, 4), round(x1 - x0, 4), round(y1 - y0, 4)] if (x1 > x0 and y1 > y0) else None

    faces_out = []
    for f in det.get("faces") or ():
        rb = _rbox(f["bbox"])
        if not rb:
            continue
        nf = dict(f, bbox=rb)
        if f.get("eye_center"):
            nf["eye_center"] = [round(_rx(float(f["eye_center"][0])), 4), round(_ry(float(f["eye_center"][1])), 4)]
        faces_out.append(nf)
    poses_out = []
    for p in det.get("poses") or ():
        rb = _rbox(p["bbox"])
        if not rb:
            continue
        np_ = dict(p, bbox=rb)
        if p.get("head_shoulder_x"):
            np_["head_shoulder_x"] = [round(_rx(float(p["head_shoulder_x"][0])), 4), round(_rx(float(p["head_shoulder_x"][1])), 4)]
        if p.get("head_y") is not None:
            np_["head_y"] = round(_ry(float(p["head_y"])), 4)
        poses_out.append(np_)
    return {**det, "faces": faces_out, "poses": poses_out}


def _face_area(face: dict[str, Any]) -> float:
    b = face["bbox"]
    return max(1e-6, float(b[2]) * float(b[3]))


def _face_eye_center(face: dict[str, Any]) -> tuple[float, float]:
    ec = face.get("eye_center")
    if ec and len(ec) == 2:
        return float(ec[0]), float(ec[1])
    b = face["bbox"]
    return float(b[0]) + float(b[2]) * 0.5, float(b[1]) + float(b[3]) * 0.38


def _select_target_faces(faces: Sequence[dict[str, Any]], keep: str) -> list[dict[str, Any]]:
    valid = [f for f in faces if float(f.get("score", 1.0)) >= 0.55]
    if not valid:
        return []
    if keep == "left":
        return [min(valid, key=lambda f: _face_eye_center(f)[0])]
    if keep == "right":
        return [max(valid, key=lambda f: _face_eye_center(f)[0])]
    if keep == "center":
        return [min(valid, key=lambda f: abs(_face_eye_center(f)[0] - 0.5))]
    by_area = sorted(valid, key=_face_area, reverse=True)
    if keep == "two_shot" and len(by_area) >= 2:
        return by_area[:2]
    # Auto: protect close-up two-shots when two faces have comparable prominence.
    if len(by_area) >= 2 and _face_area(by_area[1]) >= 0.55 * _face_area(by_area[0]):
        return by_area[:2]
    return [by_area[0]]


def _clamp_for_head_shoulder(cx: float, span_x: tuple[float, float], win_w: float, margin: float = 0.03) -> float:
    x0, x1 = span_x
    half = win_w / 2.0
    if (x1 - x0) + 2 * margin <= win_w:
        cx = max(cx, x1 + margin - half)
        cx = min(cx, x0 - margin + half)
    return _clamp(cx, half, 1.0 - half)


def compute_clip_focus(
    detections: Sequence[dict[str, Any]],
    *,
    aspect_ratio: float,
    src_aspect: float,
    semantic_hint: dict[str, Any] | None = None,
    fallback_focus: tuple[float, float] = (0.5, 0.38),
) -> dict[str, Any]:
    """Compute a single static `[cx, cy]` focus for a clip (no intra-shot pan, no unnecessary zoom)."""
    hint = semantic_hint or {}
    keep = str(hint.get("keep") or "auto").lower()
    win_w = min(1.0, max(0.1, float(aspect_ratio) / max(0.1, float(src_aspect))))
    half_w = win_w / 2.0

    cx_samples: list[float] = []
    cy_samples: list[float] = []
    warnings: list[str] = []
    mode = "fallback"

    for det in detections:
        warnings.extend(str(w) for w in (det.get("warnings") or ()))
        faces = det.get("faces") or ()
        poses = det.get("poses") or ()
        sharp_bands = det.get("sharpness_bands") or ()

        chosen = _select_target_faces(faces, keep)
        if len(chosen) == 2:
            f1, f2 = sorted(chosen, key=lambda f: _face_eye_center(f)[0])
            c1x, c1y = _face_eye_center(f1)
            c2x, c2y = _face_eye_center(f2)
            # Outer head-shoulder span including slight padding around both faces.
            left_edge = min(float(f1["bbox"][0]) - 0.12 * float(f1["bbox"][2]), c1x - 0.06)
            right_edge = max(float(f2["bbox"][0]) + 1.12 * float(f2["bbox"][2]), c2x + 0.06)
            if (right_edge - left_edge) <= win_w * 0.96:
                cx = _clamp((c1x + c2x) / 2.0, half_w, 1.0 - half_w)
                cy = _clamp((c1y + c2y) / 2.0 + 0.06, 0.25, 0.65)
                cx_samples.append(cx)
                cy_samples.append(cy)
                mode = "two_shot_symmetric"
                continue
            # Too wide for single portrait window: keep sharper / larger primary face & warn VLM to split.
            primary = max((f1, f2), key=lambda f: (_face_area(f) * max(1.0, float(f.get("sharpness", 10.0)))))
            chosen = [primary]
            warnings.append("two_shot_exceeds_portrait_width: kept primary face; consider splitting by speaker")

        if len(chosen) == 1:
            f = chosen[0]
            ex, ey = _face_eye_center(f)
            bx, by, bw, bh = (float(v) for v in f["bbox"])
            # Expand horizontally to protect back-of-head / shoulders / hand gestures near the subject.
            span_x = (max(0.0, bx - 0.35 * bw), min(1.0, bx + 1.35 * bw))
            for p in poses:
                px0, px1 = p.get("head_shoulder_x") or (p["bbox"][0], p["bbox"][0] + p["bbox"][2])
                if px0 - 0.05 <= ex <= px1 + 0.05:
                    span_x = (min(span_x[0], float(px0)), max(span_x[1], float(px1)))
            cx = _clamp_for_head_shoulder(ex, span_x, win_w)
            # Keep eyes in upper third while avoiding crown/chin cutoff.
            cy = _clamp(max(ey + 0.06, by + bh * 0.55), 0.28, 0.62)
            cx_samples.append(cx)
            cy_samples.append(cy)
            mode = "face_eye_centered"
            continue

        # No-face path: use sharp ONNX person/head-shoulder box; reject blurry foreground silhouettes via sharpness.
        if poses:
            best_p = max(poses, key=lambda p: float(p.get("score", 0.5)) * (max(1.0, float(p.get("sharpness", 20.0))) ** 0.35))
            px0, px1 = best_p.get("head_shoulder_x") or (best_p["bbox"][0], best_p["bbox"][0] + best_p["bbox"][2])
            pcx = _clamp_for_head_shoulder((float(px0) + float(px1)) / 2.0, (float(px0), float(px1)), win_w)
            pcy = _clamp(float(best_p.get("head_y", 0.36)) + 0.08, 0.28, 0.60)
            cx_samples.append(pcx)
            cy_samples.append(pcy)
            mode = "pose_head_shoulder"
        elif keep == "center":
            cx_samples.append(_clamp(0.5, half_w, 1.0 - half_w))
            cy_samples.append(fallback_focus[1])
            mode = "explicit_center_fallback"
        elif sharp_bands and max(sharp_bands) > 25.0:
            # Blurry-foreground fallback: pick sharpest interior/dominant band rather than edge blur.
            n_b = len(sharp_bands)
            best_i = max(range(n_b), key=lambda i: float(sharp_bands[i]))
            band_cx = (best_i + 0.5) / n_b
            cx_samples.append(_clamp(band_cx, half_w, 1.0 - half_w))
            cy_samples.append(fallback_focus[1])
            mode = "no_face_sharp_fallback"

    if cx_samples:
        final_cx = round(_clamp(statistics.median(cx_samples), half_w, 1.0 - half_w), 4)
        final_cy = round(_clamp(statistics.median(cy_samples), 0.25, 0.65), 4)
    else:
        final_cx, final_cy = round(fallback_focus[0], 4), round(fallback_focus[1], 4)

    return {
        "focus": [final_cx, final_cy],
        "mode": mode,
        "warnings": list(dict.fromkeys(warnings)),
    }


def _cuts_by_source(probe_path: str | Path | None, timeline: dict[str, Any]) -> dict[str, list[float]]:
    if not probe_path:
        return {}
    rows = (load_json(probe_path) or {}).get("sources") or []
    by_name = {Path(str(r.get("path", ""))).name: [float(c) for c in (r.get("cuts") or ())] for r in rows if r.get("path")}
    return {
        sid: by_name[Path(str(raw)).name]
        for sid, raw in (timeline.get("sources") or {}).items()
        if Path(str(raw)).name in by_name
    }


def _shot_bucket(cuts: Sequence[float], t: float) -> int:
    return bisect.bisect_right(cuts, t) if cuts else -1


def _split_clips_on_native_cuts(video: list[dict[str, Any]], cuts_map: dict[str, list[float]], *, min_sub_dur: float = 0.6) -> tuple[list[dict[str, Any]], int]:
    out: list[dict[str, Any]] = []
    splits = 0
    for clip in video:
        hint = clip.get("reframe_hint") or {}
        if bool(clip.get("locked")) or bool(hint.get("locked")):
            out.append(clip)
            continue
        sref, c_in, c_out = str(clip["source"]), float(clip["in"]), float(clip["out"])
        pts = [c_in]
        for c in sorted(cuts_map.get(sref, ())):
            if c - pts[-1] >= min_sub_dur and c_out - c >= min_sub_dur:
                pts.append(c)
        if len(pts) == 1:
            out.append(clip)
            continue
        pts.append(c_out)
        base_id = str(clip.get("id") or "clip")
        base_ain = float(clip["audio_in"]) if clip.get("audio_in") is not None else None
        for k in range(len(pts) - 1):
            sub = json.loads(json.dumps(clip))
            sub["id"] = f"{base_id}_s{k + 1}"
            sub["in"], sub["out"] = round(pts[k], 4), round(pts[k + 1], 4)
            spd = float(clip.get("speed") or 1.0)
            slice_pan(sub, (c_out - c_in) / spd, (pts[k] - c_in) / spd, (pts[k + 1] - c_in) / spd)
            if base_ain is not None:
                sub["audio_in"] = round(base_ain + (pts[k] - c_in), 4)
            if k > 0:
                sub.pop("same_camera_join", None)
            out.append(sub)
        splits += len(pts) - 2
    return out, splits


def reframe_timeline(
    timeline: dict[str, Any],
    *,
    base_dir: Path | None = None,
    probe_path: str | Path | None = None,
    trim_bottom_ratio: float = 0.0,
    samples_per_clip: int = 3,
    allow_download: bool = True,
    split_on_cuts: bool = False,
    detector_fn: Callable[[Path, Sequence[float]], list[dict[str, Any]]] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Refine static per-clip portrait `focus` (and optional subtitle-only bottom trim crop) across timeline.json."""
    tl = json.loads(json.dumps(timeline))
    aspect = canvas_cover_aspect(tl)
    if aspect is None:
        cw = float((tl.get("canvas") or {}).get("width") or 1080)
        ch = float((tl.get("canvas") or {}).get("height") or 1440)
        aspect = cw / max(1.0, ch)

    cuts_map = _cuts_by_source(probe_path, tl)
    splits_applied = 0
    if split_on_cuts and cuts_map:
        tl["video"], splits_applied = _split_clips_on_native_cuts(list(tl.get("video") or ()), cuts_map)

    src_info: dict[str, dict[str, Any]] = {}
    clip_results: list[dict[str, Any]] = []
    top_warnings: list[str] = []

    for idx, clip in enumerate(tl.get("video") or ()):
        sref = str(clip["source"])
        spath = resolve_source(tl, sref, base_dir)
        if sref not in src_info:
            src_info[sref] = probe_media(spath) if spath.is_file() else {"width": 1920, "height": 1080}
        raw_w = int(src_info[sref].get("width") or 1920)
        raw_h = int(src_info[sref].get("height") or 1080)
        sw, eff_h = raw_w, raw_h

        hint = dict(clip.get("reframe_hint") or {})
        c_in, c_out = float(clip["in"]), float(clip["out"])
        if bool(clip.get("locked")) or bool(hint.get("locked")):
            kept_f = list(clip["focus"]) if isinstance(clip.get("focus"), list) and len(clip["focus"]) == 2 else [0.5, 0.38]
            clip_results.append({
                "index": idx, "clip_id": clip.get("id", f"v{idx + 1}"), "source": sref,
                "shot": _shot_bucket(cuts_map.get(sref, ()), (c_in + c_out) / 2.0),
                "same_camera_join": bool(clip.get("same_camera_join")), "locked": True,
                "keep": str(hint.get("keep") or "auto"), "focus": kept_f, "mode": "locked", "warnings": [],
            })
            continue

        trim_b = float(hint.get("crop_bottom", trim_bottom_ratio))
        if trim_b > 0.0 and not clip.get("crop"):
            eff_h = max(2, int(round(raw_h * (1.0 - min(0.35, trim_b)))) // 2 * 2)
            clip["crop"] = {"x": 0, "y": 0, "w": raw_w, "h": eff_h}
        elif clip.get("crop"):
            sw, eff_h = int(clip["crop"]["w"]), int(clip["crop"]["h"])

        n_samp = max(1, int(samples_per_clip))
        ts = [round(c_in + (c_out - c_in) * (k + 0.5) / n_samp, 4) for k in range(n_samp)]
        active_crop = clip.get("crop") if isinstance(clip.get("crop"), dict) else None
        if detector_fn is not None:
            dets = detector_fn(spath, ts)
            if active_crop:
                dets = [_remap_det_to_crop(d, active_crop, raw_w, raw_h) for d in dets]
        else:
            dets = _default_video_detector(spath, ts, allow_download=allow_download, crop=active_crop)

        prev_f = tuple(clip["focus"]) if isinstance(clip.get("focus"), list) and len(clip["focus"]) == 2 else (0.5, 0.38)
        res = compute_clip_focus(dets, aspect_ratio=aspect, src_aspect=sw / max(1.0, float(eff_h)), semantic_hint=hint, fallback_focus=prev_f)
        clip_warns = list(res["warnings"])
        inner_cuts = [round(c, 3) for c in cuts_map.get(sref, ()) if c_in + 0.15 < c < c_out - 0.15]
        if inner_cuts and not split_on_cuts:
            clip_warns.append(f"clip_spans_native_cut: internal cut(s) at {inner_cuts}; re-run with --split-on-cuts or split manually")
        top_warnings.extend(clip_warns)
        clip["focus"] = res["focus"]
        clip_results.append({
            "index": idx, "clip_id": clip.get("id", f"v{idx + 1}"), "source": sref,
            "shot": _shot_bucket(cuts_map.get(sref, ()), (c_in + c_out) / 2.0),
            "same_camera_join": bool(clip.get("same_camera_join")), "locked": False,
            "keep": str(hint.get("keep") or "auto"),
            "focus": list(res["focus"]), "mode": res["mode"], "warnings": clip_warns,
        })

    # Same-camera jump-cut & cross-cut return static alignment (skip locked clips).
    groups: dict[tuple[Any, ...], list[int]] = {}
    last_group_key: tuple[Any, ...] | None = None
    for row in clip_results:
        if row.get("locked"):
            last_group_key = None
            continue
        if row["same_camera_join"] and last_group_key is not None:
            gkey = last_group_key
        elif row["shot"] >= 0:
            gkey = ("shot", row["source"], row["shot"], row["keep"])
        else:
            gkey = ("bin", row["source"], row["keep"], int(math.floor(row["focus"][0] / 0.16)))
        groups.setdefault(gkey, []).append(row["index"])
        last_group_key = gkey

    aligned_groups = 0
    for indices in groups.values():
        if len(indices) < 2:
            continue
        xs = [clip_results[i]["focus"][0] for i in indices]
        ys = [clip_results[i]["focus"][1] for i in indices]
        if max(xs) - min(xs) <= 0.12 or any(clip_results[i]["same_camera_join"] for i in indices):
            locked = [round(statistics.median(xs), 4), round(statistics.median(ys), 4)]
            for i in indices:
                tl["video"][i]["focus"] = list(locked)
                clip_results[i]["focus"] = list(locked)
                clip_results[i]["aligned_static"] = True
            aligned_groups += 1

    return tl, {
        "aspect_ratio": round(aspect, 4), "aligned_groups": aligned_groups,
        "splits_applied": splits_applied, "warnings": list(dict.fromkeys(top_warnings)), "clips": clip_results,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Refine static portrait focus on timeline.json using YuNet + ONNX YOLOX-s.")
    parser.add_argument("timeline", help="Input timeline.json path.")
    parser.add_argument("--probe", help="Optional probe.json path for same-shot alignment & native cut checks.")
    parser.add_argument("--trim-bottom", type=float, default=0.0, help="Optional bottom crop ratio (0..0.35) only to strip burned-in subtitles.")
    parser.add_argument("--samples", type=int, default=3, help="Frames sampled per clip for static median focus.")
    parser.add_argument("--split-on-cuts", action="store_true", help="Split clips that span interior native cuts from --probe so each shot frames independently.")
    parser.add_argument("--no-download", action="store_true", help="Do not download missing ONNX model weights.")
    parser.add_argument("--out", help="Output timeline.json path (defaults to input path).")
    parser.add_argument("--report", help="Optional report JSON path.")
    args = parser.parse_args(argv)

    tl_path = Path(args.timeline).resolve()
    reframed, report = reframe_timeline(
        load_json(tl_path), base_dir=tl_path.parent, probe_path=args.probe,
        trim_bottom_ratio=args.trim_bottom, samples_per_clip=args.samples,
        allow_download=not args.no_download, split_on_cuts=args.split_on_cuts,
    )
    save_json(args.out or tl_path, reframed)
    for w in report.get("warnings") or ():
        sys.stderr.write(f"reframe warning: {w}\n")
    if args.report:
        save_json(args.report, report)
    else:
        sys.stdout.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
