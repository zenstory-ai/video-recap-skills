#!/usr/bin/env python3
"""Atomic BGM/vocal separator (demucs) with dialogue energy guard & residual-music hints."""

from __future__ import annotations

import argparse
import array
import importlib.util
import json
import math
import shutil
import sys
import tempfile
import wave
from pathlib import Path
from typing import Any, Callable, Sequence

from _audio import pcm_rms_20ms
from _common import has_tool, load_json, probe_media, run_cmd, save_json

__all__ = [
    "guard_dialogue_energy",
    "main",
    "separate_vocals",
]


def _read_wav_pcm(path: Path) -> tuple[tuple[int, int, int], array.array]:
    with wave.open(str(path), "rb") as wf:
        params = (wf.getnchannels(), wf.getsampwidth(), wf.getframerate())
        raw = wf.readframes(wf.getnframes())
    if params[1] != 2:
        raise ValueError(f"Expected 16-bit PCM WAV: {path}")
    samples = array.array("h")
    samples.frombytes(raw)
    if sys.byteorder != "little":
        samples.byteswap()
    return params, samples


def _write_wav_pcm(path: Path, params: tuple[int, int, int], samples: array.array) -> None:
    ch, sw, sr = params
    out = array.array("h", samples)
    if sys.byteorder != "little":
        out.byteswap()
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(ch)
        wf.setsampwidth(sw)
        wf.setframerate(sr)
        wf.writeframes(out.tobytes())


def _to_pcm16_wav(src: str | Path, dst: Path, *, sr: int = 48000, ch: int = 2) -> Path:
    if not has_tool("ffmpeg"):
        raise RuntimeError("ffmpeg not found on PATH")
    dst.parent.mkdir(parents=True, exist_ok=True)
    run_cmd([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(src), "-vn", "-ar", str(sr), "-ac", str(ch), "-c:a", "pcm_s16le", str(dst),
    ], check=True)
    return dst


def _rms_db(samples: Sequence[float]) -> float:
    if not samples:
        return -96.0
    mean_sq = sum(v * v for v in samples) / len(samples)
    return 20.0 * math.log10(max(math.sqrt(mean_sq), 1e-9) / 32768.0)


def _slice_db(series: Sequence[float], start_s: float, end_s: float, step_s: float = 0.02) -> float:
    i0 = max(0, int(math.floor(start_s / step_s)))
    i1 = min(len(series), int(math.ceil(end_s / step_s)))
    return _rms_db(series[i0:i1]) if i1 > i0 else -96.0


def _splice_window(
    base: array.array,
    patch: array.array,
    *,
    sr: int,
    ch: int,
    start_s: float,
    end_s: float,
    fade_s: float = 0.025,
) -> None:
    total_frames = min(len(base), len(patch)) // ch
    f0 = max(0, min(total_frames, int(round(start_s * sr))))
    f1 = max(f0, min(total_frames, int(round(end_s * sr))))
    if f1 <= f0:
        return
    fade_n = min(max(1, int(round(fade_s * sr))), (f1 - f0) // 2)
    for f in range(f0, f1):
        if fade_n > 0 and f - f0 < fade_n:
            w = (f - f0) / fade_n
        elif fade_n > 0 and f1 - 1 - f < fade_n:
            w = (f1 - 1 - f) / fade_n
        else:
            w = 1.0
        idx = f * ch
        for c in range(ch):
            val = base[idx + c] * (1.0 - w) + patch[idx + c] * w
            base[idx + c] = max(-32768, min(32767, int(round(val))))


def guard_dialogue_energy(
    vocals_wav: str | Path,
    orig_wav: str | Path,
    segments: Sequence[dict[str, Any]],
    out_wav: str | Path,
    *,
    backup_wav: str | Path | None = None,
    drop_db: float = 10.0,
    active_orig_db: float = -32.0,
    side_pad_s: float = 0.35,
    side_music_db: float = -26.0,
) -> dict[str, Any]:
    """Patch subtitle windows where vocal separation swallowed speech; emit non-blocking review_hints."""
    v_path, o_path, dst_path = Path(vocals_wav), Path(orig_wav), Path(out_wav)
    params, v_pcm = _read_wav_pcm(v_path)
    o_params, o_pcm = _read_wav_pcm(o_path)
    if params != o_params:
        raise ValueError(f"WAV format mismatch between vocals {params} and orig {o_params}")
    b_pcm = _read_wav_pcm(Path(backup_wav))[1] if (backup_wav and Path(backup_wav).is_file()) else None
    ch, _sw, sr = params
    dur_s = len(v_pcm) / float(ch * sr) if (ch * sr) else 0.0

    v_rms = pcm_rms_20ms(v_path, 0.0, dur_s)
    o_rms = pcm_rms_20ms(o_path, 0.0, dur_s)
    b_rms = pcm_rms_20ms(backup_wav, 0.0, dur_s) if (backup_wav and Path(backup_wav).is_file()) else []

    patched: list[dict[str, Any]] = []
    review_hints: list[dict[str, Any]] = []
    for seg in segments:
        a, b = max(0.0, float(seg.get("start", 0.0))), min(dur_s, float(seg.get("end", 0.0)))
        text = str(seg.get("text") or "").strip()
        if not text or b - a < 0.08:
            continue
        orig_db = _slice_db(o_rms, a, b)
        voc_db = _slice_db(v_rms, a, b)
        delta = orig_db - voc_db
        if orig_db < active_orig_db or delta < drop_db:
            continue

        use_backup = b_pcm is not None and _slice_db(b_rms, a, b) > voc_db + 3.0
        patch_src = b_pcm if use_backup else o_pcm
        source_kind = "backup" if use_backup else "orig"
        _splice_window(v_pcm, patch_src, sr=sr, ch=ch, start_s=a, end_s=b)

        left_db = _slice_db(o_rms, max(0.0, a - side_pad_s), a)
        right_db = _slice_db(o_rms, b, min(dur_s, b + side_pad_s))
        residual_risk = left_db >= side_music_db and right_db >= side_music_db
        rec = {
            "start": round(a, 3), "end": round(b, 3), "text": text,
            "orig_db": round(orig_db, 2), "vocals_db": round(voc_db, 2), "drop_db": round(delta, 2),
            "patched_from": source_kind, "residual_music_risk": residual_risk,
        }
        patched.append(rec)
        if residual_risk or source_kind == "orig":
            review_hints.append({
                "code": "separation_dialogue_patched",
                "at_s": round(a, 3),
                "span_s": [round(a, 3), round(b, 3)],
                "severity": "warn",
                "detail": (
                    f"{a:.2f}-{b:.2f}s 分离后对白能量骤降 {delta:.1f} dB，已用{source_kind}轨在句界内补声"
                    + ("；两侧持续有声存在原唱/原乐残留风险，请人工复听。" if residual_risk else "。")
                ),
            })

    _write_wav_pcm(dst_path, params, v_pcm)
    return {"output_wav": str(dst_path), "patched_windows": patched, "review_hints": review_hints}


def _run_demucs(orig_wav: Path, work_dir: Path, *, model: str = "htdemucs", device: str | None = None) -> tuple[Path, Path | None]:
    if not (importlib.util.find_spec("demucs") or has_tool("demucs")):
        raise RuntimeError("demucs is not installed; run `pip install -e .` to enable BGM/vocal separation.")
    out_root = work_dir / "demucs_out"
    cmd = [sys.executable, "-m", "demucs", "--two-stems=vocals", "-n", model, "-o", str(out_root)]
    if device:
        cmd.extend(["-d", device])
    cmd.append(str(orig_wav))
    run_cmd(cmd, check=True, timeout=1800)
    stem_dir = out_root / model / orig_wav.stem
    vocals = stem_dir / "vocals.wav"
    no_vocals = stem_dir / "no_vocals.wav"
    if not vocals.is_file():
        raise RuntimeError(f"demucs finished without vocals.wav at {vocals}")
    return vocals, (no_vocals if no_vocals.is_file() else None)


def separate_vocals(
    media_path: str | Path,
    out_dir: str | Path,
    *,
    model: str = "htdemucs",
    device: str | None = None,
    transcript_path: str | Path | None = None,
    backup_wav: str | Path | None = None,
    drop_db: float = 10.0,
    update_timeline: str | Path | None = None,
    source_id: str | None = None,
    separator_fn: Callable[[Path, Path], tuple[Path, Path | None]] | None = None,
) -> dict[str, Any]:
    """Separate vocals from BGM, apply dialogue energy guard over subtitle windows, and optionally bind to timeline.json."""
    src = Path(media_path)
    info = probe_media(src)
    if not info.get("has_audio"):
        raise ValueError(f"Media has no audio stream to separate: {src}")
    out_root = Path(out_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    stem = src.stem

    with tempfile.TemporaryDirectory(prefix="vr_sep_") as tmp_s:
        tmp = Path(tmp_s)
        orig_wav = _to_pcm16_wav(src, tmp / f"{stem}_orig.wav")
        raw_vocals, raw_inst = (
            separator_fn(orig_wav, tmp)
            if separator_fn is not None
            else _run_demucs(orig_wav, tmp, model=model, device=device)
        )
        norm_vocals = _to_pcm16_wav(raw_vocals, tmp / f"{stem}_vocals_48k.wav")
        norm_backup = _to_pcm16_wav(backup_wav, tmp / f"{stem}_backup_48k.wav") if backup_wav else None

        inst_out: str | None = None
        if raw_inst and raw_inst.is_file():
            inst_dest = out_root / f"{stem}_bgm.wav"
            shutil.copy2(raw_inst, inst_dest)
            inst_out = str(inst_dest)

        segments: list[dict[str, Any]] = []
        if transcript_path:
            raw_tr = load_json(transcript_path)
            segments = list(raw_tr.get("segments") or []) if isinstance(raw_tr, dict) else list(raw_tr or [])

        guarded_dest = out_root / f"{stem}_vocals.wav"
        guard_report = guard_dialogue_energy(
            norm_vocals, orig_wav, segments, guarded_dest, backup_wav=norm_backup, drop_db=drop_db,
        )

    timeline_updated = False
    if update_timeline:
        tl_p = Path(update_timeline)
        tl = load_json(tl_p)
        target_sid = source_id or next(iter((tl.get("sources") or {}).keys()), "s1")
        audio_key = f"{target_sid}_vocals"
        tl.setdefault("sources", {})[audio_key] = str(guarded_dest.resolve())
        for clip in tl.get("video") or ():
            if bool(clip.get("locked")) or str(clip.get("audio", "keep")).lower() == "mute":
                continue
            eff_audio_src = str(clip.get("audio_source") or clip.get("source") or "")
            if eff_audio_src == target_sid:
                clip["audio_source"] = audio_key
        save_json(tl_p, tl)
        timeline_updated = True

    return {
        "media": str(src),
        "model": model,
        "vocals_wav": str(guarded_dest),
        "accompaniment_wav": inst_out,
        "patched_windows": guard_report["patched_windows"],
        "review_hints": guard_report["review_hints"],
        "timeline_updated": timeline_updated,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Separate vocals from source BGM with dialogue energy guard.")
    parser.add_argument("media", help="Input video/audio file.")
    parser.add_argument("--out-dir", required=True, help="Directory to write separated vocals/BGM WAVs.")
    parser.add_argument("--transcript", help="Optional transcript JSON to enable dialogue energy guard.")
    parser.add_argument("--backup-wav", help="Optional secondary separated vocals WAV for local patch fallback.")
    parser.add_argument("--model", default="htdemucs", help="Demucs model name (default: htdemucs).")
    parser.add_argument("--device", help="Optional demucs device (e.g. cpu, mps, cuda).")
    parser.add_argument("--drop-db", type=float, default=10.0, help="Energy drop threshold (dB) triggering patch.")
    parser.add_argument("--update-timeline", help="Optional timeline.json path to attach separated vocals via audio_source.")
    parser.add_argument("--source-id", help="Source key in timeline.json to bind separated vocals to.")
    parser.add_argument("--out", help="Optional output report JSON path.")
    args = parser.parse_args(argv)

    result = separate_vocals(
        args.media, args.out_dir, model=args.model, device=args.device,
        transcript_path=args.transcript, backup_wav=args.backup_wav, drop_db=args.drop_db,
        update_timeline=args.update_timeline, source_id=args.source_id,
    )
    if args.out:
        save_json(args.out, result)
    else:
        sys.stdout.write(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
