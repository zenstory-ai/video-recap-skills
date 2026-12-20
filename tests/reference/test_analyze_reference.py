import json
import shutil
import subprocess
from pathlib import Path

import pytest

import analyze_reference as ar


def test_public_all_and_no_private_exports():
    assert ar.__all__
    assert all(not name.startswith("_") for name in ar.__all__)
    for name in ar.__all__:
        assert hasattr(ar, name)


def test_parse_scdet_and_detect_cuts_isolated_vs_burst():
    stderr = "\n".join([
        "lavfi.scd.score: 12.5, lavfi.scd.time: 0.02",   # dropped (within EDGE_S)
        "lavfi.scd.score: 15.0, lavfi.scd.time: 2.00",   # hard cut
        "lavfi.scd.score: 5.5, lavfi.scd.time: 5.00",    # isolated soft cut
        "lavfi.scd.score: 5.0, lavfi.scd.time: 8.00",    # burst (suppressed -> review window)
        "lavfi.scd.score: 4.5, lavfi.scd.time: 8.15",    # burst neighbor
        "lavfi.scd.score: 14.0, lavfi.scd.time: 9.98",   # dropped (near end)
    ])
    scores = ar.parse_scdet(stderr, duration=10.0)
    assert [t for t, _ in scores] == [2.0, 5.0, 8.0, 8.15]

    cuts, windows = ar.detect_cuts(scores, fps=25.0)
    assert cuts == [2.0, 5.0]
    assert len(windows) == 1
    assert windows[0][0] <= 8.0 <= 8.15 <= windows[0][1]


def test_shot_stats_and_audio_parsers():
    stats = ar.shot_stats([2.0, 5.0], duration=10.0)
    assert stats["shot_count"] == 3
    assert stats["median_s"] == 3.0
    assert stats["cuts_per_min"] == 12.0
    assert stats["density_curve_10s_cpm"] == [12.0]

    ebu_stderr = (
        "t: 0.4 S: -18.2 LUFS\n"
        "t: 1.4 S: -120.7 LUFS\n"
        "Summary:\n"
        "  Integrated loudness:\n"
        "    I:         -14.2 LUFS\n"
        "  Loudness range:\n"
        "    LRA:         6.5 LU\n"
        "  True peak:\n"
        "    Peak:       -1.3 dBFS\n"
    )
    loud = ar.parse_ebur128(ebu_stderr, duration=2.0)
    assert loud["integrated_lufs"] == -14.2
    assert loud["lra_lu"] == 6.5
    assert loud["true_peak_dbtp"] == -1.3
    assert loud["short_term_1s"] == [-18.2, None]

    sil_stderr = (
        "[silencedetect] silence_start: 1.0\n"
        "[silencedetect] silence_end: 2.5 | silence_duration: 1.5\n"
    )
    assert ar.parse_silences(sil_stderr, duration=4.0) == [[1.0, 2.5]]


@pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")),
    reason="requires ffmpeg and ffprobe",
)
def test_analyze_reference_real_video_end_to_end(tmp_path: Path):
    src = tmp_path / "ref.mp4"
    # 3-second video with a hard red->blue color cut at 1.5s and a 440Hz tone
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", "color=c=red:s=320x180:r=24:d=1.5",
        "-f", "lavfi", "-i", "color=c=blue:s=320x180:r=24:d=1.5",
        "-f", "lavfi", "-i", "sine=f=440:r=48000:d=3.0",
        "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]",
        "-map", "[v]", "-map", "2:a",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
        str(src),
    ]
    subprocess.run(cmd, check=True)

    out_dir = tmp_path / "out"
    rc = ar.main([str(src), "--out-dir", str(out_dir), "--grid", "2x2"])
    assert rc == 0

    metrics_path = out_dir / "reference_metrics.json"
    sheet_path = out_dir / "contact_sheet.jpg"
    hook_path = out_dir / "hook_3s.jpg"
    assert metrics_path.is_file()
    assert sheet_path.is_file() and sheet_path.stat().st_size > 0
    assert hook_path.is_file() and hook_path.stat().st_size > 0

    metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
    assert metrics["schema_version"] == 2
    assert metrics["mode"] == "single_reference" and metrics["reference_count"] == 1
    assert metrics["source"]["width"] == 320
    assert metrics["source"]["height"] == 180
    assert metrics["source"]["has_audio"] is True
    assert metrics["layout"]["aspect"]["label"] == "16:9"
    assert metrics["hook_strip"]["frames"] == 6
    assert metrics["recap_hints"]["recommended_playbook"]
    assert metrics["recap_hints"]["suggested_canvas"]["width"] > 0
    assert any(1.2 <= t <= 1.8 for t in metrics["shots"]["cuts"])
    assert metrics["audio"]["loudness"]["integrated_lufs"] is not None
    assert metrics["audio"]["active_audio_share"] > 0.5
    assert metrics["contact_sheet"]["grid"] == "2x2"
    assert len(metrics["contact_sheet"]["tile_times_s"]) == 4
    assert "craft_signals" in metrics
    assert metrics["craft_signals"]["opening_3s"]["cuts_in_3s"] >= 1
    assert metrics["craft_signals"]["format_alignment_hints"]


def test_craft_signals_compression_speech_density_and_playbook_alignment(tmp_path: Path):
    srt = tmp_path / "ref.srt"
    srt.write_text(
        "1\n00:00:00,200 --> 00:00:02,000\n你以为他真的输了吗\n\n"
        "2\n00:00:02,250 --> 00:00:04,500\n下一秒直接掀桌反杀\n\n"
        "3\n00:00:06,000 --> 00:00:08,500\n全场瞬间安静\n",
        encoding="utf-8",
    )
    cues = ar.parse_srt_cues(srt)
    assert len(cues) == 3

    shots = ar.shot_stats([1.2, 2.8, 5.0, 7.5], duration=60.0)
    loudness = {"integrated_lufs": -14.0, "lra_lu": 6.2, "true_peak_dbtp": -1.5, "short_term_1s": [-20.0, -15.5, -15.0]}
    signals = ar.build_craft_signals(
        duration_s=60.0,
        shots=shots,
        loudness=loudness,
        silences=[[4.5, 6.0]],
        active_audio_share=0.975,
        cues=cues,
        source_duration_s=600.0,
    )
    assert signals["opening_3s"]["cuts_in_3s"] == 2
    assert signals["pacing_profile"]["source_compression_ratio"] == 10.0
    sd = signals["pacing_profile"]["speech_density"]
    assert sd["line_count"] == 3 and sd["gaps_over_1s"] == 1 and sd["median_gap_s"] == 0.875
    assert signals["audio_rhythm"]["energy_rise_points_s"] == [1]
    assert "dialogue-fastcut" in signals["format_alignment_hints"]


def test_multi_reference_baseline_aggregation_cli(tmp_path: Path):
    m1 = tmp_path / "m1.json"
    m2 = tmp_path / "m2.json"
    base1 = {
        "schema_version": 2, "mode": "single_reference", "reference_count": 1,
        "source": {"path": "r1.mp4", "duration_s": 50.0, "width": 1080, "height": 1440},
        "layout": {"aspect": {"label": "3:4", "ratio": 0.75, "orientation": "portrait"}, "framing_style": "full_bleed",
                   "letterbox_bars": {"top_ratio": 0.0, "bottom_ratio": 0.0, "has_bars": False},
                   "suggested_canvas": {"width": 1080, "height": 1440, "fit": "cover"}, "suggested_safe_y": [0.74, 0.88]},
        "craft_signals": {"opening_3s": {"cuts_in_3s": 2}, "ending_3s": {"tail_silence_s": 0.5},
                          "pacing_profile": {"speech_density": {"chars_per_sec": 5.4, "median_gap_s": 0.20}},
                          "audio_rhythm": {"active_audio_share": 0.96, "lra_lu": 5.5},
                          "format_alignment_hints": ["commentary-short"]},
        "shots": {"median_s": 1.6, "cuts_per_min": 32.0, "share_under_1s": 0.2, "share_over_8s": 0.0},
        "audio": {"loudness": {"integrated_lufs": -14.0, "lra_lu": 5.5}, "active_audio_share": 0.96},
        "recap_hints": {"recommended_playbook": "commentary-short"},
    }
    base2 = {
        **base1,
        "source": {"path": "r2.mp4", "duration_s": 70.0, "width": 1080, "height": 1440},
        "shots": {"median_s": 2.4, "cuts_per_min": 24.0, "share_under_1s": 0.1, "share_over_8s": 0.0},
        "audio": {"loudness": {"integrated_lufs": -13.6, "lra_lu": 6.5}, "active_audio_share": 0.94},
    }
    m1.write_text(json.dumps(base1), encoding="utf-8")
    m2.write_text(json.dumps(base2), encoding="utf-8")

    out_dir = tmp_path / "agg"
    assert ar.main(["--aggregate", str(m1), str(m2), "--out-dir", str(out_dir)]) == 0
    merged = json.loads((out_dir / "reference_metrics.json").read_text(encoding="utf-8"))
    assert merged["mode"] == "multi_reference_baseline" and merged["reference_count"] == 2
    assert merged["source"]["duration_s"] == 60.0
    assert merged["shots"]["median_s"] == 2.0 and merged["ranges"]["cuts_per_min"] == [24.0, 32.0]
    assert merged["recap_hints"]["recommended_playbook"] == "commentary-short"
    assert merged["recap_hints"]["suggested_tts_speed"] == 1.1
    assert merged["recap_hints"]["suggested_canvas"]["width"] == 1080
