"""Integration tests for probe.py, frames.py, and transcribe.py."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

import frames
import probe
import transcribe


def test_probe_multi_source_scenes_and_silence(synthetic_media: dict[str, Path], tmp_path: Path) -> None:
    out_json = tmp_path / "probe.json"
    rc = probe.main([str(synthetic_media["v1"]), str(synthetic_media["v2"]), "--scenes", "--silence", "--out", str(out_json)])
    assert rc == 0
    data = json.loads(out_json.read_text(encoding="utf-8"))
    assert len(data["sources"]) == 2
    s1, s2 = data["sources"]
    assert s1["width"] == 320 and s1["height"] == 240 and s1["has_audio"] is True
    assert s2["width"] == 240 and s2["height"] == 320 and s2["has_audio"] is False
    assert isinstance(s1["cuts"], list) and isinstance(s1["silences"], list)
    assert isinstance(data.get("preflight"), dict) and isinstance(data["preflight"]["risks"], list)


def test_frames_contact_sheet_and_cropped_extract(synthetic_media: dict[str, Path], tmp_path: Path) -> None:
    sheet = tmp_path / "sheet.jpg"
    meta_p = tmp_path / "sheet.json"
    rc = frames.main([
        str(synthetic_media["v1"]), "--grid", "2x2", "--window", "0.1:1.9",
        "--width", "160", "--out", str(sheet), "--out-json", str(meta_p),
    ])
    assert rc == 0
    assert sheet.is_file() and sheet.stat().st_size > 1000
    meta = json.loads(meta_p.read_text(encoding="utf-8"))
    assert len(meta["tiles"]) == 4

    crop_img = tmp_path / "face_crop.jpg"
    rc2 = frames.main([
        str(synthetic_media["v1"]), "--at", "0.5", "--crop", "40,20,120,120",
        "--no-labels", "--out", str(crop_img),
    ])
    assert rc2 == 0
    assert crop_img.is_file() and crop_img.stat().st_size > 200


def test_transcribe_srt_and_graceful_unavailable(synthetic_media: dict[str, Path], tmp_path: Path) -> None:
    srt_in = tmp_path / "sample.srt"
    srt_in.write_text("1\n00:00:00,100 --> 00:00:01,200\nFirst line\n\n2\n00:00:01,300 --> 00:00:01,900\nSecond line\n", encoding="utf-8")
    out_json = tmp_path / "transcript.json"
    out_srt = tmp_path / "exported.srt"
    rc = transcribe.main([
        str(synthetic_media["v1"]), "--srt", str(srt_in),
        "--out", str(out_json), "--out-srt", str(out_srt),
    ])
    assert rc == 0
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["status"] == "ok" and payload["provider"] == "srt"
    assert len(payload["segments"]) == 2
    assert out_srt.is_file()

    silent_res = transcribe.transcribe_media(synthetic_media["v2"], provider="auto")
    assert silent_res["status"] == "unavailable"
    assert silent_res["segments"] == []


def test_frames_shot_pieces_inset_split_and_window() -> None:
    pieces = frames.shot_pieces([2.0, 2.4, 12.0], duration=20.0, window=(1.0, 13.0), split_s=3.0)
    assert [(p["in"], p["out"]) for p in pieces] == [(0.08, 1.92), (2.48, 5.627), (5.627, 8.773), (8.773, 11.92), (12.08, 16.0), (16.0, 19.92)]
    assert pieces[1]["shot"] == [2.48, 11.92] and [p["n"] for p in pieces] == list(range(6))  # 0.4s shot at 2.0 dropped
    with pytest.raises(ValueError, match="positive"):
        frames.shot_pieces([2.0], duration=10.0, window=(0.0, 10.0), split_s=0)
    with pytest.raises(ValueError, match="positive"):
        frames.shot_pieces([2.0], duration=10.0, window=(0.0, 10.0), split_s=-1.0)


def test_probe_detect_scenes_pairs_per_frame_with_negative_and_na_pts(monkeypatch) -> None:
    lines = [
        "frame:0    pts:-100   pts_time:-0.04",
        "lavfi.scene_score=0.01",
        "frame:1    pts:N/A    pts_time:N/A",
        "lavfi.scene_score=0.95",
        "frame:2    pts:100    pts_time:0.5",  # no scene_score line on this frame
    ]
    for idx in range(3, 12):
        t = 1.0 + (idx - 3) * 0.25
        sc = 0.50 if idx == 7 else 0.01  # idx=7 -> t=2.0
        lines.extend([f"frame:{idx}    pts:{idx * 100}   pts_time:{t}", f"lavfi.scene_score={sc}"])
    stdout = "\n".join(lines) + "\n"
    monkeypatch.setattr(probe, "has_tool", lambda name: "/usr/bin/ffmpeg")
    monkeypatch.setattr(
        probe, "run_cmd",
        lambda cmd, check=False: subprocess.CompletedProcess(cmd, 0, stdout=stdout, stderr=""),
    )
    assert probe.detect_scenes("dummy.mp4") == [2.0]


def test_frames_probe_cuts_relative_path_and_basename_matching(tmp_path: Path, monkeypatch) -> None:
    proj = tmp_path / "proj"
    (proj / "raw").mkdir(parents=True)
    (proj / "media").mkdir(parents=True)
    other = tmp_path / "elsewhere"
    other.mkdir()
    vid = proj / "raw" / "ep1.mp4"
    vid.write_bytes(b"")
    probe_json = proj / "media" / "probe.json"
    probe_json.write_text(json.dumps({"sources": [{"path": "raw/ep1.mp4", "cuts": [1.5, 4.0]}]}), encoding="utf-8")
    monkeypatch.chdir(other)

    assert frames._probe_cuts(str(probe_json), str(vid)) == [1.5, 4.0]

    # Unique basename fallback works when directory moved
    probe_json.write_text(json.dumps({"sources": [{"path": "old_dir/ep1.mp4", "cuts": [2.5]}]}), encoding="utf-8")
    assert frames._probe_cuts(str(probe_json), str(vid)) == [2.5]

    # Ambiguous basename raises ValueError
    probe_json.write_text(json.dumps({"sources": [
        {"path": "a/ep1.mp4", "cuts": [1.0]}, {"path": "b/ep1.mp4", "cuts": [2.0]},
    ]}), encoding="utf-8")
    with pytest.raises(ValueError, match="no cuts"):
        frames._probe_cuts(str(probe_json), str(vid))

    # Different filename in a 1-source probe.json does not falsely match
    probe_json.write_text(json.dumps({"sources": [{"path": "raw/other.mp4", "cuts": [1.0]}]}), encoding="utf-8")
    with pytest.raises(ValueError, match="no cuts"):
        frames._probe_cuts(str(probe_json), str(vid))


def test_frames_shots_cli_width_labels_and_split_validation(synthetic_media: dict[str, Path], tmp_path: Path, monkeypatch) -> None:
    probe_json = tmp_path / "probe.json"
    probe_json.write_text(json.dumps({"sources": [{"path": str(synthetic_media["v1"]), "cuts": [1.0]}]}), encoding="utf-8")

    # --split <= 0 raises ValueError instead of ZeroDivisionError
    with pytest.raises(ValueError, match="positive"):
        frames.main([
            str(synthetic_media["v1"]), "--shots", str(probe_json),
            "--window", "0:2", "--split", "0", "--out", str(tmp_path / "s.jpg"),
        ])

    # Explicit --width is preserved (not clamped to 240), omitted --width defaults to 240, and --no-labels propagates
    captured: list[dict[str, object]] = []

    def fake_shot_sheet(video_path, cuts, out_image, *, window, width=240, crop=None, split_s=3.0, labels=True, **_kw):
        captured.append({"width": width, "labels": labels, "split_s": split_s})
        return {"video": str(video_path), "sheet": str(out_image), "labels_burned": False, "pieces": []}

    monkeypatch.setattr(frames, "build_shot_sheet", fake_shot_sheet)
    assert frames.main([
        str(synthetic_media["v1"]), "--shots", str(probe_json),
        "--window", "0:2", "--out", str(tmp_path / "s1.jpg"), "--out-json", str(tmp_path / "s1.json"),
    ]) == 0
    assert frames.main([
        str(synthetic_media["v1"]), "--shots", str(probe_json),
        "--window", "0:2", "--width", "360", "--no-labels",
        "--out", str(tmp_path / "s2.jpg"), "--out-json", str(tmp_path / "s2.json"),
    ]) == 0
    assert captured == [
        {"width": 240, "labels": True, "split_s": 3.0},
        {"width": 360, "labels": False, "split_s": 3.0},
    ]

    # Real build_shot_sheet with labels=False produces image and labels_burned=False
    monkeypatch.undo()
    out_img = tmp_path / "real_shots.jpg"
    meta = frames.build_shot_sheet(synthetic_media["v1"], [1.0], out_img, window=(0.0, 2.0), width=300, labels=False)
    assert out_img.is_file() and out_img.stat().st_size > 200
    assert meta["labels_burned"] is False


def test_frames_shot_sheet_tags_far_pieces_marks_and_notes(synthetic_media: dict[str, Path], tmp_path: Path) -> None:
    notes = tmp_path / "notes.json"
    notes.write_text(json.dumps({"segments": [{"start": 0.2, "end": 0.5, "text": "她拿起手机"}, {"t": 1.5, "text": "门外有人"}, {"t": 1.6, "text": " "}]}), encoding="utf-8")
    meta = frames.build_shot_sheet(synthetic_media["v1"], [1.0], tmp_path / "s.jpg", window=(0.0, 0.9), far=(0.0, 2.0),
                                   marks=[0.3], notes=frames.load_notes(notes), labels=False)
    near, far = meta["pieces"]
    assert not near["far"] and near["marks"] == [0] and near["note"] == "她拿起手机"
    assert far["far"] and far["marks"] == [] and far["note"] == "门外有人"


def test_frames_aspect_and_focus_cover_crop_preview(synthetic_media: dict[str, Path], tmp_path: Path) -> None:
    import _common

    out_img = tmp_path / "cover_3x4.jpg"
    rc = frames.main([
        str(synthetic_media["v1"]), "--at", "0.5", "--aspect", "3:4", "--focus", "0.25,0.5",
        "--width", "180", "--no-labels", "--out", str(out_img),
    ])
    assert rc == 0 and out_img.is_file()
    info = _common.probe_media(out_img)
    assert info["width"] == 180 and info["height"] == 240  # exact 3:4 portrait crop from 320x240 landscape

    with pytest.raises(ValueError, match="--aspect"):
        frames.main([str(synthetic_media["v1"]), "--at", "0.5", "--focus", "0.5,0.5", "--out", str(tmp_path / "bad.jpg")])


def test_probe_preflight_surfaces_missing_subtitles_tts_remotion_and_bgm(monkeypatch, tmp_path: Path, capsys) -> None:
    for var in (
        "WHISPER_MODEL_PATH", "ASR_API_URL", "ASR_API_KEY",
        "FISH_API_KEY", "FISH_AUDIO_API_KEY", "FISH_VOICE_ID",
        "INDEX_TTS_ENDPOINT", "OPENAI_API_KEY", "TTS_API_URL",
    ):
        monkeypatch.delenv(var, raising=False)

    clip = tmp_path / "ep1.mp4"
    clip.write_bytes(b"")
    src = [{"id": "s1", "path": str(clip), "has_video": True, "has_audio": True, "subtitle_streams": []}]

    # Worst-case bare environment: ffmpeg/ffprobe present, local OS say only, no SRT/ASR, no Fish, no Node, no BGM.
    monkeypatch.setattr(probe, "has_tool", lambda name: f"/usr/bin/{name}" if name in {"ffmpeg", "ffprobe", "say"} else None)
    bare = probe.preflight_report(src)
    bare_codes = {r["code"] for r in bare["risks"]}
    assert bare["ready_for_best_quality"] is False
    assert {"no_subtitles_or_asr", "tts_local_fallback_only", "remotion_unavailable", "no_bgm_provided"} <= bare_codes
    assert bare["capabilities"]["tts"]["best_engine"] == "local"
    assert bare["capabilities"]["subtitles"]["best_provider"] == "none"

    # Whisper fallback + Fish without voice ID + Node without cached node_modules -> medium/low hints only.
    monkeypatch.setenv("FISH_API_KEY", "test-key")
    monkeypatch.setattr(probe, "has_tool", lambda name: f"/usr/bin/{name}" if name in {"ffmpeg", "ffprobe", "whisper", "node", "npx", "npm"} else None)
    mid = probe.preflight_report(src, remotion_dir=tmp_path / "empty_remotion")
    mid_codes = {r["code"] for r in mid["risks"]}
    assert "no_subtitle_file_asr_fallback" in mid_codes
    assert "fish_voice_id_unset" in mid_codes
    assert "remotion_not_preinstalled" in mid_codes
    assert "tts_local_fallback_only" not in mid_codes

    # Fully configured setup: sidecar ep1.zh.srt, Fish + voice_id, cached Remotion node_modules, BGM -> ready.
    (tmp_path / "ep1.zh.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nHi\n", encoding="utf-8")
    bgm = tmp_path / "bed.wav"
    bgm.write_bytes(b"")
    rem_dir = tmp_path / "remotion_proj"
    (rem_dir / "node_modules").mkdir(parents=True)
    monkeypatch.setenv("FISH_VOICE_ID", "voice_01")
    ready = probe.preflight_report(src, bgm=bgm, remotion_dir=rem_dir)
    assert ready["ready_for_best_quality"] is True
    assert ready["risks"] == []
    assert ready["capabilities"]["subtitles"]["best_provider"] == "srt"
    assert ready["capabilities"]["tts"]["best_engine"] == "fish"
    assert ready["capabilities"]["packaging"]["best_mode"] == "remotion_ready"

    # CLI --preflight works with zero media files and prints JSON cleanly.
    monkeypatch.setattr(probe, "has_tool", lambda name: None)
    out_p = tmp_path / "preflight.json"
    rc = probe.main(["--preflight", "--out", str(out_p)])
    assert rc == 0 and out_p.is_file()
    saved = json.loads(out_p.read_text(encoding="utf-8"))
    assert saved["sources"] == []
    assert any(r["code"] == "missing_ffmpeg_ffprobe" and r["severity"] == "blocker" for r in saved["preflight"]["risks"])
    assert "preflight:" in capsys.readouterr().err


def test_transcribe_srt_align_fixes_offset_and_degrades_gracefully(monkeypatch, tmp_path: Path) -> None:
    import _subtitles

    # Same-language +0.35s manual offset and cross-lingual foreign-dub +0.30s offset.
    same_cues = [
        {"start": 1.35, "end": 2.55, "text": "Hello world today"},
        {"start": 4.35, "end": 5.35, "text": "Second line here"},
        {"start": 7.35, "end": 8.45, "text": "Final remark"},
    ]
    whisper_words = [
        {"start": 1.00, "end": 1.30, "word": "Hello"}, {"start": 1.32, "end": 1.75, "word": "world"}, {"start": 1.78, "end": 2.20, "word": "today"},
        {"start": 4.00, "end": 4.35, "word": "Second"}, {"start": 4.38, "end": 4.65, "word": "line"}, {"start": 4.68, "end": 5.00, "word": "here"},
        {"start": 7.00, "end": 7.45, "word": "Final"}, {"start": 7.48, "end": 8.10, "word": "remark"},
    ]
    aligned, meta = _subtitles.align_cues_with_words(same_cues, whisper_words)
    assert meta["applied"] is True and meta["aligned_cues"] == 3
    assert aligned[0]["start"] == pytest.approx(1.0, abs=0.02) and aligned[0]["end"] == pytest.approx(2.2, abs=0.02)
    assert aligned[1]["start"] == pytest.approx(4.0, abs=0.02) and aligned[2]["end"] == pytest.approx(8.1, abs=0.02)

    dub_cues = [
        {"start": 1.30, "end": 2.50, "text": "你好世界"},
        {"start": 4.30, "end": 5.30, "text": "第二句台词"},
        {"start": 7.30, "end": 8.40, "text": "最后一句"},
    ]
    dub_aligned, dub_meta = _subtitles.align_cues_with_words(dub_cues, whisper_words)
    assert dub_meta["applied"] is True and dub_meta["aligned_cues"] == 3
    assert dub_aligned[0]["start"] == pytest.approx(1.0, abs=0.02) and dub_aligned[2]["end"] == pytest.approx(8.1, abs=0.02)

    # End-to-end transcribe_media(..., align=True) with mocked probe + local whisper.
    fake_vid = tmp_path / "dub.mp4"
    fake_vid.write_bytes(b"")
    srt_p = tmp_path / "dub.srt"
    srt_p.write_text("1\n00:00:01,300 --> 00:00:02,500\n你好世界\n\n2\n00:00:04,300 --> 00:00:05,300\n第二句\n\n3\n00:00:07,300 --> 00:00:08,400\n最后一句\n", encoding="utf-8")
    monkeypatch.setattr(transcribe, "probe_media", lambda _p: {"has_audio": True, "duration_s": 10.0, "subtitle_streams": []})
    monkeypatch.setattr(transcribe, "_try_local_whisper", lambda _m, _l, word_timestamps=False: ("local:whisper", [{"id": 1, "start": 1.0, "end": 8.1, "text": "", "words": whisper_words}]) if word_timestamps else None)
    res = transcribe.transcribe_media(fake_vid, srt_path=srt_p, align=True)
    assert res["status"] == "ok" and res["provider"].startswith("srt+aligned(")
    assert res["alignment"]["applied"] is True
    assert res["segments"][0]["start"] == pytest.approx(1.0, abs=0.02)

    # Graceful fallback when local whisper is absent.
    monkeypatch.setattr(transcribe, "_try_local_whisper", lambda _m, _l, word_timestamps=False: None)
    res_no_w = transcribe.transcribe_media(fake_vid, srt_path=srt_p, align=True)
    assert res_no_w["provider"] == "srt" and res_no_w["alignment"]["applied"] is False
    assert res_no_w["segments"][0]["start"] == pytest.approx(1.3, abs=0.02)


def test_probe_faces_outputs_eye_cx_and_face_pair_and_render_stays_vision_free(monkeypatch, tmp_path: Path) -> None:
    import ast

    fake_vid = tmp_path / "scene.mp4"
    fake_vid.write_bytes(b"")
    monkeypatch.setattr(probe, "probe_media", lambda _p: {"path": str(fake_vid), "has_video": True, "has_audio": False, "duration_s": 6.0, "width": 1280, "height": 720, "subtitle_streams": []})

    def fake_detector(_path, at_s: float):
        if at_s < 3.0:
            return [{"bbox": [0.2, 0.2, 0.15, 0.2], "score": 0.95, "eye_center": [0.275, 0.30]}]
        return [
            {"bbox": [0.65, 0.2, 0.14, 0.2], "score": 0.92, "eye_center": [0.72, 0.31]},
            {"bbox": [0.20, 0.2, 0.16, 0.2], "score": 0.96, "eye_center": [0.28, 0.29]},
        ]

    payload = probe.probe_sources([fake_vid], scenes=False, faces=True, face_detector=fake_detector)
    f_info = payload["sources"][0]["faces"]
    assert f_info["status"] == "ok" and len(f_info["segments"]) >= 2
    assert f_info["segments"][0]["eye_cx"] == 0.275 and f_info["segments"][0]["face_pair"] is None
    assert f_info["segments"][-1]["eye_cx"] == 0.28 and f_info["segments"][-1]["face_pair"] == [0.28, 0.72]

    # Architecture red line: render.py must never import _vision.
    render_src = (Path(__file__).resolve().parents[2] / "skills" / "video-recap" / "scripts" / "render.py").read_text(encoding="utf-8")
    tree = ast.parse(render_src)
    imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names} | {
        n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module
    }
    assert "_vision" not in imported


def test_srt_align_keeps_good_timing_when_it_cannot_match() -> None:
    import _subtitles

    # Exact dub over dense speech (0.1s gaps form one long utterance): no trustworthy boundary, so nothing moves.
    words = [{"start": i * 1.1, "end": i * 1.1 + 1.0, "word": f"w{i}"} for i in range(12)]
    cues = [{"start": i * 2.2, "end": i * 2.2 + 2.1, "text": f"第{i}句"} for i in range(6)]
    aligned, meta = _subtitles.align_cues_with_words(cues, words)
    assert [(c["start"], c["end"]) for c in aligned] == [(c["start"], c["end"]) for c in cues]
    assert meta["applied"] is False

    # Bilingual cues sharing one time range must keep sharing it instead of being cut into halves.
    pair = [{"start": 1.0, "end": 2.0, "text": "Hello world"}, {"start": 1.0, "end": 2.0, "text": "你好世界"}]
    both, _ = _subtitles.align_cues_with_words(pair, [{"start": 1.0, "end": 1.4, "word": "Hello"}, {"start": 1.5, "end": 2.0, "word": "world"}])
    assert [(c["start"], c["end"]) for c in both] == [(1.0, 2.0), (1.0, 2.0)]

    # A cue without nearby speech follows the global shift, so it cannot collide with shifted neighbours.
    shifted = [{"start": 1.4, "end": 2.4, "text": "Hello world"}, {"start": 5.4, "end": 6.0, "text": "（音乐）"}, {"start": 9.4, "end": 10.4, "text": "Final remark"},
               {"start": 12.4, "end": 13.4, "text": "Good night"}]
    speech = [{"start": 1.0, "end": 1.4, "word": "Hello"}, {"start": 1.5, "end": 2.0, "word": "world"},
              {"start": 9.0, "end": 9.4, "word": "Final"}, {"start": 9.5, "end": 10.0, "word": "remark"},
              {"start": 12.0, "end": 12.4, "word": "Good"}, {"start": 12.5, "end": 13.0, "word": "night"}]
    out, _ = _subtitles.align_cues_with_words(shifted, speech)
    assert out[1]["start"] == pytest.approx(5.0, abs=0.02) and "words" not in out[1]


def test_srt_align_survives_whisper_timeout(monkeypatch, tmp_path: Path) -> None:
    media, srt = tmp_path / "ep.mp4", tmp_path / "ep.srt"
    media.write_bytes(b"")
    srt.write_text("1\n00:00:01,000 --> 00:00:02,000\n你好\n", encoding="utf-8")
    monkeypatch.setattr(transcribe, "probe_media", lambda *_a, **_k: {"has_audio": True, "duration_s": 5.0})

    def slow(*_a, **_k):
        raise subprocess.TimeoutExpired("whisper", 600)
    monkeypatch.setattr(transcribe, "_try_local_whisper", slow)
    res = transcribe.transcribe_media(media, srt_path=srt, align=True)
    assert res["status"] == "ok" and res["segments"][0]["start"] == 1.0
    assert res["alignment"]["reason"].startswith("local_whisper_failed")
    assert "subtitle_align_skipped" in {w["code"] for w in res["warnings"]}
