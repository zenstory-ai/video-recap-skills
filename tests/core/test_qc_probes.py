"""Tests for Milestone 5 dual-layer QC probes in _qc_probes.py and check.py."""

from __future__ import annotations

import json
import subprocess
from fractions import Fraction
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


def test_reference_contract_preflight_and_nonblocking_report_comparison(tmp_path: Path):
    import probe

    ref_dir = tmp_path / "ref"
    ref_dir.mkdir()
    hook_jpg = ref_dir / "hook_3s.jpg"
    hook_jpg.write_bytes(b"\xff\xd8\xff\xd9")
    ref_json = ref_dir / "reference_metrics.json"
    ref_json.write_text(json.dumps({
        "schema_version": 2, "mode": "multi_reference_baseline", "reference_count": 3,
        "source": {"duration_s": 60.0, "width": 1080, "height": 1440},
        "layout": {"aspect": {"label": "3:4"}, "suggested_canvas": {"width": 1080, "height": 1440, "fit": "cover"}},
        "craft_signals": {"opening_3s": {"cuts_in_3s": 2}, "pacing_profile": {"speech_density": {"chars_per_sec": 5.0, "median_gap_s": 0.25}}},
        "shots": {"median_s": 1.8, "cuts_per_min": 28.0},
        "audio": {"loudness": {"integrated_lufs": -14.0, "lra_lu": 6.0}},
        "recap_hints": {"recommended_playbook": "commentary-short", "suggested_canvas": {"width": 1080, "height": 1440, "fit": "cover"}, "suggested_max_gap_s": 0.28, "suggested_tts_speed": 1.05},
        "ranges": {"duration_s": [50.0, 75.0], "median_shot_s": [1.5, 2.2], "cuts_per_min": [22.0, 34.0]},
        "hook_strip": {"path": str(hook_jpg)},
    }), encoding="utf-8")

    # 1) probe.preflight_report loads reference_metrics.json and adopts recommended_playbook when edit_format omitted.
    pf = probe.preflight_report([], reference_path=ref_json)
    assert pf["edit_format"] == "commentary-short"
    assert pf["reference"]["reference_count"] == 3 and pf["reference"]["recap_hints"]["suggested_tts_speed"] == 1.05

    # 2) compare_with_reference + build_qa_report_html render non-blocking comparison table & embed reference hook strip.
    spans = [{"timeline_start": 0.0, "timeline_end": 1.4, "duration": 1.4}, {"timeline_start": 1.4, "timeline_end": 4.0, "duration": 2.6}]
    tl = {"subtitles": [{"start": 0.2, "end": 1.5, "text": "前三秒高能开场"}, {"start": 1.8, "end": 3.5, "text": "反转直接拉满"}]}
    cmp_rep = _qc_probes.compare_with_reference(ref_json, info={"width": 1080, "height": 1440}, dur=4.0, spans=spans, timeline=tl, loud={"integrated": -14.2})
    assert cmp_rep and cmp_rep["reference_count"] == 3 and len(cmp_rep["rows"]) == 7
    assert "reference_hook_3s" in cmp_rep["reference_sheets"]
    vid = tmp_path / "final.mp4"
    vid.write_bytes(b"fake")
    qa_dir = tmp_path / "qa"
    r_html = Path(_qc_probes.build_qa_report_html({"ok": True, "checks": {}, "review_hints": [], "telemetry": {"reference_comparison": cmp_rep}}, vid, qa_dir))
    htxt = r_html.read_text(encoding="utf-8")
    assert "成片 vs 参考基线对照" in htxt and "reference_hook_3s" in htxt and "commentary-short" in htxt


def test_rendered_runs_cover_unplanned_and_early_cuts_without_flagging_normal_motion():
    from _vision import short_visual_runs

    # Before a planned splice, one frame already shows the next angle. Later,
    # a three-frame insert straddles a splice. Neither is a short timeline clip.
    scores = [0.5] * 160
    for i in (10, 29, 30, 59, 62, 97, 99, 125):
        scores[i] = 48
    scores[70:81] = [32] * 11
    assert short_visual_runs(scores, 30, [10, 30, 61, 124]) == [
        (29, 30, "rendered_flash"), (59, 62, "rendered_flash"),
        (97, 99, "rendered_flash"), (124, 125, "rendered_cut_offset")]
    assert short_visual_runs([0] * 50, 30, [5, 10]) == []


def test_rendered_flash_without_probe_is_seekable_advisory_and_disappears_after_repair(tmp_path, require_ffmpeg):
    tl = {"canvas": {"width": 160, "height": 120, "fps": 30},
          "sources": {"s": "src.mp4"}, "video": [
              {"id": "a", "source": "s", "in": 4, "out": 5, "audio": "mute"},
              {"id": "b", "source": "s", "in": 8, "out": 9, "audio": "mute"}]}
    for bad in [True, False]:
        movie = tmp_path / f"edit-{bad}.mp4"
        vf = "drawbox=color=gray:t=fill:enable='gte(n,30)'"
        if bad:
            vf += ",drawbox=color=white:t=fill:enable='eq(n,29)'"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=navy:s=160x120:r=30:d=2",
                        "-vf", vf, "-pix_fmt", "yuv420p", str(movie)], check=True)
        rep = check.check_media(movie, timeline=tl, inspect_dir=tmp_path / str(bad),
                                allow_download=False, face_detector=lambda *_: [])
        assert rep["ok"] is True
        hits = [h for h in rep["review_hints"] if h["code"] == "rendered_flash"]
        assert len(hits) == int(bad)
        if bad:
            hit = hits[0]
            assert hit["frame_range"] == [29, 30] and hit["clip_ids"] == ["a"]
            assert hit["at_s"] == 0.966667 and hit["repair_hint"]
            assert Path(hit["sheet"]).is_file()
            assert rep["checks"]["visual_health"]["status"] == "warn"
            assert rep["telemetry"]["cut_review"]["frames_scanned"] == 60
            html = Path(rep["telemetry"]["report_html"]).read_text(encoding="utf-8")
            assert "切点复核" in html and Path(hit["sheet"]).name in html
            assert "技术通过 · 待复核" in html and "0.25×" in html


def test_residual_preview_uses_timeline_speed_and_preserves_unavailable_probe(tmp_path, monkeypatch):
    p = tmp_path / "probe.json"
    p.write_text(json.dumps({"sources": [{"path": "ep.mp4", "cuts": [10.00003, 11.84, 13]}]}), encoding="utf-8")
    span = {"source": "e", "id": "v", "in": 10, "out": 12, "duration": 1,
            "timeline_start": 0, "timeline_end": 1, "speed": 2}
    tl = {"sources": {"e": "ep.mp4"}, "canvas": {"fps": 30}}
    hints = _qc_probes.probe_flash_and_residual([span], tl, probe_path=p)
    assert len(hints) == 1 and hints[0]["bleed_s"] == 0.16
    assert hints[0]["preview_s"] == 0.92 and hints[0]["duration_s"] == 0.08

    def unavailable(*args):
        raise RuntimeError("filter missing")

    limitations = []
    monkeypatch.setattr(check, "scan_frame_changes", unavailable)
    summary = check._cut_review(p, 30, 1, [span], hints, None, limitations)
    assert summary["frames_scanned"] == 0 and summary["source_warnings"] == 1
    assert hints[0]["repair_hint"] and "扫描未完成" in limitations[0]
    p.write_text("{", encoding="utf-8")
    assert _qc_probes.probe_flash_and_residual([span], tl, probe_path=p, limitations=limitations) == []
    assert "源切点" in limitations[-1]


def test_cut_hint_visible_even_when_cli_writes_json(tmp_path, monkeypatch, capsys):
    out = tmp_path / "check.json"
    report = {"ok": True, "telemetry": {"cut_review": {"candidate_count": 1, "source_warnings": 0,
              "frames_scanned": 90}}, "review_hints": [{"code": "rendered_flash", "at_s": 1.2}]}
    monkeypatch.setattr(check, "check_media", lambda *a, **kw: report)
    assert check.main(["movie.mp4", "--out", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8")) == report
    err = capsys.readouterr().err
    assert "1.200" in err and "复核" in err


def test_cut_probe_keeps_same_named_sources_separate(tmp_path):
    probe = tmp_path / "probe.json"
    probe.write_text(json.dumps({"sources": [
        {"path": "first/shot.mp4", "cuts": [0.03]},
        {"path": "second/shot.mp4", "cuts": [0.95]},
    ]}), encoding="utf-8")
    tl = {"sources": {"a": "first/shot.mp4", "b": "second/shot.mp4", "c": "other/shot.mp4"}}
    assert _qc_probes._cuts_by_source(probe, tl) == {"a": [0.03], "b": [0.95]}
    probe.write_text(json.dumps({"sources": [{"path": "second/shot.mp4", "cuts": [0.95]}]}), encoding="utf-8")
    assert _qc_probes._cuts_by_source(probe, tl) == {"b": [0.95]}


def test_rendered_flash_tracks_frame_rate_across_layouts(tmp_path, require_ffmpeg):
    from _vision import scan_frame_changes

    for rate, size in [("24", "128x72"), ("25", "72x128"), ("30000/1001", "96x96"),
                       ("50", "128x72"), ("60", "72x128")]:
        fps = float(Fraction(rate))
        start, end = round(fps * 0.65), round(fps * 0.75)
        movie = tmp_path / f"rate-{round(fps)}.mp4"
        # Independent of a timeline: a short insert, followed by an ordinary hard cut.
        vf = (f"drawbox=color=white:t=fill:enable='between(n,{start},{end - 1})',"
              f"drawbox=color=gray:t=fill:enable='gte(n,{round(fps * 1.4)})'")
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color=navy:s={size}:r={rate}:d=2",
                        "-vf", vf, "-pix_fmt", "yuv420p", str(movie)], check=True)
        total, runs = scan_frame_changes(movie, fps, [], 2)
        assert total == round(2 * fps)
        assert runs == [(start, end, "rendered_flash")]


def test_deterministic_structural_checks_cold_open_hollow_short_clip_and_subtitles() -> None:
    import _common
    import _subtitles

    # 1. Cold-open hook [10.0, 14.0] hollowed out in body [2.0, 10.4] -> [13.5, 22.0] (<= 1.0s tol)
    spans_hollow = [
        {"id": "hook", "source": "s1", "in": 10.0, "out": 14.0, "duration": 4.0, "speed": 1.0, "timeline_start": 0.0, "timeline_end": 4.0, "clip": {}},
        {"id": "b1", "source": "s1", "in": 2.0, "out": 10.4, "duration": 8.4, "speed": 1.0, "timeline_start": 4.0, "timeline_end": 12.4, "clip": {}},
        {"id": "b2", "source": "s1", "in": 13.5, "out": 22.0, "duration": 8.5, "speed": 1.0, "timeline_start": 12.4, "timeline_end": 20.9, "clip": {}},
    ]
    h_hollow = _common.check_cold_open_hollow(spans_hollow)
    assert len(h_hollow) == 1 and h_hollow[0]["code"] == "cold_open_body_hollow"
    assert h_hollow[0]["clip_ids"] == ["hook", "b1", "b2"]

    # Non-hollow continuous body (replays hook in context or skips a different scene) -> 0 hints.
    spans_ok = [spans_hollow[0], spans_hollow[1], {**spans_hollow[2], "in": 10.4, "out": 22.0}]
    assert _common.check_cold_open_hollow(spans_ok) == []

    # 2. Short flash clip boundary (< 0.24s flagged; >= 0.24s clear).
    tl_short = {"schema_version": 3, "canvas": {"fps": "25"}, "sources": {"s1": "ep1.mp4"}}
    spans_short = [
        {"id": "ok1", "source": "s1", "in": 0.0, "out": 0.25, "duration": 0.25, "speed": 1.0, "timeline_start": 0.0, "timeline_end": 0.25, "clip": {}},
        {"id": "fl1", "source": "s1", "in": 5.0, "out": 5.22, "duration": 0.22, "speed": 1.0, "timeline_start": 0.25, "timeline_end": 0.47, "clip": {}},
    ]
    sh_hints = _qc_probes.probe_flash_and_residual(spans_short, tl_short)
    assert [h["clip_id"] for h in sh_hints if h["code"] == "flash_frame_short_clip"] == ["fl1"]

    # 3. Subtitle long gap (> 12s in active speech/narration) and final subtitle < 40ms truncation without terminal punct.
    tl_sub = {"audio": {"narration": [{"id": "n1", "at": 0.0, "duration": 18.0}]}}
    spans_sub = [{"id": "v1", "source": "s1", "in": 0.0, "out": 18.0, "timeline_start": 0.0, "timeline_end": 18.0, "clip": {"audio": "keep"}}]
    subs_bad = [{"start": 0.2, "end": 2.0, "text": "开篇第一句。"}, {"start": 16.5, "end": 17.98, "text": "话没说完就"}]
    sub_hints = _subtitles.check_subtitle_structure(subs_bad, 18.0, tl_sub, spans_sub)
    sub_codes = {h["code"] for h in sub_hints}
    assert {"subtitle_long_gap", "subtitle_tail_truncated"} <= sub_codes

    # Terminal punctuation or >= 40ms margin clears tail truncation; pure muted montage with no narration skips long-gap.
    subs_clean = [{"start": 0.2, "end": 2.0, "text": "第一句。"}, {"start": 8.0, "end": 17.98, "text": "完整收尾。"}]
    assert _subtitles.check_subtitle_structure(subs_clean, 18.0, tl_sub, spans_sub) == []
    spans_montage = [{"id": "m1", "source": "s1", "in": 0.0, "out": 20.0, "timeline_start": 0.0, "timeline_end": 20.0, "clip": {"audio": "mute"}}]
    assert _subtitles.check_subtitle_structure([], 20.0, {"audio": {}}, spans_montage) == []


def test_structure_hints_ignore_continuous_body_and_closing_quotes() -> None:
    import _common
    import _subtitles

    def span(sid: str, a: float, b: float) -> dict:
        return {"id": sid, "source": "s1", "in": a, "out": b, "timeline_start": 0.0}
    # The body plays straight through the hook range; a split near it is not a hole.
    assert _common.check_cold_open_hollow([span("h", 10.0, 11.0), span("b1", 5.0, 10.5), span("b2", 10.5, 20.0)]) == []
    subs = [{"start": 0.0, "end": 5.0, "text": "他说：“我走了。”"}]
    assert "subtitle_tail_truncated" not in {h["code"] for h in _subtitles.check_subtitle_structure(subs, 5.0, {}, [])}


def test_framing_jump_compares_the_pan_edges() -> None:
    clips = [{"id": "a", "source": "s1", "in": 0.0, "out": 2.0, "pan": {"from": [0.2, 0.5], "to": [0.7, 0.5]}},
             {"id": "b", "source": "s1", "in": 3.0, "out": 5.0, "focus": [0.7, 0.5]}]
    assert check._framing_hints({"video": clips}, None) == []
    clips[1]["focus"] = [0.2, 0.5]
    assert [h["code"] for h in check._framing_hints({"video": clips}, None)] == ["same_source_framing_jump"]
