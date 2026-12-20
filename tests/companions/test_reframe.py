"""Tests for Milestone 3: reframe.py (VLM + local vision geometry) and frames.py --timeline preview."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import frames
import reframe
import render


def test_reframe_eye_centering_vlm_keep_and_two_shot_protection() -> None:
    # Two faces on 16:9 frame framed to 3:4 portrait (win_w = 0.75 / 1.7778 ≈ 0.422).
    left_face = {"bbox": [0.22, 0.24, 0.08, 0.14], "score": 0.92, "eye_center": [0.26, 0.29], "sharpness": 120.0}
    right_face = {"bbox": [0.70, 0.25, 0.08, 0.14], "score": 0.90, "eye_center": [0.74, 0.30], "sharpness": 115.0}
    det = [{"faces": [left_face, right_face], "poses": [], "sharpness_bands": [10, 80, 30, 85, 10]}]

    r_left = reframe.compute_clip_focus(det, aspect_ratio=0.75, src_aspect=16 / 9, semantic_hint={"keep": "left"})
    assert r_left["mode"] == "face_eye_centered" and abs(r_left["focus"][0] - 0.26) < 0.03

    r_right = reframe.compute_clip_focus(det, aspect_ratio=0.75, src_aspect=16 / 9, semantic_hint={"keep": "right"})
    assert r_right["mode"] == "face_eye_centered" and abs(r_right["focus"][0] - 0.74) < 0.03

    # Wide two-shot that cannot fit inside 3:4 window keeps primary face and warns VLM to split.
    r_wide = reframe.compute_clip_focus(det, aspect_ratio=0.75, src_aspect=16 / 9, semantic_hint={"keep": "two_shot"})
    assert any("two_shot_exceeds_portrait_width" in w for w in r_wide["warnings"])

    # Close two-shot fits inside 3:4 window -> symmetric midpoint framing protects both faces.
    f1 = {"bbox": [0.36, 0.24, 0.08, 0.14], "score": 0.92, "eye_center": [0.40, 0.29], "sharpness": 120.0}
    f2 = {"bbox": [0.52, 0.24, 0.08, 0.14], "score": 0.91, "eye_center": [0.56, 0.29], "sharpness": 118.0}
    r_close = reframe.compute_clip_focus(
        [{"faces": [f1, f2], "poses": [], "sharpness_bands": []}],
        aspect_ratio=0.75, src_aspect=16 / 9, semantic_hint={"keep": "auto"},
    )
    assert r_close["mode"] == "two_shot_symmetric" and abs(r_close["focus"][0] - 0.48) < 0.02


def test_reframe_pose_head_shoulder_and_no_face_blurry_fallback() -> None:
    # Pose head/shoulder spans right of eyes (e.g. turned head + shoulder/hand gesture) -> window shifts to keep full span.
    det_pose = [{
        "faces": [{"bbox": [0.40, 0.22, 0.06, 0.12], "score": 0.88, "eye_center": [0.43, 0.27], "sharpness": 90.0}],
        "poses": [{"bbox": [0.38, 0.18, 0.34, 0.65], "head_shoulder_x": [0.38, 0.72], "head_y": 0.26, "score": 0.8}],
        "sharpness_bands": [],
    }]
    res = reframe.compute_clip_focus(det_pose, aspect_ratio=0.75, src_aspect=16 / 9)
    half_w = (0.75 / (16 / 9)) / 2.0
    # Full head-shoulder [0.38, 0.72] fits inside [cx - half_w, cx + half_w]!
    assert res["focus"][0] - half_w <= 0.38 + 0.01 and res["focus"][0] + half_w >= 0.72 - 0.01

    # No-face blurry foreground edges -> picks sharpest band (band 3 -> x≈0.7), not edge blur.
    det_noface = [{"faces": [], "poses": [], "sharpness_bands": [8.0, 12.0, 18.0, 140.0, 9.0]}]
    r_nf = reframe.compute_clip_focus(det_noface, aspect_ratio=0.75, src_aspect=16 / 9)
    assert r_nf["mode"] == "no_face_sharp_fallback" and abs(r_nf["focus"][0] - 0.7) < 0.05

    # Explicit keep="center" with no face/pose holds centered fallback instead of chasing edge sharpness.
    r_ctr = reframe.compute_clip_focus(det_noface, aspect_ratio=0.75, src_aspect=16 / 9, semantic_hint={"keep": "center"})
    assert r_ctr["mode"] == "explicit_center_fallback" and abs(r_ctr["focus"][0] - 0.5) < 0.01


def test_reframe_same_camera_alignment_no_zoom_and_frames_preview(tmp_path: Path, require_ffmpeg) -> None:
    vid = tmp_path / "wide.mp4"
    subprocess.run([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25:duration=6.0",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(vid),
    ], check=True)
    probe_p = tmp_path / "probe.json"
    probe_p.write_text(json.dumps({"sources": [{"path": str(vid), "cuts": [4.0]}]}), encoding="utf-8")

    tl = {
        "schema_version": 3,
        "canvas": {"width": 360, "height": 480, "fps": "25", "viewport": {"fit": "cover"}},
        "sources": {"s1": str(vid)},
        "video": [
            {"id": "c1", "source": "s1", "in": 0.2, "out": 1.4, "audio": "mute"},
            {"id": "c2", "source": "s1", "in": 2.0, "out": 3.2, "audio": "mute", "same_camera_join": True},
            {"id": "c3", "source": "s1", "in": 4.2, "out": 5.4, "audio": "mute"},
        ],
    }

    # Slight detection jitter across c1/c2 in same shot must be statically locked to one shared focus.
    def fake_det(_p: Path, ts: list[float]) -> list[dict]:
        t = ts[0]
        if t < 1.8:
            return [{"faces": [{"bbox": [0.30, 0.25, 0.08, 0.14], "score": 0.9, "eye_center": [0.34, 0.30]}], "poses": [], "sharpness_bands": []}]
        if t < 3.6:
            return [{"faces": [{"bbox": [0.34, 0.25, 0.08, 0.14], "score": 0.9, "eye_center": [0.38, 0.30]}], "poses": [], "sharpness_bands": []}]
        return [{"faces": [{"bbox": [0.64, 0.25, 0.08, 0.14], "score": 0.9, "eye_center": [0.68, 0.30]}], "poses": [], "sharpness_bands": []}]

    out_tl, rep = reframe.reframe_timeline(tl, probe_path=probe_p, detector_fn=fake_det)
    assert rep["aligned_groups"] == 1
    assert out_tl["video"][0]["focus"] == out_tl["video"][1]["focus"]
    assert abs(out_tl["video"][0]["focus"][0] - 0.36) < 0.01
    assert abs(out_tl["video"][2]["focus"][0] - 0.68) < 0.02
    # Default: zero unnecessary hard zoom-in crop!
    assert all("crop" not in c for c in out_tl["video"])

    # With explicit trim_bottom_ratio > 0, only bottom burned-in subtitle band is trimmed.
    out_trimmed, _ = reframe.reframe_timeline(tl, probe_path=probe_p, trim_bottom_ratio=0.12, detector_fn=fake_det)
    assert out_trimmed["video"][0]["crop"] == {"x": 0, "y": 0, "w": 640, "h": 316}

    # frames.py --timeline previews all reframed clips into one contact sheet, and render.py compiles cleanly.
    tl_p = tmp_path / "timeline.json"
    tl_p.write_text(json.dumps(out_tl, indent=2), encoding="utf-8")
    sheet = tmp_path / "reframe_preview.jpg"
    assert frames.main(["--timeline", str(tl_p), "--out", str(sheet), "--no-labels"]) == 0
    assert sheet.is_file() and sheet.stat().st_size > 1000

    out_mp4 = tmp_path / "reframed.mp4"
    res = render.render_timeline(out_tl, out_mp4, preview=True)
    assert out_mp4.is_file() and res["canvas"]["width"] == 360 and res["canvas"]["height"] == 480


def test_reframe_crop_remap_split_on_cuts_and_locked_protection(tmp_path: Path) -> None:
    fake_vid = tmp_path / "wide.mp4"
    probe_p = tmp_path / "probe.json"
    # Include a dense 0.15s flash cut at 2.15s right after 2.0s; --split-on-cuts must ignore <0.6s micro-fragments!
    probe_p.write_text(json.dumps({"sources": [{"path": str(fake_vid), "cuts": [2.0, 2.15]}]}), encoding="utf-8")

    tl = {
        "schema_version": 3,
        "canvas": {"width": 1080, "height": 1440, "fps": "30", "viewport": {"fit": "cover"}},
        "sources": {"s1": str(fake_vid)},
        "video": [
            # Spans native cut at 2.0s; also has crop [480..1440] on 1920x1080.
            {"id": "c_span", "source": "s1", "in": 0.5, "out": 3.5, "audio": "keep", "audio_in": 10.5, "crop": {"x": 480, "y": 0, "w": 960, "h": 1080}},
            # Locked clip must preserve manual focus untouched.
            {"id": "c_lock", "source": "s1", "in": 4.0, "out": 6.0, "audio": "mute", "locked": True, "focus": [0.22, 0.44]},
        ],
    }

    def fake_det(_p: Path, ts: list[float]) -> list[dict]:
        # Full-frame eye at x=0.50 lies at x=0.50 inside crop [0.25..0.75]; at t>2.0 eye shifts to 0.65 (-> 0.80 in crop).
        ex = 0.50 if ts[0] < 2.0 else 0.65
        return [{"faces": [{"bbox": [ex - 0.04, 0.25, 0.08, 0.14], "score": 0.9, "eye_center": [ex, 0.30]}], "poses": [], "sharpness_bands": [], "warnings": ["demo_warn"]}]

    # Without --split-on-cuts: warns about spanning native cut and preserves locked clip + propagates warnings.
    out1, rep1 = reframe.reframe_timeline(tl, probe_path=probe_p, split_on_cuts=False, detector_fn=fake_det)
    assert any("clip_spans_native_cut" in w for w in rep1["clips"][0]["warnings"])
    assert "demo_warn" in rep1["warnings"]
    assert out1["video"][1]["focus"] == [0.22, 0.44] and rep1["clips"][1]["mode"] == "locked"

    # With --split-on-cuts: splits c_span at 2.0s into 2 clips, shifts audio_in by +1.5s, and remaps crop-local focus!
    out2, rep2 = reframe.reframe_timeline(tl, probe_path=probe_p, split_on_cuts=True, detector_fn=fake_det)
    assert rep2["splits_applied"] == 1 and len(out2["video"]) == 3
    assert out2["video"][0]["id"] == "c_span_s1" and out2["video"][1]["id"] == "c_span_s2"
    assert abs(out2["video"][1]["audio_in"] - 12.0) < 1e-4
    # Crop-local focus on second half reflects remapped x=0.80 (clamped by portrait half_w on 960x1080 crop)!
    assert out2["video"][1]["focus"][0] > out2["video"][0]["focus"][0]
    assert out2["video"][2]["focus"] == [0.22, 0.44]
