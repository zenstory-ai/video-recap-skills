"""Tests for Milestone 4: generic open-source kinetic text primitives, face/subtitle avoidance & JianYing sync."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import _vision
import export_jianying
import packaging
import render


def test_choose_safe_text_rect_avoids_faces_and_subtitles() -> None:
    # Face sits in upper-left [0.05, 0.06, 0.35, 0.32]; subtitles occupy safe_y [0.76, 0.90].
    res = _vision.choose_safe_text_rect(
        "keyword_pop",
        face_boxes=[[0.05, 0.06, 0.35, 0.32]],
        safe_y=[0.76, 0.90],
    )
    assert res["face_clear"] is True
    assert res["subtitle_clear"] is True
    assert res["slot"] != "top_left"
    assert res["rect"]["y"] + res["rect"]["h"] <= 0.76


def test_apply_kinetic_text_renders_and_exports_jianying_native_text(tmp_path: Path, require_ffmpeg) -> None:
    vid = tmp_path / "v.mp4"
    subprocess.run([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "color=c=darkslategray:s=360x480:r=25:d=4.0",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(vid),
    ], check=True)
    tl = {
        "schema_version": 3,
        "canvas": {"width": 360, "height": 480, "fps": "25", "viewport": {"fit": "cover"}},
        "sources": {"s1": str(vid)},
        "video": [{"id": "c1", "source": "s1", "in": 0.0, "out": 4.0, "audio": "mute"}],
        "subtitles": [{"start": 0.5, "end": 3.5, "text": "底部对白字幕"}],
        "subtitle_style": {"safe_y": [0.78, 0.90]},
    }
    items = [
        {"id": "k_pop", "kind": "keyword_pop", "text": "当场掀桌", "start": 0.3, "end": 1.8},
        {"id": "k_emp", "kind": "emphasis", "text": "反转开始", "subtitle": "他早有准备", "start": 1.9, "end": 3.4},
        {"id": "k_chap", "kind": "chapter_card", "kicker": "PART 01", "title": "真正导火索", "start": 0.2, "end": 1.6},
    ]

    # Face in upper-left on first 2s -> kinetic text must dodge top_left and bottom subtitles.
    def fake_faces(_tl: dict, t_s: float) -> list[list[float]]:
        return [[0.04, 0.06, 0.36, 0.32]] if t_s < 2.0 else [[0.55, 0.06, 0.36, 0.32]]

    updated, rep = packaging.apply_kinetic_text(
        tl, items, plates_dir=tmp_path / "plates", face_detector=fake_faces,
    )
    assert len(rep["placed"]) == 3
    assert all(p["subtitle_clear"] for p in rep["placed"])
    assert rep["placed"][0]["face_clear"] is True and rep["placed"][0]["slot"] != "top_left"
    assert len(updated["overlays"]) == 3
    assert all(Path(updated["sources"][o["source"]]).is_file() for o in updated["overlays"])

    # Renders cleanly with Alpha overlay + fade + slide_up motion.
    out_mp4 = tmp_path / "kinetic.mp4"
    render.render_timeline(updated, out_mp4, preview=True)
    assert out_mp4.is_file() and out_mp4.stat().st_size > 2000

    # Export to JianYing creates native editable kinetic_text track!
    draft_dir, _notes = export_jianying.export_timeline_to_jianying(updated, tmp_path / "jy", bundle_media=False)
    draft = json.loads((Path(draft_dir) / "draft_content.json").read_text(encoding="utf-8"))
    k_tracks = [t for t in draft["tracks"] if t["name"].startswith("kinetic_text")]
    assert k_tracks and sum(len(t["segments"]) for t in k_tracks) == 3

    # remotion-init bridges overlays[].kinetic into props.json['kinetics']!
    rdir = tmp_path / "remotion_proj"
    rinfo = packaging.remotion_init(updated, rdir)
    props = json.loads(Path(rinfo["props"]).read_text(encoding="utf-8"))
    assert rinfo["kinetics_count"] == 3 and len(props["kinetics"]) == 3
    assert props["kinetics"][0]["kind"] == "keyword_pop" and props["kinetics"][0]["rect"] == updated["overlays"][0]["rect"]


def test_export_jianying_cover_focus_and_crop_framing(tmp_path: Path) -> None:
    vid = tmp_path / "wide.mp4"
    vid.write_bytes(b"")
    tl = {
        "schema_version": 3,
        "canvas": {"width": 1080, "height": 1440, "fps": "30", "viewport": {"fit": "cover"}},
        "sources": {"s1": str(vid)},
        "video": [{
            "id": "v1", "source": "s1", "in": 0.0, "out": 3.0, "audio": "mute",
            "crop": {"x": 0, "y": 0, "w": 1920, "h": 960},
            "focus": [0.75, 0.5],
        }],
    }
    content, _meta, _notes = export_jianying.build_draft(tl, probe=lambda _p: (10_000_000, 1920, 1080))
    v_seg = next(t["segments"][0] for t in content["tracks"] if t["type"] == "video")
    v_mat = content["materials"]["videos"][0]
    assert v_seg["clip"]["scale"]["x"] > 2.0
    assert v_seg["clip"]["transform"]["x"] < -0.5  # shifted left so right-side subject centers in portrait frame
    assert v_mat["crop"]["lower_left_y"] < 0.95  # bottom subtitle strip cropped in JianYing material
