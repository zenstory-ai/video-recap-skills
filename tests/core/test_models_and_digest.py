"""Tests for _models.py cache manager and Layer 1 digest / visual-active gap primitives."""

from __future__ import annotations

import hashlib
import io
import json
import re
from pathlib import Path

import pytest

import _models
import probe
import transcribe


def test_model_registry_uses_permissive_licenses_and_valid_sha256() -> None:
    assert set(_models.MODEL_REGISTRY) == {"yunet", "yolox_s"}
    for name, spec in _models.MODEL_REGISTRY.items():
        assert spec["license"] in {"Apache-2.0", "MIT"}, (name, spec["license"])
        assert re.fullmatch(r"[0-9a-f]{64}", spec["sha256"]), (name, spec["sha256"])
        assert spec["size_bytes"] > 0 and len(spec["urls"]) >= 1


def test_models_cache_status_download_verify_and_fallback(monkeypatch, tmp_path: Path) -> None:
    payload = b"fake-onnx-model-bytes-for-unit-test"
    good_sha = hashlib.sha256(payload).hexdigest()
    monkeypatch.setitem(
        _models.MODEL_REGISTRY,
        "test_tiny",
        {
            "filename": "test_tiny.onnx",
            "license": "Apache-2.0",
            "sha256": good_sha,
            "size_bytes": len(payload),
            "purpose": "unit test",
            "urls": ("https://primary.invalid/test.onnx", "https://mirror.invalid/test.onnx"),
        },
    )
    monkeypatch.setenv("VIDEO_RECAP_MODEL_CACHE_DIR", str(tmp_path / "cache"))
    assert _models.cache_dir() == tmp_path / "cache"

    # Offline miss raises cleanly and status shows uncached.
    st0 = _models.model_status("test_tiny")
    assert st0["models"]["test_tiny"]["cached"] is False
    assert st0["models"]["test_tiny"]["corrupt"] is False
    with pytest.raises(FileNotFoundError, match="downloads are disabled"):
        _models.ensure_model("test_tiny", allow_download=False)

    # Primary returns corrupt bytes -> rejected; mirror returns valid bytes -> cached atomically.
    calls: list[str] = []

    class _FakeResp:
        def __init__(self, data: bytes) -> None:
            self._bio = io.BytesIO(data)

        def read(self, n: int = -1) -> bytes:
            return self._bio.read(n)

        def __enter__(self) -> "_FakeResp":
            return self

        def __exit__(self, *args: object) -> None:
            return None

    def _fake_urlopen(req, timeout=120.0):  # noqa: ANN001
        calls.append(req.full_url)
        if "primary.invalid" in req.full_url:
            return _FakeResp(b"corrupt-lfs-pointer-text")
        return _FakeResp(payload)

    monkeypatch.setattr(_models.urllib.request, "urlopen", _fake_urlopen)
    path = _models.ensure_model("test_tiny", allow_download=True)
    assert path.is_file() and path.read_bytes() == payload
    assert calls == ["https://primary.invalid/test.onnx", "https://mirror.invalid/test.onnx"]
    assert _models.model_status("test_tiny")["models"]["test_tiny"]["cached"] is True

    # Second call hits cache with zero network requests.
    calls.clear()
    assert _models.ensure_model("test_tiny", allow_download=False) == path
    assert calls == []

    # Corrupt file on disk is flagged as corrupt.
    path.write_bytes(b"tampered")
    st_bad = _models.model_status("test_tiny")["models"]["test_tiny"]
    assert st_bad["cached"] is False and st_bad["corrupt"] is True


def test_transcribe_reading_blocks_and_visual_active_gaps() -> None:
    segs = [
        {"id": 1, "start": 0.5, "end": 3.0, "text": "你终于来了。"},
        {"id": 2, "start": 3.5, "end": 6.0, "text": "把合同拿出来。"},
        # 6.0 -> 13.0 is a 7s pause (>= 5s) => new block
        {"id": 3, "start": 13.0, "end": 16.0, "text": "别急，看看门外。"},
        # 16.0 -> 35.0 is a 19s dialogue-free gap with dense cuts
        {"id": 4, "start": 35.0, "end": 38.0, "text": "原来是你。"},
    ]
    blocks = transcribe.build_reading_blocks(segs, pause_gap_s=5.0, target_block_s=150.0)
    assert len(blocks) == 3
    assert [b["id"] for b in blocks] == ["b01", "b02", "b03"]
    assert blocks[0]["line_count"] == 2 and "你终于来了。" in blocks[0]["text"]

    # Dense cuts inside 16..35s should be flagged; sparse cuts ignored.
    cuts = [2.0, 17.5, 20.0, 23.0, 26.5, 31.0, 36.5]
    gaps = transcribe.find_visual_active_gaps(segs, cuts, duration_s=45.0)
    assert len(gaps) == 1
    assert gaps[0]["start"] == 16.0 and gaps[0]["end"] == 35.0 and gaps[0]["cut_count"] == 5

    # Long continuous dialogue splits near target_block_s (2-3 min) at silence/gap.
    long_segs = [{"id": i + 1, "start": i * 10.0, "end": i * 10.0 + 8.5, "text": f"台词{i}"} for i in range(24)]
    long_blocks = transcribe.build_reading_blocks(long_segs, pause_gap_s=5.0, target_block_s=120.0, max_block_s=180.0)
    assert len(long_blocks) >= 2 and all(b["duration_s"] <= 185.0 for b in long_blocks)


def test_transcribe_digest_and_probe_transcript_integration(synthetic_media: dict[str, Path], tmp_path: Path) -> None:
    srt_in = tmp_path / "ep.srt"
    srt_in.write_text(
        "1\n00:00:00,100 --> 00:00:00,400\n开场第一句\n\n"
        "2\n00:00:01,500 --> 00:00:01,900\n结尾一句\n",
        encoding="utf-8",
    )
    probe_json = tmp_path / "probe.json"
    probe_json.write_text(
        json.dumps({
            "sources": [{
                "id": "s1",
                "path": str(synthetic_media["v1"]),
                "duration_s": 30.0,
                "cuts": [5.0, 8.0, 11.0, 14.0, 18.0],
                "silences": [{"start": 0.4, "end": 1.5, "duration": 1.1}],
            }]
        }),
        encoding="utf-8",
    )
    tr_json = tmp_path / "transcript.json"
    digest_md = tmp_path / "digest.md"
    rc = transcribe.main([
        str(synthetic_media["v1"]), "--srt", str(srt_in),
        "--probe", str(probe_json), "--digest", str(digest_md), "--out", str(tr_json),
    ])
    assert rc == 0
    tr_data = json.loads(tr_json.read_text(encoding="utf-8"))
    assert len(tr_data["blocks"]) == 1
    assert digest_md.is_file() and "## 字幕分块" in digest_md.read_text(encoding="utf-8")

    # probe.detect_visual_active_gaps directly catches dense dialogue-free action windows.
    gaps = probe.detect_visual_active_gaps([12.0, 15.0, 18.0, 21.0], tr_data["segments"], duration_s=30.0)
    assert len(gaps) == 1 and gaps[0]["cut_count"] == 4


def test_probe_preflight_tailors_risks_by_edit_format(monkeypatch, tmp_path: Path) -> None:
    for var in ("FISH_API_KEY", "FISH_AUDIO_API_KEY", "INDEX_TTS_ENDPOINT", "OPENAI_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    clip = tmp_path / "ep1.mp4"
    clip.write_bytes(b"")
    (tmp_path / "ep1.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nHi\n", encoding="utf-8")
    src = [{"id": "s1", "path": str(clip), "has_video": True, "has_audio": True, "subtitle_streams": []}]
    monkeypatch.setattr(probe, "has_tool", lambda name: f"/usr/bin/{name}" if name in {"ffmpeg", "ffprobe", "node", "npx", "npm"} else None)
    monkeypatch.setattr(probe, "_probe_python_deps", lambda: {"numpy": False, "scipy": False, "cv2": False, "onnxruntime": False, "demucs": False})

    # montage-short: no TTS risk, missing BGM is high severity, beat_deps_missing surfaced.
    montage = probe.preflight_report(src, edit_format="montage-short")
    m_risks = {r["code"]: r["severity"] for r in montage["risks"]}
    assert "tts_unavailable" not in m_risks and "tts_local_fallback_only" not in m_risks
    assert m_risks["no_bgm_provided"] == "high"
    assert "beat_deps_missing" in m_risks
    assert "python_deps" in montage["capabilities"] and "models" in montage["capabilities"]

    # dialogue-fastcut: no TTS risk, missing demucs flagged.
    fastcut = probe.preflight_report(src, edit_format="dialogue-fastcut")
    f_codes = {r["code"] for r in fastcut["risks"]}
    assert "demucs_unavailable" in f_codes and "tts_unavailable" not in f_codes

    # Invalid edit_format raises ValueError.
    with pytest.raises(ValueError, match="Unsupported edit_format"):
        probe.preflight_report(src, edit_format="unknown-format")


def test_transcribe_mlx_whisper_uses_hyphenated_flags(monkeypatch, tmp_path: Path) -> None:
    seen: list[list[str]] = []

    def fake_run(cmd, **_kw):
        seen.append(list(cmd))
        out_dir = Path(cmd[cmd.index("--output-dir") + 1])
        (out_dir / "audio.json").write_text(
            json.dumps({"language": "zh", "segments": [{"start": 0.1, "end": 1.2, "text": "你好"}]}),
            encoding="utf-8",
        )
        return type("R", (), {"returncode": 0, "stderr": "", "stdout": ""})()

    monkeypatch.setattr(transcribe, "_extract_mono_wav", lambda _m, out: (out.write_bytes(b"RIFF" + b"\x00" * 60) or True))
    monkeypatch.setattr(transcribe, "has_tool", lambda name: "/usr/bin/mlx_whisper" if name == "mlx_whisper" else None)
    monkeypatch.setattr(transcribe, "run_cmd", fake_run)
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"")
    res = transcribe._try_local_whisper(clip, "zh")
    assert res and res[0] == "local:mlx_whisper" and res[1][0]["text"] == "你好"
    assert "--output-format" in seen[0] and "--output-dir" in seen[0]


def test_subtitle_duration_mismatch_preflight_and_transcribe(monkeypatch, tmp_path: Path) -> None:
    clip = tmp_path / "ep.mp4"
    clip.write_bytes(b"")
    over_srt = tmp_path / "over.srt"
    over_srt.write_text("1\n00:02:10,000 --> 00:02:20,000\n超出视频时长\n", encoding="utf-8")
    short_srt = tmp_path / "short.srt"
    short_srt.write_text("1\n00:01:00,000 --> 00:01:05,000\n长片过早结束\n", encoding="utf-8")

    # 1) Preflight flags >5s overshoot and <75% on >180s video.
    src_short = [{"id": "s1", "path": str(clip), "has_video": True, "has_audio": True, "duration_s": 120.0, "subtitle_streams": []}]
    pf1 = probe.preflight_report(src_short, srt=over_srt)
    assert any(r["code"] == "subtitle_duration_mismatch" and r["severity"] == "high" for r in pf1["risks"])
    src_long = [{"id": "s1", "path": str(clip), "has_video": True, "has_audio": True, "duration_s": 300.0, "subtitle_streams": []}]
    pf2 = probe.preflight_report(src_long, srt=short_srt)
    assert any(r["code"] == "subtitle_duration_mismatch" and r["severity"] == "high" for r in pf2["risks"])

    # 2) transcribe.transcribe_media surfaces the same mismatch warning.
    monkeypatch.setattr(transcribe, "probe_media", lambda _p: {"has_audio": True, "duration_s": 120.0, "subtitle_streams": []})
    tr = transcribe.transcribe_media(clip, srt_path=over_srt, provider="srt")
    assert any(w["code"] == "subtitle_duration_mismatch" for w in tr.get("warnings") or ())


def test_vision_non_silent_warning_and_avoid_rects(monkeypatch, tmp_path: Path) -> None:
    import _vision

    monkeypatch.setenv("VIDEO_RECAP_MODEL_CACHE_DIR", str(tmp_path / "empty_cache"))
    persons, p_warns = _vision.detect_persons_bgr(None, allow_download=False)
    assert persons == [] and p_warns
    faces, f_warns = _vision.detect_faces_bgr_with_status(None, allow_download=False)
    assert faces == [] and f_warns

    # avoid_rects pushes kinetic text away from a broadcast watermark in top_left.
    res = _vision.choose_safe_text_rect("keyword_pop", face_boxes=[], safe_y=[0.78, 0.90], avoid_rects=[[0.0, 0.0, 0.55, 0.22]])
    assert res["slot"] != "top_left" and res["avoid_clear"] is True
