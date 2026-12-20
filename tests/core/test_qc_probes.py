"""Tests for Milestone 5 dual-layer QC probes in _qc_probes.py and check.py."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import _qc_probes
import check
import render


def test_qc_probes_flash_axa_and_residual_native_cut_bleed(tmp_path: Path) -> None:
    probe_p = tmp_path / "probe.json"
    probe_p.write_text(json.dumps({"sources": [{"path": "raw/ep1.mp4", "cuts": [10.06, 15.94]}]}), encoding="utf-8")
    tl = {"schema_version": 3, "canvas": {"fps": "25"}, "sources": {"s1": "raw/ep1.mp4", "s2": "raw/ep2.mp4"}}
    spans = [
        {"id": "c1", "source": "s1", "in": 10.0, "out": 12.0, "duration": 2.0, "speed": 1.0, "timeline_start": 0.0, "timeline_end": 2.0, "clip": {}},
        {"id": "x1", "source": "s2", "in": 5.0, "out": 5.2, "duration": 0.2, "speed": 1.0, "timeline_start": 2.0, "timeline_end": 2.2, "clip": {}},
        {"id": "c2", "source": "s1", "in": 14.0, "out": 16.0, "duration": 2.0, "speed": 1.0, "timeline_start": 2.2, "timeline_end": 4.2, "clip": {}},
    ]
    hints = _qc_probes.probe_flash_and_residual(spans, tl, probe_path=probe_p, residual_frames=3)
    codes = {h["code"] for h in hints}
    assert "flash_frame_short_clip" in codes
    assert "flash_frame_axa" in codes
    res_edges = {(h["clip_id"], h["edge"]) for h in hints if h["code"] == "residual_cut_bleed"}
    assert ("c1", "in") in res_edges and ("c2", "out") in res_edges


def test_qc_probes_portrait_cut_face_talking_mouth_empty_and_cover(tmp_path: Path) -> None:
    tl = {
        "schema_version": 3,
        "canvas": {"width": 360, "height": 480, "fps": "25", "viewport": {"fit": "cover"}},
        "sources": {"s1": "ep1.mp4"},
        "video": [
            {"id": "v_cut", "source": "s1", "in": 0.0, "out": 2.0, "audio": "mute", "focus": [0.5, 0.35]},
            {"id": "v_empty", "source": "s1", "in": 2.0, "out": 4.0, "audio": "mute", "focus": [0.5, 0.35]},
        ],
    }
    tr_p = tmp_path / "tr.json"
    tr_p.write_text(json.dumps({"segments": [{"start": 0.2, "end": 1.8, "text": "正在大声说话"}]}), encoding="utf-8")
    spans = [
        {"id": "v_cut", "source": "s1", "in": 0.0, "out": 2.0, "duration": 2.0, "speed": 1.0, "timeline_start": 0.0, "timeline_end": 2.0, "clip": tl["video"][0]},
        {"id": "v_empty", "source": "s1", "in": 2.0, "out": 4.0, "duration": 2.0, "speed": 1.0, "timeline_start": 2.0, "timeline_end": 4.0, "clip": tl["video"][1]},
    ]

    # First clip: face touches left edge (cut face) AND is large talking close-up under muted track; second clip: empty face.
    def fake_det(_p: Path, t: float) -> list[dict]:
        if t < 2.0:
            return [{"bbox": [0.005, 0.20, 0.30, 0.35], "score": 0.92, "mouth_width_ratio": 0.42}]
        return []

    hints = _qc_probes.probe_portrait_and_mouth(Path("dummy.mp4"), 4.0, tl, spans, transcript_path=tr_p, face_detector=fake_det)
    codes = {h["code"] for h in hints}
    assert {"cut_half_face", "talking_face_under_muted_or_narration", "empty_face_frame"} <= codes

    # Cover candidate check flags off-center / edge-cropped face as non-blocking hint.
    cov, cov_hints = _qc_probes.check_cover_candidates(Path("dummy.mp4"), 4.0, face_detector=fake_det)
    assert len(cov["candidates"]) == 5
    assert any(h["code"] == "cover_candidate_offcenter_or_cropped" for h in cov_hints)


def test_check_media_end_to_end_dual_layer_non_blocking_hints_and_cover_sheet(tmp_path: Path, require_ffmpeg) -> None:
    # Build a 3s letterboxed clip (black top/bottom bars) with loud audio right to the very last frame.
    src = tmp_path / "src.mp4"
    subprocess.run([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "color=c=white:s=320x120:r=25:d=3.0",
        "-f", "lavfi", "-i", "sine=f=440:r=48000:d=3.0",
        "-vf", "pad=320:240:0:60:black",
        "-af", "volume=2.0",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(src),
    ], check=True)
    probe_p = tmp_path / "probe.json"
    probe_p.write_text(json.dumps({"sources": [{"path": str(src), "cuts": [0.05]}]}), encoding="utf-8")
    sep_p = tmp_path / "sep.json"
    sep_p.write_text(json.dumps({"review_hints": [{"code": "separation_dialogue_patched", "at_s": 1.0, "detail": "patched"}]}), encoding="utf-8")

    tl = {
        "schema_version": 3, "canvas": {"width": 320, "height": 240, "fps": "25"},
        "sources": {"s1": str(src)},
        "video": [{"id": "c1", "source": "s1", "in": 0.0, "out": 2.5, "audio": "keep"}],
    }
    out_mp4 = tmp_path / "final.mp4"
    render.render_timeline(tl, out_mp4, preview=True)

    insp = tmp_path / "qa"
    rep = check.check_media(
        out_mp4, timeline=tl, inspect_dir=insp, probe_path=probe_p, separate_report=sep_p,
        face_detector=lambda _p, _t: [{"bbox": [0.35, 0.22, 0.28, 0.34], "score": 0.95, "mouth_width_ratio": 0.25}],
    )
    # Physical checks still pass -> ok is True; craft/QC findings live as non-blocking review_hints!
    assert rep["ok"] is True
    codes = {h.get("code") for h in rep["review_hints"]}
    assert "residual_cut_bleed" in codes
    assert "black_letterbox_bars" in codes
    assert "outro_abrupt_speech_cut" in codes
    assert "separation_dialogue_patched" in codes
    assert rep["telemetry"]["cover_check"]["recommended_s"] is not None
    assert Path(rep["telemetry"]["inspect_sheets"]["cover_candidates"]).is_file()
    assert Path(rep["telemetry"]["report_html"]).is_file()
    assert "QA Report" in Path(rep["telemetry"]["report_html"]).read_text(encoding="utf-8")


def test_v1_1_dual_color_subs_dehaze_qc_source_crop_cover_4d_and_ab_report(tmp_path: Path) -> None:
    import _subtitles

    # 1) Dual-color ASS subtitles (narration warm yellow + dialogue white) & Vietnamese/Latin wrapping.
    ass_p = _subtitles.write_ass(
        [
            {"start": 0.0, "end": 2.0, "text": "旁白解说台词", "style": "narration"},
            {"start": 2.1, "end": 4.0, "text": "Người chiến thắng không bao giờ bỏ cuộc giữa chừng", "style": "dialogue"},
        ],
        {"width": 1080, "height": 1440},
        tmp_path / "dual.ass",
    )
    ass_txt = ass_p.read_text(encoding="utf-8")
    assert "&H0000E6FF" in ass_txt and "&H00FFFFFF" in ass_txt

    # 2) Luma-only dehaze filter never alters hue/saturation (saturation=1.0).
    assert "saturation=1.0" in render._dehaze_luma_filter({"color": {"dehaze_luma": 0.1}}, {})
    assert render._dehaze_luma_filter({}, {}) == ""

    # 3) Source-vs-output portrait_cropped_out_face + dual-frame talking mouth exemption note + 5-point 4D cover check.
    src_p = tmp_path / "src.mp4"
    src_p.write_bytes(b"")
    tl = {
        "schema_version": 3, "canvas": {"width": 1080, "height": 1440, "fps": "30", "viewport": {"fit": "cover"}},
        "sources": {"s1": str(src_p)},
        "video": [
            {"id": "v_missed", "source": "s1", "in": 0.0, "out": 2.0, "audio": "mute", "focus": [0.9, 0.4]},
            {"id": "v_mouth", "source": "s1", "in": 2.0, "out": 4.0, "audio": "mute", "focus": [0.5, 0.4]},
        ],
    }
    spans, _ = check.timeline_video_spans(tl)

    def fake_det(path: Path, t_s: float) -> list[dict]:
        if path == src_p:
            return [{"bbox": [0.10, 0.20, 0.18, 0.25], "score": 0.92}]  # source has clear face on left
        if t_s < 2.0:
            return []  # rendered portrait missed the face!
        return [{"bbox": [0.35, 0.20, 0.26, 0.34], "score": 0.94, "mouth": [[0.45, 0.44 if t_s < 3.05 else 0.47]], "mouth_width_ratio": 0.40, "luma": 35.0, "sharpness": 12.0}]

    hints = _qc_probes.probe_portrait_and_mouth(Path("out.mp4"), 4.0, tl, spans, base_dir=tmp_path, face_detector=fake_det)
    codes = {h["code"] for h in hints}
    assert "portrait_cropped_out_face" in codes
    assert "talking_face_under_muted_or_narration" in codes
    assert any("哭喊" in h["detail"] for h in hints if h["code"] == "talking_face_under_muted_or_narration")

    cov, cov_hints = _qc_probes.check_cover_candidates(Path("out.mp4"), 40.0, face_detector=fake_det)
    assert len(cov["candidates"]) == 5
    assert any("dim/overexposed" in h["detail"] and "blurry" in h["detail"] for h in cov_hints)

    # 4) Single-file report.html with --compare A/B blind review UI.
    r_html = Path(_qc_probes.build_qa_report_html(
        {"ok": True, "checks": {"container_valid": {"status": "pass", "detail": "ok"}}, "review_hints": hints, "limitations": ["demo"], "telemetry": {}},
        tmp_path / "cur.mp4", tmp_path / "qa_ab", compare_media=tmp_path / "prev.mp4",
    ))
    html_txt = r_html.read_text(encoding="utf-8")
    assert "盲评模式" in html_txt and "vidPrev" in html_txt and "demo" in html_txt
