"""Shared lightweight local vision helpers (YuNet face/landmark detection & safe text placement).

Stdlib-only at import time; lazily imports `cv2` so isolated module imports never require heavy deps.
"""

from __future__ import annotations

import math
import tempfile
from pathlib import Path
from typing import Any, Sequence

from _common import has_tool, parse_focus, probe_media, resolve_source, run_cmd, timeline_video_spans
from _models import ensure_model

__all__ = [
    "choose_safe_text_rect",
    "detect_faces_bgr",
    "detect_faces_in_video",
    "detect_timeline_faces_at",
    "extract_bgr_frame",
    "map_source_box_to_canvas",
]


def extract_bgr_frame(video_path: str | Path, t_s: float) -> Any | None:
    """Decode one BGR frame at `t_s` via ffmpeg + OpenCV; returns None if cv2/ffmpeg unavailable."""
    try:
        import cv2  # type: ignore[import-not-found]
    except ImportError:
        return None
    if not has_tool("ffmpeg"):
        return None
    with tempfile.TemporaryDirectory(prefix="vr_vis_") as tmp:
        img_p = Path(tmp) / "f.jpg"
        res = run_cmd([
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-ss", f"{max(0.0, float(t_s)):.4f}", "-i", str(video_path),
            "-frames:v", "1", "-q:v", "3", str(img_p),
        ])
        if res.returncode == 0 and img_p.is_file():
            return cv2.imread(str(img_p))
    return None


def detect_faces_bgr(
    frame_bgr: Any,
    *,
    allow_download: bool = True,
    score_threshold: float = 0.6,
) -> list[dict[str, Any]]:
    """Detect normalized `[0..1]` faces + eye/mouth landmarks using cached OpenCV Zoo YuNet."""
    if frame_bgr is None:
        return []
    try:
        import cv2  # type: ignore[import-not-found]
    except ImportError:
        return []
    h, w = frame_bgr.shape[:2]
    if h <= 0 or w <= 0:
        return []
    try:
        if hasattr(cv2, "utils") and hasattr(cv2.utils, "logging"):
            cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_ERROR)
        yunet_path = ensure_model("yunet", allow_download=allow_download)
        det = cv2.FaceDetectorYN.create(str(yunet_path), "", (w, h), score_threshold, 0.3, 50)
        _ok, raw = det.detect(frame_bgr)
    except Exception:  # noqa: BLE001
        return []
    if raw is None:
        return []
    out: list[dict[str, Any]] = []
    for row in raw:
        x, y, bw, bh = float(row[0]) / w, float(row[1]) / h, float(row[2]) / w, float(row[3]) / h
        re_x, re_y = float(row[4]) / w, float(row[5]) / h
        le_x, le_y = float(row[6]) / w, float(row[7]) / h
        rm_x, rm_y = float(row[10]) / w, float(row[11]) / h
        lm_x, lm_y = float(row[12]) / w, float(row[13]) / h
        mouth_w = math.hypot(lm_x - rm_x, lm_y - rm_y)
        out.append({
            "bbox": [round(x, 4), round(y, 4), round(bw, 4), round(bh, 4)],
            "score": round(float(row[14]), 4),
            "eyes": [[round(re_x, 4), round(re_y, 4)], [round(le_x, 4), round(le_y, 4)]],
            "mouth": [[round(rm_x, 4), round(rm_y, 4)], [round(lm_x, 4), round(lm_y, 4)]],
            "eye_center": [round((re_x + le_x) / 2.0, 4), round((re_y + le_y) / 2.0, 4)],
            "mouth_width_ratio": round(mouth_w / max(1e-4, bw), 4),
        })
    return out


def detect_faces_in_video(
    video_path: str | Path,
    timestamps: Sequence[float],
    *,
    allow_download: bool = True,
    score_threshold: float = 0.6,
) -> list[list[dict[str, Any]]]:
    """Run YuNet face detection at each timestamp; gracefully returns empty lists if cv2 missing."""
    return [
        detect_faces_bgr(extract_bgr_frame(video_path, t), allow_download=allow_download, score_threshold=score_threshold)
        for t in timestamps
    ]


def map_source_box_to_canvas(
    box: Sequence[float],
    src_w: int,
    src_h: int,
    canvas_w: int,
    canvas_h: int,
    *,
    crop: dict[str, Any] | None = None,
    fit: str = "cover",
    focus: Any = None,
) -> list[float] | None:
    """Project a normalized source `[x, y, w, h]` box through optional crop & cover/contain into canvas `[0..1]`."""
    bx, by, bw, bh = float(box[0]) * src_w, float(box[1]) * src_h, float(box[2]) * src_w, float(box[3]) * src_h
    if crop:
        cx0, cy0, cw0, ch0 = float(crop["x"]), float(crop["y"]), float(crop["w"]), float(crop["h"])
        bx, by, src_w_f, src_h_f = bx - cx0, by - cy0, cw0, ch0
    else:
        src_w_f, src_h_f = float(src_w), float(src_h)
    if src_w_f <= 0 or src_h_f <= 0 or canvas_w <= 0 or canvas_h <= 0:
        return None
    if fit == "cover":
        scale = max(canvas_w / src_w_f, canvas_h / src_h_f)
        sw, sh = src_w_f * scale, src_h_f * scale
        fx, fy = parse_focus(focus) or (0.5, 0.5)
        ox = min(max(0.0, sw * fx - canvas_w / 2.0), max(0.0, sw - canvas_w))
        oy = min(max(0.0, sh * fy - canvas_h / 2.0), max(0.0, sh - canvas_h))
        nx, ny, nw, nh = (bx * scale - ox) / canvas_w, (by * scale - oy) / canvas_h, (bw * scale) / canvas_w, (bh * scale) / canvas_h
    else:
        scale = min(canvas_w / src_w_f, canvas_h / src_h_f)
        ox, oy = (canvas_w - src_w_f * scale) / 2.0, (canvas_h - src_h_f * scale) / 2.0
        nx, ny, nw, nh = (bx * scale + ox) / canvas_w, (by * scale + oy) / canvas_h, (bw * scale) / canvas_w, (bh * scale) / canvas_h
    x0, y0 = max(0.0, nx), max(0.0, ny)
    x1, y1 = min(1.0, nx + nw), min(1.0, ny + nh)
    if x1 <= x0 or y1 <= y0:
        return None
    return [round(x0, 4), round(y0, 4), round(x1 - x0, 4), round(y1 - y0, 4)]


def detect_timeline_faces_at(
    timeline: dict[str, Any],
    t_s: float,
    *,
    base_dir: Path | None = None,
    allow_download: bool = True,
) -> list[list[float]]:
    """Return normalized canvas `[x, y, w, h]` face boxes at timeline timestamp `t_s`."""
    spans, _ = timeline_video_spans(timeline)
    span = next((sp for sp in spans if sp["timeline_start"] <= t_s <= sp["timeline_end"]), None)
    if span is None:
        return []
    spath = resolve_source(timeline, span["source"], base_dir)
    if not spath.is_file():
        return []
    sinfo = probe_media(spath)
    sw, sh = int(sinfo.get("width") or 1920), int(sinfo.get("height") or 1080)
    canvas = timeline.get("canvas") or {}
    cw, ch = int(canvas.get("width") or sw), int(canvas.get("height") or sh)
    fit = str((canvas.get("viewport") or {}).get("fit") or "contain")
    src_t = span["in"] + (t_s - span["timeline_start"]) * span["speed"]
    faces = detect_faces_bgr(extract_bgr_frame(spath, src_t), allow_download=allow_download)
    mapped: list[list[float]] = []
    for f in faces:
        proj = map_source_box_to_canvas(
            f["bbox"], sw, sh, cw, ch, crop=span["clip"].get("crop"), fit=fit, focus=span["clip"].get("focus"),
        )
        if proj:
            mapped.append(proj)
    return mapped


def _iou_area(a: dict[str, float], b: dict[str, float]) -> float:
    x0, y0 = max(a["x"], b["x"]), max(a["y"], b["y"])
    x1, y1 = min(a["x"] + a["w"], b["x"] + b["w"]), min(a["y"] + a["h"], b["y"] + b["h"])
    return max(0.0, x1 - x0) * max(0.0, y1 - y0)


def choose_safe_text_rect(
    kind: str,
    face_boxes: Sequence[Sequence[float]] = (),
    safe_y: Sequence[float] | None = None,
    occupied_rects: Sequence[dict[str, float]] = (),
    *,
    preferred_side: str = "auto",
) -> dict[str, Any]:
    """Choose a generic kinetic-text rect avoiding faces (eyes/mouth), bottom subtitles, and peer overlays."""
    sub_top = float(safe_y[0]) if (isinstance(safe_y, (list, tuple)) and len(safe_y) == 2) else 0.74
    sub_limit = max(0.32, sub_top - 0.03)
    size_by_kind = {
        "keyword_pop": (0.48, 0.13),
        "emphasis": (0.54, 0.14),
        "chapter_card": (0.58, 0.125),
    }
    rw, rh = size_by_kind.get(kind, (0.48, 0.11))
    above_sub_y = max(0.08, round(sub_limit - rh, 4))

    candidates = [
        ("top_left", {"x": 0.06, "y": 0.08, "w": rw, "h": rh}),
        ("top_right", {"x": round(0.94 - rw, 4), "y": 0.08, "w": rw, "h": rh}),
        ("top_center", {"x": round((1.0 - rw) / 2.0, 4), "y": 0.07, "w": rw, "h": rh}),
        ("above_sub_left", {"x": 0.06, "y": above_sub_y, "w": rw, "h": rh}),
        ("above_sub_right", {"x": round(0.94 - rw, 4), "y": above_sub_y, "w": rw, "h": rh}),
        ("above_sub_center", {"x": round((1.0 - rw) / 2.0, 4), "y": above_sub_y, "w": rw, "h": rh}),
    ]
    if preferred_side == "right":
        candidates.sort(key=lambda item: (0 if "right" in item[0] else 1))
    elif preferred_side == "left":
        candidates.sort(key=lambda item: (0 if "left" in item[0] else 1))
    elif kind == "chapter_card":
        candidates.sort(key=lambda item: (0 if "top_left" in item[0] or "top_center" in item[0] else 1))

    # Pad face boxes generously so text never touches eyes, crown, or mouth.
    padded_faces = [
        {"x": max(0.0, float(b[0]) - 0.03), "y": max(0.0, float(b[1]) - 0.04),
         "w": min(1.0, float(b[2]) + 0.06), "h": min(1.0, float(b[3]) + 0.08)}
        for b in face_boxes if len(b) == 4
    ]
    sub_rect = {"x": 0.0, "y": sub_top, "w": 1.0, "h": max(0.02, 1.0 - sub_top)}

    best_slot, best_rect, best_cost, best_face_ov, best_sub_ov = candidates[0][0], candidates[0][1], 1e9, 0.0, 0.0
    for slot_name, rect in candidates:
        face_ov = sum(_iou_area(rect, fb) for fb in padded_faces)
        sub_ov = _iou_area(rect, sub_rect)
        peer_ov = sum(_iou_area(rect, oc) for oc in occupied_rects if isinstance(oc, dict) and {"x", "y", "w", "h"} <= set(oc))
        cost = face_ov * 100.0 + sub_ov * 200.0 + peer_ov * 40.0
        if cost < best_cost - 1e-9:
            best_slot, best_rect, best_cost, best_face_ov, best_sub_ov = slot_name, rect, cost, face_ov, sub_ov
    return {
        "slot": best_slot,
        "rect": best_rect,
        "face_clear": best_face_ov < 1e-4,
        "subtitle_clear": best_sub_ov < 1e-4,
    }
