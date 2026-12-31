"""Tests for Milestone 2 companions: separate.py, beats.py, tighten.py, J/L-cut & auto voice balance."""

from __future__ import annotations

import array
import json
import math
import subprocess
import sys
import wave
from pathlib import Path

import _audio
import beats
import export_jianying
import render
import separate
import tighten


def _make_wav(path: Path, segments: list[tuple[float, float, float]], *, sr: int = 16000, ch: int = 1, freq: float = 440.0) -> Path:
    """Write a synthetic PCM16 WAV from `[(start_s, end_s, amp_0_to_1)]` spans."""
    total_s = max((e for _, e, _ in segments), default=1.0)
    n = int(round(total_s * sr))
    buf = array.array("h", [0] * (n * ch))
    for s0, s1, amp in segments:
        i0, i1 = max(0, int(round(s0 * sr))), min(n, int(round(s1 * sr)))
        for i in range(i0, i1):
            val = int(round(32767.0 * amp * math.sin(2.0 * math.pi * freq * i / sr)))
            for c in range(ch):
                buf[i * ch + c] = val
    if sys.byteorder != "little":
        buf.byteswap()
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(ch)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(buf.tobytes())
    return path


def _make_pulsed_bgm(path: Path, *, total_s: float = 12.0, intro_s: float = 3.0, chorus_s: float = 8.0, bpm: float = 120.0, sr: int = 16000) -> Path:
    """Quiet intro -> strong 120 BPM groove -> louder chorus lift."""
    n = int(round(total_s * sr))
    period = 60.0 / bpm
    buf = array.array("h", [0] * n)
    for i in range(n):
        t = i / sr
        if t < intro_s:
            amp = 0.03
        else:
            phase = (t - intro_s) % period
            pulse = 1.0 if phase < 0.08 else 0.18
            base = 0.72 if t >= chorus_s else 0.36
            amp = base * pulse
        buf[i] = int(round(32767.0 * amp * math.sin(2.0 * math.pi * 220.0 * t)))
    if sys.byteorder != "little":
        buf.byteswap()
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(buf.tobytes())
    return path


def test_separate_dialogue_energy_guard_patches_and_hints(tmp_path: Path, require_ffmpeg) -> None:
    # Orig has strong speech across 0.5-1.5s + continuous music sides; vocals swallowed 0.5-1.5s!
    orig = _make_wav(tmp_path / "orig.wav", [(0.0, 2.5, 0.35)], sr=48000, ch=2)
    vocals = _make_wav(tmp_path / "vocals.wav", [(0.0, 0.5, 0.30), (0.5, 1.5, 0.01), (1.5, 2.5, 0.30)], sr=48000, ch=2)
    segs = [{"id": 1, "start": 0.5, "end": 1.5, "text": "你别走"}]
    out_wav = tmp_path / "guarded.wav"

    rep = separate.guard_dialogue_energy(vocals, orig, segs, out_wav, drop_db=10.0)
    assert out_wav.is_file()
    assert len(rep["patched_windows"]) == 1
    assert rep["patched_windows"][0]["patched_from"] == "orig"
    assert rep["patched_windows"][0]["residual_music_risk"] is True
    assert rep["review_hints"] and rep["review_hints"][0]["code"] == "separation_dialogue_patched"

    # Guarded window energy is restored near orig.
    restored_rms = _audio.pcm_rms_20ms(out_wav, 0.6, 1.4)
    assert sum(restored_rms) / len(restored_rms) > 3000.0

    # End-to-end separate_vocals with mock separator updates timeline.json audio_source cleanly.
    tl_path = tmp_path / "timeline.json"
    tl_path.write_text(json.dumps({
        "schema_version": 3, "canvas": {"width": 320, "height": 240, "fps": "25"},
        "sources": {"s1": str(orig)},
        "video": [{"id": "c1", "source": "s1", "in": 0.0, "out": 2.0, "audio": "keep"}],
    }), encoding="utf-8")
    tr_path = tmp_path / "tr.json"
    tr_path.write_text(json.dumps({"segments": segs}), encoding="utf-8")
    res = separate.separate_vocals(
        orig, tmp_path / "stems", transcript_path=tr_path,
        update_timeline=tl_path, source_id="s1",
        separator_fn=lambda _o, _tmp: (vocals, None),
    )
    assert res["timeline_updated"] is True
    updated = json.loads(tl_path.read_text(encoding="utf-8"))
    assert updated["video"][0]["audio_source"] == "s1_vocals"
    assert Path(updated["sources"]["s1_vocals"]).is_file()


def test_beats_analyze_hook_chorus_and_snap_timeline(tmp_path: Path, require_ffmpeg) -> None:
    bgm = _make_pulsed_bgm(tmp_path / "bgm.wav", total_s=12.0, intro_s=3.0, chorus_s=8.0, bpm=120.0)
    info = beats.analyze_bgm_beats(bgm)
    assert 110.0 <= info["bpm"] <= 130.0
    assert info["hook_start_s"] >= 2.0
    assert info["beats_s"] and info["downbeats_s"]
    assert any(6.0 <= t <= 10.0 for t in info["chorus_lifts_s"])

    # Snap montage timeline cuts to downbeats and apply hook start.
    vid = tmp_path / "v.mp4"
    subprocess.run([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "color=c=navy:s=320x240:r=25:d=8.0",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(vid),
    ], check=True)
    tl = {
        "schema_version": 3, "canvas": {"width": 320, "height": 240, "fps": "25"},
        "sources": {"s1": str(vid), "bgm1": str(bgm)},
        "video": [
            {"id": "v1", "source": "s1", "in": 0.0, "out": 1.85, "audio": "mute"},
            {"id": "v2", "source": "s1", "in": 2.0, "out": 4.0, "audio": "mute"},
        ],
        "audio": {"bgm": [{"id": "b1", "source": "bgm1", "in": 0.0, "at": 0.0, "out": 3.85, "gain": 0.3}]},
    }
    snapped, adj = beats.snap_timeline_to_beats(tl, info, max_shift_s=0.45, apply_hook_start=True)
    assert snapped["audio"]["bgm"][0]["in"] == round(info["hook_start_s"], 4)
    assert adj and adj[0]["clip_id"] == "v1"


def test_tighten_gaps_and_reaction_insert_guards() -> None:
    clips = [{"id": "c1", "source": "s1", "in": 0.0, "out": 8.0, "audio": "keep", "focus": [0.42, 0.35]}]
    segs = [
        {"id": 1, "start": 0.4, "end": 2.0, "text": "你确定要签字？"},
        {"id": 2, "start": 4.2, "end": 6.0, "text": "我早就准备好了。"},
    ]
    tight, rep = tighten.tighten_dialogue_clips(clips, segs, cuts_by_source={"s1": [10.0]}, max_gap_s=0.28)
    assert len(tight) == 2
    assert tight[0]["focus"] == [0.42, 0.35] and tight[1]["focus"] == [0.42, 0.35]
    assert tight[1].get("same_camera_join") is True
    assert rep[0]["action"] == "split_dead_gaps" and rep[0]["saved_s"] > 1.5

    # Reaction inserts: test valid J/L-cut plus all compile-time guards.
    base_tl = {
        "schema_version": 3, "canvas": {"width": 320, "height": 240, "fps": "25"},
        "sources": {"s1": "ep1.mp4", "s2": "ep2.mp4"},
        "video": [{"id": "h1", "source": "s1", "in": 0.0, "out": 10.0, "audio": "keep", "speaker": "A"}],
    }
    inserts = [
        {"id": "bad_cold", "at": 1.0, "source": "s2", "in": 0.0, "out": 2.0, "speaker": "B"},       # cold open
        {"id": "bad_short", "at": 4.0, "source": "s2", "in": 0.0, "out": 1.0, "speaker": "B"},      # < 1.8s
        {"id": "bad_same_spk", "at": 4.0, "source": "s2", "in": 0.0, "out": 2.0, "speaker": "A"},   # same speaker
        {"id": "bad_same_cam", "at": 4.0, "source": "s1", "in": 5.0, "out": 7.0, "speaker": "B"},   # same shot (> 3.0s cut)
        {"id": "bad_overlap", "at": 4.0, "source": "s1", "in": 0.5, "out": 2.5, "speaker": "B"},    # different shot, overlaps [0,10]
        {"id": "good_rx", "at": 4.0, "source": "s2", "in": 1.0, "out": 3.0, "speaker": "B", "focus": [0.5, 0.35]},
    ]
    out_tl, res = tighten.apply_reaction_inserts(base_tl, inserts, cuts_by_source={"s1": [3.0, 12.0]}, cold_open_s=3.0)
    by_id = {r["id"]: r for r in res}
    assert by_id["bad_cold"]["status"] == "rejected" and "cold open" in by_id["bad_cold"]["reason"]
    assert by_id["bad_short"]["status"] == "rejected" and "duration" in by_id["bad_short"]["reason"]
    assert by_id["bad_same_spk"]["status"] == "rejected" and "same speaker" in by_id["bad_same_spk"]["reason"]
    assert by_id["bad_same_cam"]["status"] == "rejected" and "same-camera" in by_id["bad_same_cam"]["reason"]
    assert by_id["bad_overlap"]["status"] == "rejected" and "overlap" in by_id["bad_overlap"]["reason"]
    assert by_id["good_rx"]["status"] == "applied"
    assert len(out_tl["video"]) == 3
    rx = out_tl["video"][1]
    assert rx["source"] == "s2" and rx["audio_source"] == "s1" and rx["audio_in"] == 4.0


def test_jl_cut_and_auto_voice_balance_render_and_jianying(tmp_path: Path, require_ffmpeg) -> None:
    v1, v2 = tmp_path / "v1.mp4", tmp_path / "v2.mp4"
    for p, col, freq, amp in ((v1, "red", 440, 0.45), (v2, "blue", 330, 0.45)):
        subprocess.run([
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", f"color=c={col}:s=320x240:r=25:d=4.0",
            "-f", "lavfi", "-i", f"sine=f={freq}:r=48000:d=4.0",
            "-af", f"volume={amp}",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(p),
        ], check=True)
    # Quiet narration WAV (0.015 vs sine~0.056) so auto_balance_voices boosts narration up to match orig!
    narr = _make_wav(tmp_path / "narr.wav", [(0.0, 1.0, 0.015)], sr=48000, ch=1)
    tl = {
        "schema_version": 3, "canvas": {"width": 320, "height": 240, "fps": "25"},
        "sources": {"v1": str(v1), "v2": str(v2), "narr": str(narr)},
        "video": [
            {"id": "a", "source": "v1", "in": 0.0, "out": 1.0, "audio": "keep"},
            {"id": "rx", "source": "v2", "in": 0.5, "out": 2.5, "audio": "keep", "audio_source": "v1", "audio_in": 1.0},
            {"id": "b", "source": "v1", "in": 3.0, "out": 4.0, "audio": "keep"},
        ],
        "audio": {"narration": [{"id": "n1", "at": 0.1, "file": "narr", "duration": 1.0, "gain": 1.0}]},
        "mix": {"auto_balance_voices": True, "target_lufs": -14.0, "true_peak_dbtp": -1.5},
    }
    out_mp4 = tmp_path / "jl.mp4"
    res = render.render_timeline(tl, out_mp4, preview=True)
    assert out_mp4.is_file() and out_mp4.stat().st_size > 2000
    assert res["voice_balance"]["applied"] is True and res["voice_balance"]["narration_scale"] > 1.2

    # JianYing draft exports split dialogue audio track for the J/L-cut reaction clip.
    jy_dir = tmp_path / "jy_draft"
    draft_dir, _notes = export_jianying.export_timeline_to_jianying(tl, jy_dir, bundle_media=False)
    draft = json.loads((Path(draft_dir) / "draft_content.json").read_text(encoding="utf-8"))
    track_names = [t["name"] for t in draft["tracks"]]
    assert "video" in track_names and "dialogue" in track_names

    # Leading muted narration B-roll (>8 clips) must not hide later audible dialogue clips from auto_balance_voice_gains.
    import _audio
    from _common import timeline_video_spans
    muted_lead_tl = {
        **tl,
        "video": [
            *[{"id": f"m{i}", "source": "v1", "in": 0.0, "out": 0.4, "audio": "mute"} for i in range(10)],
            {"id": "orig_late", "source": "v1", "in": 0.0, "out": 1.2, "audio": "keep"},
        ],
    }
    spans, _ = timeline_video_spans(muted_lead_tl)
    bal = _audio.auto_balance_voice_gains(spans, [{"path": narr, "duration": 1.0, "gain": 1.0}], muted_lead_tl)
    assert bal["applied"] is True and bal["orig_db"] is not None and bal["narration_scale"] > 1.2

    # Delayed second BGM segment (e.g. chorus lift with in>0 & at>0 from 44.1kHz source) must NOT go silent after `at`.
    bgm_44k = _make_wav(tmp_path / "bgm44.wav", [(0.0, 5.0, 0.35)], sr=44100, ch=2)
    chorus_tl = {
        "schema_version": 3, "canvas": {"width": 320, "height": 240, "fps": "25"},
        "sources": {"v1": str(v1), "bgm": str(bgm_44k)},
        "video": [{"id": "c1", "source": "v1", "in": 0.0, "out": 4.0, "audio": "mute"}],
        "audio": {"bgm": [
            {"id": "b1", "source": "bgm", "in": 0.5, "at": 0.0, "out": 2.0, "gain": 0.5, "fade_out": 0.1},
            {"id": "b1_chorus", "source": "bgm", "in": 2.0, "at": 2.0, "out": 4.0, "gain": 0.5, "fade_in": 0.1},
        ]},
    }
    chorus_mp4 = tmp_path / "chorus.mp4"
    render.render_timeline(chorus_tl, chorus_mp4, preview=True)
    tail_rms = _audio.pcm_rms_20ms(chorus_mp4, 2.4, 3.6)
    assert tail_rms and max(tail_rms) > -35.0


def test_v1_1_multisource_tighten_separate_reaction_guard_and_beats_chorus(tmp_path: Path) -> None:
    # 1) Multi-source tighten_timeline: s1 tightens using s1 segs only; s2 untouched; overlays/subtitles/bgm remapped; short host rejects reaction.
    tl = {
        "schema_version": 3, "canvas": {"width": 320, "height": 240, "fps": "25"},
        "sources": {"s1": "ep1.mp4", "s2": "ep2.mp4", "bgm1": "bgm.mp3"},
        "video": [
            {"id": "c1", "source": "s1", "in": 0.0, "out": 8.0, "audio": "keep"},
            {"id": "c2", "source": "s2", "in": 0.0, "out": 3.0, "audio": "keep", "locked": True},
        ],
        "subtitles": [{"start": 8.2, "end": 10.5, "text": "第二集对白"}],
        "overlays": [{"id": "o1", "source": "s1", "start": 8.5, "end": 10.0, "rect": {"x": 0.1, "y": 0.1, "w": 0.3, "h": 0.1}}],
        "audio": {"bgm": [{"id": "b1", "source": "bgm1", "in": 0.0, "at": 0.0, "out": 11.0}]},
    }
    segs_by_src = {
        "s1": [{"start": 0.4, "end": 2.0, "text": "第一句"}, {"start": 5.0, "end": 6.5, "text": "第二句"}],
        "s2": [{"start": 0.2, "end": 1.0, "text": "锁定片段不该被裁"}],
    }
    tight_tl, rep = tighten.tighten_timeline(tl, segments_by_source=segs_by_src, max_gap_s=0.28)
    assert rep and rep[0]["action"] == "split_dead_gaps"
    assert tight_tl["video"][-1]["id"] == "c2" and tight_tl["video"][-1]["out"] == 3.0  # locked preserved
    assert tight_tl["subtitles"][0]["start"] < 6.0  # shifted earlier after removing dead gap
    assert tight_tl["audio"]["bgm"][0]["out"] < 8.0

    # Short host clip (< 5.0s) rejects reaction insert by default.
    c2_start = sum(float(c["out"]) - float(c["in"]) for c in tight_tl["video"][:-1])
    _, ins_rep = tighten.apply_reaction_inserts(
        tight_tl, [{"id": "rx_short_host", "at": round(c2_start + 0.2, 3), "source": "s1", "in": 6.8, "out": 8.8}],
        cold_open_s=0.0, min_host_shot_s=5.0,
    )
    assert ins_rep[0]["status"] == "rejected" and "too short" in ins_rep[0]["reason"]

    # 2) beats.snap_timeline_to_beats: respects native cuts from probe.json, locked clips, remaps overlays, and splits chorus lift!
    probe_p = tmp_path / "probe.json"
    probe_p.write_text(json.dumps({"sources": [{"path": "ep1.mp4", "cuts": [4.05]}]}), encoding="utf-8")
    btl = {
        "schema_version": 3, "canvas": {"width": 320, "height": 240, "fps": "25"},
        "sources": {"s1": "ep1.mp4", "bgm1": "bgm.mp3"},
        "video": [
            {"id": "v1", "source": "s1", "in": 0.0, "out": 3.92, "audio": "mute"},
            {"id": "v2", "source": "s1", "in": 5.0, "out": 9.0, "audio": "mute", "locked": True},
            {"id": "v3", "source": "s1", "in": 10.0, "out": 15.0, "audio": "mute"},
        ],
        "overlays": [{"id": "o1", "source": "s1", "start": 8.0, "end": 10.0}],
        "audio": {"bgm": [{"id": "b1", "source": "bgm1", "in": 0.0, "at": 0.0, "out": 12.92}]},
    }
    bdata = {"hook_start_s": 0.0, "downbeats_s": [3.80, 4.15, 7.9, 12.0], "beats_s": [3.80, 4.15], "chorus_lifts_s": [18.0]}
    snapped, adj = beats.snap_timeline_to_beats(btl, bdata, probe_path=probe_p, max_shift_s=0.35, lead_frames=0, apply_chorus_lift=True)
    # 4.15 would cross native cut at 4.05 -> must pick 3.80 (shorten) instead of crossing 4.05!
    assert snapped["video"][0]["out"] <= 4.05 - 0.04
    assert snapped["video"][1]["out"] == 9.0  # locked untouched
    assert len(snapped["audio"]["bgm"]) == 2 and snapped["audio"]["bgm"][1]["in"] == 18.0


def test_pan_follows_the_clip_when_companions_cut_it() -> None:
    import _common
    import reframe

    pan = {"from": [0.2, 0.5], "to": [0.8, 0.5], "start_s": 1.0, "end_s": 5.0}
    host = {"id": "c1", "source": "s1", "in": 0.0, "out": 8.0, "audio": "keep", "pan": pan}
    segs = [{"id": 1, "start": 0.4, "end": 2.0, "text": "一"}, {"id": 2, "start": 5.0, "end": 7.0, "text": "二"}]
    cut, _ = tighten.tighten_dialogue_clips([dict(host)], segs)
    split, n = reframe._split_clips_on_native_cuts([dict(host)], {"s1": [3.0]})
    insert, rep = tighten.apply_reaction_inserts(
        {"video": [dict(host)], "canvas": {"fps": "25"}},
        [{"id": "rx", "at": 3.0, "source": "s2", "in": 1.0, "out": 3.0}], cold_open_s=0.0)
    snapped, adj = beats.snap_timeline_to_beats(
        {"canvas": {"fps": "25"}, "video": [{**host, "pan": {**pan, "end_s": 8.0}}, {"id": "c2", "source": "s2", "in": 0.0, "out": 3.0}],
         "audio": {}}, {"downbeats_s": [7.8], "beats_s": [7.8]}, lead_frames=0)
    assert len(cut) == 2 and n == 1 and rep[0]["status"] == "applied" and adj
    for clip in [*cut, *split, *insert["video"], *snapped["video"]]:
        _common.parse_pan(clip.get("pan"), clip_dur=float(clip["out"]) - float(clip["in"]))  # raises when the window is stale
    # The split pieces meet at the same framing, so the move stays continuous across the new join.
    assert split[0]["pan"]["to"] == split[1]["pan"]["from"] == [0.5, 0.5]

    short = {**host, "out": 0.9}
    _common.slice_pan(short, 8.0, 0.0, 0.9)
    assert "pan" not in short and short["focus"] == [0.2, 0.5]
