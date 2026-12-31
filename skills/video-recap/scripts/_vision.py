"""Shared lightweight local vision helpers (YuNet face/landmark detection & safe text placement).

Stdlib-only at import time; lazily imports `cv2` so isolated module imports never require heavy deps.
"""

from __future__ import annotations

import math
import statistics
import tempfile
from pathlib import Path
from typing import Any, Sequence

from _common import has_tool, parse_focus, parse_pan, probe_media, resolve_source, run_cmd, timeline_video_spans
from _models import ensure_model

__all__ = [
    "build_transitions_preview",
    "choose_safe_text_rect",
    "cut_sheet", "scan_frame_changes", "short_visual_runs",
    "detect_faces_bgr_with_status",
    "detect_persons_bgr",
    "detect_timeline_faces_at",
    "extract_bgr_frame",
    "map_source_box_to_canvas",
    "probe_video_faces", "span_edge_focus",
]

_YOLOX_SESSIONS: dict[str, Any] = {}
_YOLOX_GRID_CACHE: tuple[Any, Any] | None = None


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


def detect_faces_bgr_with_status(
    frame_bgr: Any,
    *,
    allow_download: bool = True,
    score_threshold: float = 0.6,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Detect normalized `[0..1]` faces + eye/mouth landmarks using cached OpenCV Zoo YuNet; return `(faces, warnings)`."""
    if frame_bgr is None:
        return [], ["frame_unavailable"]
    try:
        import cv2  # type: ignore[import-not-found]
    except ImportError:
        return [], ["yunet_unavailable: opencv-python-headless (cv2) not installed"]
    h, w = frame_bgr.shape[:2]
    if h <= 0 or w <= 0:
        return [], ["invalid_frame_dimensions"]
    try:
        if hasattr(cv2, "utils") and hasattr(cv2.utils, "logging"):
            cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_ERROR)
        yunet_path = ensure_model("yunet", allow_download=allow_download)
        det = cv2.FaceDetectorYN.create(str(yunet_path), "", (w, h), score_threshold, 0.3, 50)
        _ok, raw = det.detect(frame_bgr)
    except Exception as exc:  # noqa: BLE001
        return [], [f"yunet_inference_failed: {exc}"]
    if raw is None:
        return [], []
    out: list[dict[str, Any]] = []
    for row in raw:
        x, y, bw, bh = float(row[0]) / w, float(row[1]) / h, float(row[2]) / w, float(row[3]) / h
        re_x, re_y = float(row[4]) / w, float(row[5]) / h
        le_x, le_y = float(row[6]) / w, float(row[7]) / h
        rm_x, rm_y = float(row[10]) / w, float(row[11]) / h
        lm_x, lm_y = float(row[12]) / w, float(row[13]) / h
        mouth_w = math.hypot(lm_x - rm_x, lm_y - rm_y)
        ix0, iy0 = max(0, int(row[0])), max(0, int(row[1]))
        ix1, iy1 = min(w, int(row[0] + row[2])), min(h, int(row[1] + row[3]))
        f_roi = frame_bgr[iy0:iy1, ix0:ix1]
        f_sharp = float(cv2.Laplacian(cv2.cvtColor(f_roi, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var()) if f_roi.size > 0 else 0.0
        out.append({
            "bbox": [round(x, 4), round(y, 4), round(bw, 4), round(bh, 4)],
            "score": round(float(row[14]), 4),
            "eyes": [[round(re_x, 4), round(re_y, 4)], [round(le_x, 4), round(le_y, 4)]],
            "mouth": [[round(rm_x, 4), round(rm_y, 4)], [round(lm_x, 4), round(lm_y, 4)]],
            "eye_center": [round((re_x + le_x) / 2.0, 4), round((re_y + le_y) / 2.0, 4)],
            "mouth_width_ratio": round(mouth_w / max(1e-4, bw), 4),
            "sharpness": round(f_sharp, 2),
        })
    return out, []


def _yolox_grids_strides(np_mod: Any) -> tuple[Any, Any]:
    global _YOLOX_GRID_CACHE
    if _YOLOX_GRID_CACHE is None:
        grids, strides = [], []
        for st in (8, 16, 32):
            g = 640 // st
            xv, yv = np_mod.meshgrid(np_mod.arange(g), np_mod.arange(g))
            grids.append(np_mod.stack((xv, yv), 2).reshape(-1, 2))
            strides.append(np_mod.full((g * g, 1), st, dtype=np_mod.float32))
        _YOLOX_GRID_CACHE = (np_mod.concatenate(grids, 0).astype(np_mod.float32), np_mod.concatenate(strides, 0))
    return _YOLOX_GRID_CACHE


def _nms_xyxy(boxes: Any, scores: Any, iou_thr: float) -> list[int]:
    order = scores.argsort()[::-1]
    keep: list[int] = []
    while order.size > 0:
        i = int(order[0])
        keep.append(i)
        if order.size == 1:
            break
        rest = order[1:]
        xx0, yy0 = boxes[rest, 0].clip(min=boxes[i, 0]), boxes[rest, 1].clip(min=boxes[i, 1])
        xx1, yy1 = boxes[rest, 2].clip(max=boxes[i, 2]), boxes[rest, 3].clip(max=boxes[i, 3])
        inter = (xx1 - xx0).clip(min=0.0) * (yy1 - yy0).clip(min=0.0)
        area_i = max(1e-6, float((boxes[i, 2] - boxes[i, 0]) * (boxes[i, 3] - boxes[i, 1])))
        areas = ((boxes[rest, 2] - boxes[rest, 0]) * (boxes[rest, 3] - boxes[rest, 1])).clip(min=1e-6)
        order = rest[(inter / (area_i + areas - inter)) <= iou_thr]
    return keep


def detect_persons_bgr(
    frame_bgr: Any,
    *,
    allow_download: bool = True,
    score_threshold: float = 0.45,
    nms_iou: float = 0.45,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Run ONNX Runtime YOLOX-s person detection (COCO class 0); return `(persons, warnings)` without silent swallowing."""
    if frame_bgr is None:
        return [], ["frame_unavailable"]
    try:
        import cv2  # type: ignore[import-not-found]
        import numpy as np  # type: ignore[import-not-found]
        import onnxruntime as ort  # type: ignore[import-not-found]
    except ImportError as exc:
        return [], [f"yolox_s_unavailable: {exc}"]
    h, w = frame_bgr.shape[:2]
    if h <= 0 or w <= 0:
        return [], ["invalid_frame_dimensions"]
    try:
        model_p = str(ensure_model("yolox_s", allow_download=allow_download))
        sess = _YOLOX_SESSIONS.get(model_p)
        if sess is None:
            sess = ort.InferenceSession(model_p, providers=["CPUExecutionProvider"])
            _YOLOX_SESSIONS[model_p] = sess
        scale = min(640.0 / h, 640.0 / w)
        nw, nh = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
        canvas: np.ndarray = np.full((640, 640, 3), 114.0, dtype=np.float32)
        canvas[:nh, :nw] = cv2.resize(frame_bgr, (nw, nh)).astype(np.float32)
        in_name = sess.get_inputs()[0].name
        raw = sess.run(None, {in_name: canvas.transpose(2, 0, 1)[None, ...]})[0][0]
    except Exception as exc:  # noqa: BLE001
        return [], [f"yolox_s_inference_failed: {exc}"]

    grids, strides = _yolox_grids_strides(np)
    scores = raw[:, 4] * raw[:, 5]
    mask = scores >= float(score_threshold)
    if not bool(np.any(mask)):
        return [], []
    sel = raw[mask]
    sel_scores = scores[mask]
    cxy = (sel[:, :2] + grids[mask]) * strides[mask] / scale
    wh = np.exp(sel[:, 2:4]) * strides[mask] / scale
    x0 = np.clip(cxy[:, 0] - wh[:, 0] / 2.0, 0.0, float(w))
    y0 = np.clip(cxy[:, 1] - wh[:, 1] / 2.0, 0.0, float(h))
    x1 = np.clip(cxy[:, 0] + wh[:, 0] / 2.0, 0.0, float(w))
    y1 = np.clip(cxy[:, 1] + wh[:, 1] / 2.0, 0.0, float(h))
    xyxy = np.stack((x0, y0, x1, y1), axis=1)
    out: list[dict[str, Any]] = []
    for k in _nms_xyxy(xyxy, sel_scores, nms_iou):
        bx0, by0, bx1, by1 = float(xyxy[k, 0]), float(xyxy[k, 1]), float(xyxy[k, 2]), float(xyxy[k, 3])
        if bx1 - bx0 < 4.0 or by1 - by0 < 4.0:
            continue
        roi = frame_bgr[int(by0):max(int(by0) + 1, int(by1)), int(bx0):max(int(bx0) + 1, int(bx1))]
        sharp = float(cv2.Laplacian(cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var()) if roi.size > 0 else 0.0
        nx0, ny0, nw_n, nh_n = bx0 / w, by0 / h, (bx1 - bx0) / w, (by1 - by0) / h
        out.append({
            "bbox": [round(nx0, 4), round(ny0, 4), round(nw_n, 4), round(nh_n, 4)],
            "head_shoulder_x": [round(nx0, 4), round(min(1.0, nx0 + nw_n), 4)],
            "head_y": round(min(1.0, ny0 + nh_n * 0.18), 4),
            "score": round(float(sel_scores[k]), 4),
            "sharpness": round(sharp, 2),
        })
    return out, []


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
    faces, _ = detect_faces_bgr_with_status(extract_bgr_frame(spath, src_t), allow_download=allow_download)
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


def _norm_avoid_rect(item: Any) -> dict[str, float] | None:
    if isinstance(item, dict) and {"x", "y", "w", "h"} <= set(item):
        return {k: float(item[k]) for k in ("x", "y", "w", "h")}
    if isinstance(item, (list, tuple)) and len(item) == 4:
        return {"x": float(item[0]), "y": float(item[1]), "w": float(item[2]), "h": float(item[3])}
    return None


def choose_safe_text_rect(
    kind: str,
    face_boxes: Sequence[Sequence[float]] = (),
    safe_y: Sequence[float] | None = None,
    occupied_rects: Sequence[dict[str, float]] = (),
    *,
    preferred_side: str = "auto",
    avoid_rects: Sequence[Any] = (),
) -> dict[str, Any]:
    """Choose a generic kinetic-text rect avoiding faces (eyes/mouth), bottom subtitles, logos/avoid_rects, and peers."""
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
    explicit_avoids = [r for r in (_norm_avoid_rect(a) for a in avoid_rects) if r is not None]
    # Mild default corner-logo penalty for outer 5% corners (broadcast watermarks / platform marks).
    corner_zones = (
        {"x": 0.0, "y": 0.0, "w": 0.05, "h": 0.05}, {"x": 0.95, "y": 0.0, "w": 0.05, "h": 0.05},
        {"x": 0.0, "y": 0.95, "w": 0.05, "h": 0.05}, {"x": 0.95, "y": 0.95, "w": 0.05, "h": 0.05},
    )

    best_slot, best_rect, best_cost, best_face_ov, best_sub_ov, best_avoid_ov = candidates[0][0], candidates[0][1], 1e9, 0.0, 0.0, 0.0
    for slot_name, rect in candidates:
        face_ov = sum(_iou_area(rect, fb) for fb in padded_faces)
        sub_ov = _iou_area(rect, sub_rect)
        peer_ov = sum(_iou_area(rect, oc) for oc in occupied_rects if isinstance(oc, dict) and {"x", "y", "w", "h"} <= set(oc))
        avoid_ov = sum(_iou_area(rect, av) for av in explicit_avoids)
        corner_ov = sum(_iou_area(rect, cz) for cz in corner_zones)
        cost = face_ov * 100.0 + sub_ov * 200.0 + avoid_ov * 120.0 + peer_ov * 40.0 + corner_ov * 10.0
        if cost < best_cost - 1e-9:
            best_slot, best_rect, best_cost, best_face_ov, best_sub_ov, best_avoid_ov = slot_name, rect, cost, face_ov, sub_ov, avoid_ov
    return {
        "slot": best_slot,
        "rect": best_rect,
        "face_clear": best_face_ov < 1e-4,
        "subtitle_clear": best_sub_ov < 1e-4,
        "avoid_clear": best_avoid_ov < 1e-4,
    }


def short_visual_runs(scores: Sequence[float], fps: float, edits: Sequence[int]) -> list[tuple[int, int, str]]:
    """Return half-open frame ranges. scores[n] compares frames n-1 and n."""
    radius = max(2, min(8, round(fps * 0.135)))
    peaks = []
    for n, score in enumerate(scores):
        if n == 0 or score < 18:
            continue
        # Adjacent peaks must survive: a one-frame insert has no quiet frame between its edges.
        nearby = [*scores[max(1, n - 7):n], *scores[n + 1:n + 8]]
        if score >= 3 * statistics.median(nearby or [0]) + 6:
            peaks.append(n)
    runs: list[tuple[int, int, str]] = []
    paired: set[int] = set()
    for a, b in zip(peaks, peaks[1:]):
        if b - a <= radius:
            runs.append((a, b, "rendered_flash"))
            paired.update((a, b))
    # A single nearby cut can be normal motion or a deliberate split in a continuous shot.
    # Suppress offsets next to a correctly aligned peak or an already reported insert.
    aligned = set(peaks)
    for edge in edits:
        if edge in aligned:
            continue
        near = [n for n in range(edge - radius, edge + radius + 1) if n in aligned]
        if near:
            n = min(near, key=lambda x: abs(x - edge))
            if n not in paired:
                runs.append((min(n, edge), max(n, edge), "rendered_cut_offset"))
    return sorted(set(runs))


def scan_frame_changes(media: Path, fps: float, edits: Sequence[int], duration: float):
    """Measure every decoded transition, keeping only one luma delta per frame."""
    vf = ("crop=iw:ih*0.8:0:ih*0.05,scale=80:48,format=yuv420p,tblend=all_mode=difference,"
          "signalstats,metadata=print:key=lavfi.signalstats.YAVG:file=-")
    result = run_cmd(["ffmpeg", "-v", "error", "-i", str(media), "-map", "0:v:0", "-vf", vf,
                      "-f", "null", "-"], timeout=max(60, duration), check=True)
    scores = [0.0] + [float(line.split("=")[1]) for line in result.stdout.splitlines()
                      if line.startswith("lavfi.signalstats.YAVG=")]
    if len(scores) <= 1:
        raise ValueError("no frame differences returned")
    return len(scores), short_visual_runs(scores, fps, edits)


def cut_sheet(media: Path, fps: float, first: int, end: int, total: int, directory: Path) -> Path:
    """Show the candidate with context. Seek just before the first required CFR frame."""
    start = max(0, first - 3)
    count = min(total, end + 3) - start
    path = directory / f"cut_{first:07d}_{end:07d}.jpg"
    directory.mkdir(parents=True, exist_ok=True)
    vf = (f"scale=144:-2,drawbox=color=orange:thickness=4:enable='between(n,{first-start},{end-start-1})',"
          f"tile={count}x1:padding=2")
    run_cmd(["ffmpeg", "-v", "error", "-y", "-ss", f"{max(0, start - 0.25)/fps:.8f}",
             "-i", str(media), "-vf", vf, "-frames:v", "1", "-q:v", "3", str(path)], timeout=30, check=True)
    if not path.is_file():
        raise RuntimeError("cut preview unavailable")
    return path


def span_edge_focus(span: dict[str, Any], side: str) -> tuple[float, float]:
    pan = span["clip"].get("pan")
    if pan is not None:
        try:
            p = parse_pan(pan, clip_dur=float(span["duration"]))
            if p is not None:
                return p["from"] if side == "start" else p["to"]
        except ValueError:
            pass
    return parse_focus(span["clip"].get("focus")) or (0.5, 0.5)


def build_transitions_preview(
    media: Path, dur: float, fps: float, spans: Sequence[dict[str, Any]], out_img: Path, *, max_rows: int = 10,
) -> str | None:
    """Render 4-frame rows for pan clips (0/33/67/100%) and same-source focus seams (>=0.06); skip when static."""
    if dur <= 0 or not spans or not has_tool("ffmpeg"):
        return None
    dt = 1.0 / max(1.0, float(fps or 25.0))
    # -ss lands on the first frame with PTS >= t, so ask a quarter frame before the wanted PTS.
    hi = max(0.0, min(dur, float(spans[-1]["timeline_end"])) - 1.25 * dt)
    rows: list[list[float]] = []
    for i, sp in enumerate(spans):
        if i > 0 and str(spans[i - 1]["source"]) == str(sp["source"]):
            f0, f1 = span_edge_focus(spans[i - 1], "end"), span_edge_focus(sp, "start")
            if math.hypot(f1[0] - f0[0], f1[1] - f0[1]) >= 0.06:
                seam = float(sp["timeline_start"])
                p_start = float(spans[i - 1]["timeline_start"]) - 0.25 * dt
                c_end = max(seam, float(sp["timeline_end"]) - 1.25 * dt)
                rows.append([max(p_start, seam - 0.24), max(p_start, seam - 1.25 * dt), min(hi, seam - 0.25 * dt), min(hi, min(c_end, seam + 0.40))])
        if sp["clip"].get("pan") is not None:
            try:
                p = parse_pan(sp["clip"].get("pan"), clip_dur=float(sp["duration"]))
            except ValueError:
                p = None
            if p is not None:
                p0 = min(hi, float(sp["timeline_start"]) + p["start_s"])
                p1 = max(p0, min(hi, float(sp["timeline_start"]) + p["end_s"] - 1.25 * dt))
                rows.append([p0, p0 + (p1 - p0) / 3.0, p0 + 2.0 * (p1 - p0) / 3.0, p1])
    if not rows:
        return None
    rows = rows[:max_rows]
    out_img.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="chk_trans_") as td:
        tmp = Path(td)
        idx = 0
        for r in rows:
            for t_s in r:
                run_cmd(["ffmpeg", "-y", "-v", "error", "-ss", f"{max(0.0, t_s):.3f}", "-i", str(media),
                         "-frames:v", "1", "-vf", "scale=240:-2", "-q:v", "3", str(tmp / f"f_{idx:03d}.jpg")], check=True)
                idx += 1
        run_cmd(["ffmpeg", "-y", "-v", "error", "-framerate", "1", "-i", str(tmp / "f_%03d.jpg"),
                 "-vf", f"tile=4x{len(rows)}:padding=2:margin=2:color=black", "-frames:v", "1", "-q:v", "3", str(out_img)], check=True)
    return str(out_img) if out_img.is_file() else None


def probe_video_faces(
    video_path: str | Path, *, cuts: Sequence[float] = (), duration_s: float = 0.0,
    allow_download: bool = True, face_detector: Any = None, max_segments: int = 120,
) -> dict[str, Any]:
    """Upstream YuNet face hints per segment (`eye_cx`, `face_pair`) for probe.json (never called by render.py)."""
    if duration_s <= 0:
        return {"status": "unavailable", "warnings": ["non_positive_duration"], "segments": []}
    if cuts:
        bounds = [0.0, *(sorted(float(c) for c in cuts if 0.0 < float(c) < duration_s)), duration_s]
        segs = [(bounds[i], bounds[i + 1]) for i in range(len(bounds) - 1) if bounds[i + 1] - bounds[i] >= 0.2]
    else:
        step = max(1.0, min(5.0, duration_s / 12.0))
        segs = [(t, min(duration_s, t + step)) for t in [i * step for i in range(int(math.ceil(duration_s / step)))] if min(duration_s, t + step) - t >= 0.2]
    if len(segs) > max_segments:
        segs = [segs[int(i * len(segs) / max_segments)] for i in range(max_segments)]
    out: list[dict[str, Any]] = []
    warns: list[str] = []
    for a, b in segs:
        at = round((a + b) / 2.0, 3)
        if face_detector is not None:
            faces, fw = face_detector(video_path, at), []
        else:
            faces, fw = detect_faces_bgr_with_status(extract_bgr_frame(video_path, at), allow_download=allow_download)
        if fw:
            warns.extend(fw)
            if not faces and any(w.startswith(("yunet_unavailable", "yunet_inference_failed")) for w in fw):
                return {"status": "unavailable", "warnings": list(dict.fromkeys(warns)), "segments": []}
            if "frame_unavailable" in fw:
                continue
        ranked = sorted(faces or (), key=lambda f: (float(f["bbox"][2]) * float(f["bbox"][3]), float(f.get("score") or 0.0)), reverse=True)
        eye_cx = round(float(ranked[0]["eye_center"][0]), 4) if ranked else None
        eye_cy = round(float(ranked[0]["eye_center"][1]), 4) if ranked else None
        pair = sorted(ranked[:2], key=lambda f: float(f["eye_center"][0])) if len(ranked) >= 2 else []
        face_pair = [round(float(pair[0]["eye_center"][0]), 4), round(float(pair[1]["eye_center"][0]), 4)] if pair else None
        out.append({"in": round(a, 3), "out": round(b, 3), "at_s": at, "face_count": len(ranked), "eye_cx": eye_cx, "eye_cy": eye_cy, "face_pair": face_pair})
    return {"status": "ok" if out or not segs else "unavailable", "warnings": list(dict.fromkeys(warns)), "segments": out}
