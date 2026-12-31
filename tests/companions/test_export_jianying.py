"""Tests for skills/video-recap/scripts/export_jianying.py."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import export_jianying as jy


def _fake_probe(path: str) -> tuple[int, int, int]:
    p = str(path).lower()
    if p.endswith(".png"):
        return 0, 972, 230
    if "bgm" in p:
        return jy.us(4.0), 0, 0  # shorter than 10s timeline to exercise BGM loop splitting
    if "whoosh" in p:
        return jy.us(1.0), 0, 0
    if p.endswith(".wav"):
        return jy.us(2.0), 0, 0
    return jy.us(20.0), 1920, 1080


def _seq_id():
    n = 0
    def _next():
        nonlocal n
        n += 1
        return f"ID-{n:04d}"
    return _next


def test_build_draft_tracks_keyframes_utf16_and_sfx(sample_timeline):
    # Add an overlapping second SFX to verify TrackAllocator auto-suffixing (sfx, sfx-1)
    sample_timeline["audio"]["sfx"].append({"id": "x2", "source": "sfx1", "at": 6.3, "gain": 0.6})
    content, meta, notes = jy.build_draft(sample_timeline, new_id=_seq_id(), probe=_fake_probe)

    assert notes == []
    assert content["canvas_config"] == {"width": 1080, "height": 1920, "ratio": "original"}
    assert content["duration"] == jy.us(10.01)  # 6s + 4s at 30000/1001 fps are 180 + 120 whole frames, as render.py cuts them
    assert meta["tm_duration"] == jy.us(10.01)
    assert "text_templates" in content["materials"]
    assert len(content["materials"]) == 46  # all JianYing parallel arrays preserved
    assert content["platform"]["device_id"] == ""
    assert content["last_modified_platform"]["mac_address"] == ""

    track_names = [t["name"] for t in content["tracks"]]
    assert "video" in track_names
    assert "narration" in track_names
    assert "bgm" in track_names
    assert "sfx" in track_names and "sfx-1" in track_names
    assert "overlay" in track_names
    assert "subtitle" in track_names

    # Video clip 1 has ducking keyframes; muted video clip 2 has volume 0 and no keyframes
    v_track = next(t for t in content["tracks"] if t["name"] == "video")
    assert len(v_track["segments"]) == 2
    assert v_track["segments"][0]["common_keyframes"]
    assert v_track["segments"][1]["volume"] == 0.0
    assert v_track["segments"][1]["common_keyframes"] == []

    # Looped 4s BGM over 10s splits into 3 pieces (4s + 4s + 2s)
    bgm_track = next(t for t in content["tracks"] if t["name"] == "bgm")
    assert len(bgm_track["segments"]) == 3
    assert sum(s["target_timerange"]["duration"] for s in bgm_track["segments"]) == jy.us(10.0)

    # UTF-16-LE range counts surrogate pair emoji 🎬 as 2 code units
    text_mat = content["materials"]["texts"][0]
    payload = json.loads(text_mat["content"])
    expected_utf16 = len("Opening hook 🎬".encode("utf-16-le")) // 2
    assert payload["styles"][0]["range"] == [0, expected_utf16]

    # Overlay rect {x:0.05, y:0.05, w:0.90, h:0.12} converts to Y-up center coords
    ovl_seg = next(t for t in content["tracks"] if t["name"] == "overlay")["segments"][0]
    assert ovl_seg["clip"]["transform"]["x"] == pytest.approx(0.0, abs=1e-4)
    assert ovl_seg["clip"]["transform"]["y"] == pytest.approx(0.78, abs=1e-4)


def test_export_bundles_media_dedupes_and_avoids_overwrite(sample_timeline, tmp_path: Path):
    out_dir = tmp_path / "drafts"
    draft1, notes1 = jy.export_timeline_to_jianying(
        sample_timeline, out_dir, "my_cut", new_id=_seq_id(), probe=_fake_probe, audio_mode="editable", bundle_media=True
    )
    assert notes1 == []
    d1 = Path(draft1)
    assert (d1 / "draft_content.json").is_file()
    assert (d1 / "draft_info.json").is_file()
    assert (d1 / "draft_meta_info.json").is_file()
    assert (d1 / "Resources" / "local" / "video" / "ep01.mp4").is_file()
    assert (d1 / "Resources" / "local" / "audio" / "whoosh.wav").is_file()
    assert (d1 / "Resources" / "local" / "image" / "plate.png").is_file()

    saved = json.loads((d1 / "draft_content.json").read_text(encoding="utf-8"))
    # Two video clips referencing ep01.mp4 share one bundled placeholder path
    vid_paths = [m["path"] for m in saved["materials"]["videos"] if m.get("type") != "photo"]
    assert len(set(vid_paths)) == 1
    assert vid_paths[0].startswith("##_draftpath_placeholder_")

    # Second export with same name creates my_cut_2 instead of overwriting
    draft2, notes2 = jy.export_timeline_to_jianying(
        sample_timeline, out_dir, "my_cut", new_id=_seq_id(), probe=_fake_probe, audio_mode="editable", bundle_media=False
    )
    assert Path(draft2).name == "my_cut_2"
    assert any("my_cut_2" in n for n in notes2)


def test_rejects_unsafe_draft_name(sample_timeline, tmp_path: Path):
    for bad in ("", "../escape", "a/b", "/abs"):
        with pytest.raises(ValueError):
            jy.export_timeline_to_jianying(sample_timeline, tmp_path, bad, probe=_fake_probe)


def test_export_video_overlay_mov_as_video_material(sample_timeline, tmp_path: Path):
    mov = tmp_path / "remotion_overlay.mov"
    mov.write_bytes(b"\x00\x00\x00\x14ftypqt  ")
    sample_timeline["sources"]["remotion_packaging"] = str(mov)
    sample_timeline["overlays"].append({
        "id": "remotion_packaging", "source": "remotion_packaging", "alpha_mode": "premultiplied",
        "start": 0.0, "end": 10.0, "rect": {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0},
    })
    draft_dir, notes = jy.export_timeline_to_jianying(
        sample_timeline, tmp_path / "out", "rem_cut", new_id=_seq_id(),
        probe=lambda p: (jy.us(10.0), 1080, 1920) if str(p).endswith(".mov") else _fake_probe(p),
        audio_mode="editable", bundle_media=True,
    )
    assert notes == []
    d = Path(draft_dir)
    assert (d / "Resources" / "local" / "video" / "remotion_overlay.mov").is_file()
    content = json.loads((d / "draft_content.json").read_text(encoding="utf-8"))
    mov_mats = [m for m in content["materials"]["videos"] if m["material_name"] == "remotion_overlay.mov"]
    assert len(mov_mats) == 1 and mov_mats[0]["type"] == "video"
    ovl_tracks = [t for t in content["tracks"] if t["name"].startswith("overlay")]
    assert len(ovl_tracks) >= 1


def test_build_draft_skips_zero_duration_out_of_range_bgm(sample_timeline):
    sample_timeline["audio"]["bgm"] = [{"id": "b1", "source": "bgm1", "in": 9.0, "at": 0.0, "out": 10.0, "loop": False, "gain": 0.2}]
    content, _, _ = jy.build_draft(sample_timeline, new_id=_seq_id(), probe=_fake_probe)
    assert not any(t["name"] == "bgm" for t in content["tracks"])


def test_build_draft_places_slowed_clips_on_the_render_timeline(sample_timeline):
    from _common import timeline_video_spans

    sample_timeline["canvas"]["fps"] = 25
    sample_timeline["video"] = [
        {"id": "v1", "source": "s1", "in": 0.0, "out": 0.6, "audio": "mute", "speed": 0.75},
        {"id": "v2", "source": "s1", "in": 10.0, "out": 14.0, "audio": "mute"},
    ]
    content, _, _ = jy.build_draft(sample_timeline, new_id=_seq_id(), probe=_fake_probe)

    segs = next(t for t in content["tracks"] if t["name"] == "video")["segments"]
    spans, _ = timeline_video_spans(sample_timeline)
    assert [s["target_timerange"] for s in segs] == [
        {"start": jy.us(sp["timeline_start"]), "duration": jy.us(sp["timeline_end"] - sp["timeline_start"])} for sp in spans
    ]
    assert segs[0]["target_timerange"]["duration"] == jy.us(0.8)
    assert segs[1]["target_timerange"]["start"] == jy.us(0.8)
    assert segs[0]["source_timerange"] == {"start": 0, "duration": jy.us(0.6)}
    speed = content["materials"]["speeds"]
    assert [m["speed"] for m in speed] == [0.75]
    assert segs[0]["speed"] == 0.75 and segs[0]["extra_material_refs"] == [speed[0]["id"]]
    assert segs[1]["speed"] == 1.0 and segs[1]["extra_material_refs"] == []


@pytest.mark.parametrize("crop", [
    {"x": 0, "y": 0, "w": 1920, "h": 960},
    {"x": 0, "y": 120, "w": 1920, "h": 960},
    {"x": 360, "y": 20, "w": 1300, "h": 1000},
])
@pytest.mark.parametrize("fit,focus", [("cover", [0.5, 0.5]), ("cover", [0.95, 0.1]), ("contain", [0.1, 0.8])])
def test_framing_is_relative_to_cropped_image(crop, fit, focus):
    viewport = {"fit": fit}
    segment, bounds = jy._video_framing_to_jy({"crop": crop, "focus": focus}, viewport, 1080, 1440, 1920, 1080)
    expected, _ = jy._video_framing_to_jy({"focus": focus}, viewport, 1080, 1440, crop["w"], crop["h"])
    assert segment == expected
    assert bounds["upper_left_x"] == pytest.approx(crop["x"] / 1920, abs=1e-6)


def test_cut_all_tracks_at_picture_end_with_warnings(sample_timeline):
    sample_timeline["audio"]["bgm"][0]["out"] = 240
    sample_timeline["audio"]["narration"][0]["at"] = 9
    sample_timeline["audio"]["sfx"][0]["at"] = 11
    sample_timeline["overlays"][0].update(start=9, end=11)
    sample_timeline["subtitles"][0].update(start=9, end=11)
    content, meta, notes = jy.build_draft(sample_timeline, probe=_fake_probe)
    assert content["duration"] == meta["tm_duration"] == jy.us(10.01)
    tracks = {t["name"]: t["segments"] for t in content["tracks"]}
    assert "sfx" not in tracks
    for name in ("narration", "overlay", "subtitle", "bgm"):
        s = tracks[name][-1]
        r = s["target_timerange"]
        assert r["start"] + r["duration"] == content["duration"]
        assert s["source_timerange"]["duration"] == r["duration"]
        assert any(name in note for note in notes)


def test_loop_uses_remaining_source_then_wraps(sample_timeline):
    sample_timeline["audio"]["bgm"][0].update({"in": 3.0, "out": 3.5})
    draft, _, _ = jy.build_draft(sample_timeline, probe=_fake_probe)
    bgm = next(t for t in draft["tracks"] if t["name"] == "bgm")
    assert [s["source_timerange"] for s in bgm["segments"]] == [
        {"start": jy.us(3), "duration": jy.us(1)}, {"start": 0, "duration": jy.us(2.5)}]


def test_kinetic_titles_follow_packaging_order(sample_timeline):
    sample_timeline["overlays"] = [{"start": 0, "end": 1, "kinetic": {
        "kind": kind, "text": "主标题", "subtitle": "副标题"}} for kind in ("emphasis", "chapter_card")]
    draft, _, _ = jy.build_draft(sample_timeline, probe=_fake_probe)
    assert [json.loads(m["content"])["text"] for m in draft["materials"]["texts"][:2]] == [
        "主标题\n副标题", "副标题\n主标题"]


def test_fractional_rate_uses_shared_cut_boundaries(sample_timeline):
    sample_timeline["video"] = [dict(sample_timeline["video"][1], out=10.0 + 1 / 30)] * 30
    draft, _, _ = jy.build_draft(sample_timeline, probe=_fake_probe)
    cuts = [s["target_timerange"] for t in draft["tracks"] if t["name"] == "video" for s in t["segments"]]
    assert all(a["start"] + a["duration"] == b["start"] for a, b in zip(cuts, cuts[1:]))


def test_master_keeps_picture_visible_and_original_stems_editable(sample_timeline, tmp_path, monkeypatch):
    import _jy_media

    def fake_master(timeline, base_dir, work):
        wav = work / "master.wav"
        wav.write_bytes(b"rendered")
        return wav

    monkeypatch.setattr(_jy_media, "_render_master", fake_master)
    folder, notes = jy.export_timeline_to_jianying(sample_timeline, tmp_path, probe=_fake_probe)
    draft = json.loads(Path(folder, "draft_info.json").read_text(encoding="utf-8"))
    tracks = {t["name"]: t for t in draft["tracks"]}
    assert tracks["video"]["attribute"] == tracks["overlay"]["attribute"] == 0
    assert all(s["volume"] == 0 and not s["common_keyframes"] for s in tracks["video"]["segments"])
    assert tracks["dialogue"]["segments"][0]["common_keyframes"]
    assert {t["name"] for t in tracks.values() if t["attribute"] == 2} == {"dialogue", "sfx", "narration", "bgm"}
    assert tracks["master"]["attribute"] == 0
    assert tracks["master"]["segments"][0]["target_timerange"] == {"start": 0, "duration": draft["duration"]}
    assert Path(folder, "Resources/local/audio/master.wav").read_bytes() == b"rendered"
    assert any("master" in line for line in notes)


def test_failed_master_is_atomic_with_no_partial_draft(sample_timeline, tmp_path, monkeypatch):
    import _jy_media

    def fail(*args):
        raise RuntimeError("mix failed")

    monkeypatch.setattr(_jy_media, "_render_master", fail)
    with pytest.raises(RuntimeError, match="mix failed"):
        jy.export_timeline_to_jianying(sample_timeline, tmp_path / "exports", probe=_fake_probe)
    assert not list((tmp_path / "exports").iterdir())


def test_no_bundle_media_is_registered_and_source_is_independent(sample_timeline, tmp_path):
    import sys

    sample_timeline["mix"] = {}
    folder, _ = jy.export_timeline_to_jianying(sample_timeline, tmp_path, probe=_fake_probe, bundle_media=False)
    meta = json.loads(Path(folder, "draft_meta_info.json").read_text(encoding="utf-8"))
    items = next(g["value"] for g in meta["draft_materials"] if g["type"] == 0)
    assert len(items) == 5
    source = Path(sample_timeline["sources"]["s1"])
    file = Path(folder, next(m["file_Path"] for m in items if m["extra_info"] == source.name))
    if sys.platform == "darwin":
        assert file.is_relative_to(folder) and not file.samefile(source)
        file.write_bytes(b"edit")
        assert source.read_bytes() != file.read_bytes()
    else:
        assert file.samefile(source)


def test_straight_alpha_converts_only_overlay_without_mutating_source(sample_timeline, tmp_path, require_ffmpeg):
    import subprocess

    mov = tmp_path / "logo.mov"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=white@0.5:s=64x64,format=rgba",
                    "-frames:v", "2", "-c:v", "qtrle", str(mov)], check=True)
    original = mov.read_bytes()
    sample_timeline["overlays"] = [
        {"source": str(mov), "start": 0, "end": 1},
        {"source": str(mov), "start": 1, "end": 2, "alpha_mode": "premultiplied"}]
    folder, notes = jy.export_timeline_to_jianying(sample_timeline, tmp_path, audio_mode="editable", probe=_fake_probe)
    root = Path(folder, "Resources/local/video")
    pixel = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(root / "logo.mov"), "-frames:v", "1",
                                     "-pix_fmt", "rgba", "-f", "rawvideo", "-"])[:4]
    assert all(110 < x < 145 for x in pixel)
    assert original == mov.read_bytes() == (root / "logo_1.mov").read_bytes()
    assert len(notes) == 1 and "Alpha" in notes[0]


def test_native_check_detects_frame_loss_and_aac_priming(sample_timeline, tmp_path, require_ffmpeg):
    import subprocess

    wav = tmp_path / "ref.wav"
    movie = tmp_path / "export.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "anoisesrc=r=44100:d=4:seed=9", str(wav)], check=True)
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=32x32:r=30:d=4",
                    "-i", str(wav), "-af", "adelay=2112S:all=1", "-c:a", "aac", "-c:v", "mpeg4", str(movie)], check=True)
    from _jy_media import check_export

    sample_timeline["canvas"]["fps"] = 30
    assert check_export(sample_timeline, movie)["status"] == "frame_mismatch"
    sample_timeline["video"] = sample_timeline["video"][1:]
    assert check_export(sample_timeline, movie, wav)["status"] == "aac_delay"
    fixed = tmp_path / "aligned.mp4"
    result = check_export(sample_timeline, movie, wav, fixed)
    assert result["status"] == "repaired" and result["frames"] == 120
    assert check_export(sample_timeline, fixed, wav)["status"] == "ok"
    with pytest.raises(FileExistsError):
        check_export(sample_timeline, movie, wav, fixed)


def test_pan_is_framed_statically_and_missing_audio_is_named(sample_timeline):
    sample_timeline["canvas"]["viewport"] = {"fit": "cover"}
    sample_timeline["video"][0]["pan"] = {"from": [0.1, 0.5], "to": [0.5, 0.5], "start_s": 1.0, "end_s": 3.0}
    sample_timeline["audio"]["narration"].append({"id": "n2", "at": 7.0, "text": "还没合成"})
    content, _, notes = jy.build_draft(sample_timeline, probe=_fake_probe)
    panned = next(t for t in content["tracks"] if t["name"] == "video")["segments"][0]["clip"]
    static = {**sample_timeline["video"][0], "focus": [0.3, 0.5]}
    expected, _ = jy._video_framing_to_jy(static, {"fit": "cover"}, 1080, 1920, 1920, 1080)
    assert panned["transform"] == expected["transform"]
    assert any("v1" in n and "pan" in n for n in notes) and any("n2" in n for n in notes)


def test_master_failure_names_the_way_out(sample_timeline, tmp_path, monkeypatch):
    import subprocess

    import _jy_media
    seen = {}

    def fail(cmd, **_kw):
        seen["timeline"] = json.loads(Path(cmd[2]).read_text(encoding="utf-8"))
        return subprocess.CompletedProcess(cmd, 1, None, "ValueError: clip v1 out exceeds source\n")
    monkeypatch.setattr(_jy_media.subprocess, "run", fail)
    sample_timeline["audio"]["narration"].append({"id": "n2", "at": 7.0, "text": "还没合成"})
    with pytest.raises(RuntimeError, match="out exceeds source.*--audio-mode editable"):
        _jy_media._render_master(sample_timeline, tmp_path, tmp_path)
    assert [n["id"] for n in seen["timeline"]["audio"]["narration"]] == ["n1"]
