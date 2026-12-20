"""Shared audio automation, RMS normalization, and two-pass linear loudness helpers."""

from __future__ import annotations

import array
import functools
import json
import math
import re
import statistics
import subprocess
import sys
import wave
from pathlib import Path
from typing import Any, Callable, Sequence

from _common import filter_script_args, has_tool, resolve_source, run_cmd, timeline_video_spans

__all__ = [
    "CODEC_PEAK_HEADROOM_DB",
    "auto_balance_voice_gains",
    "bgm_duck_level",
    "build_loudnorm_filter",
    "clip_audio_ref",
    "coalesce_duck_windows",
    "correct_aac_true_peak",
    "default_bridge",
    "detect_subtitle_offset_hints",
    "ducking_expression",
    "ducking_filters",
    "ducking_keyframes",
    "end_fade_window",
    "measure_loudness",
    "normalize_wav_rms",
    "pcm_rms_20ms",
]

LIMITER_HEADROOM_DB = 1.0
CODEC_PEAK_HEADROOM_DB = 0.5
_CODEC_PEAK_MARGIN_DB = 0.1
_LOUDNORM_MAX_LRA = 20.0
_LIMITER_OVERSAMPLE_RATE = 192000


def default_bridge(fade_s: float) -> float:
    return 2.0 * float(fade_s)


def coalesce_duck_windows(windows: Sequence[tuple[float, float, float]], bridge_s: float) -> list[list[float]]:
    """Merge [(start, end, gain)] windows separated by gaps shorter than `bridge_s`."""
    rel = sorted(([float(s), float(e), float(g)] for s, e, g in windows if float(e) > float(s)), key=lambda r: r[0])
    if not rel:
        return []
    merged = [rel[0][:]]
    for start, end, gain in rel[1:]:
        if start - merged[-1][1] < bridge_s:
            merged[-1][1] = max(merged[-1][1], end)
            merged[-1][2] = min(merged[-1][2], gain)
        else:
            merged.append([start, end, gain])
    return merged


def _t_minus(value: float) -> str:
    return f"t+{abs(value):.4f}" if value < 0 else f"t-{value:.4f}"


def ducking_expression(
    windows: Sequence[tuple[float, float, float]], idle_gain: float, fade_s: float, bridge_s: float | None = None
) -> str:
    """Build ffmpeg `volume=` expression matching `ducking_keyframes_for_span` 1:1."""
    idle, fade = float(idle_gain), max(0.0, float(fade_s))
    merged = coalesce_duck_windows(windows, default_bridge(fade) if bridge_s is None else float(bridge_s))
    if not merged:
        return f"{idle:.4f}"
    terms = [
        f"+({level - idle:.4f})*"
        + (
            f"between(t,{start:.4f},{end:.4f})"
            if fade <= 0
            else f"min(1,max(0,min({_t_minus(start - fade)},{end + fade:.4f}-t)/{fade:.4f}))"
        )
        for start, end, level in merged
    ]
    return f"max(0,min(1,{idle:.4f}{''.join(terms)}))"


def ducking_filters(
    windows: Sequence[tuple[float, float, float]], idle_gain: float, fade_s: float, bridge_s: float | None = None, chunk: int = 40
) -> list[str]:
    """`volume=` filters equal to `ducking_expression`, split so no single expression exceeds ffmpeg's parser limits.

    Coalesced windows (fades included) never overlap, so a chain of per-group gains multiplies to the same curve."""
    fade = max(0.0, float(fade_s))
    merged = coalesce_duck_windows(windows, default_bridge(fade) if bridge_s is None else float(bridge_s))
    idle = float(idle_gain)
    if len(merged) <= chunk or idle <= 0:
        return [f"volume='{ducking_expression(windows, idle, fade, bridge_s)}':eval=frame"]
    groups = [merged[i:i + chunk] for i in range(0, len(merged), chunk)]
    out = [f"volume='{ducking_expression([tuple(w) for w in groups[0]], idle, fade, 0.0)}':eval=frame"]
    out += [f"volume='{ducking_expression([(s, e, lv / idle) for s, e, lv in g], 1.0, fade, 0.0)}':eval=frame" for g in groups[1:]]
    return out


def ducking_keyframes_for_span(
    windows: Sequence[tuple[float, float, float]],
    idle_gain: float,
    fade_s: float,
    span_start: float,
    span_end: float,
    bridge_s: float | None = None,
) -> list[dict[str, float]]:
    """Return `[{"t": seconds, "gain": linear}]` keyframes matching `ducking_expression`."""
    idle, fade = float(idle_gain), max(0.0, float(fade_s))
    s0, s1 = float(span_start), float(span_end)
    clipped = [
        (max(s0, float(s)), min(s1, float(e)), float(g))
        for s, e, g in windows
        if float(e) > s0 and float(s) < s1 and float(e) > float(s)
    ]
    merged = coalesce_duck_windows(clipped, default_bridge(fade) if bridge_s is None else float(bridge_s))
    if not merged:
        return []
    pts: list[tuple[float, float]] = [(s0, idle)]
    for start, end, level in merged:
        pts.extend([(max(s0, start - fade), idle), (start, level), (end, level), (min(s1, end + fade), idle)])
    pts.append((s1, idle))
    pts.sort(key=lambda item: item[0])
    out: list[tuple[float, float]] = []
    for t_s, gain in pts:
        if out and abs(out[-1][0] - t_s) < 1e-4:
            out[-1] = (t_s, min(out[-1][1], gain))
        else:
            out.append((t_s, gain))
    return [{"t": round(t_s, 4), "gain": round(gain, 4)} for t_s, gain in out]


def _narration_windows(timeline: dict[str, Any], base_dir: Path | None = None) -> list[tuple[float, float]]:
    windows: list[tuple[float, float]] = []
    for seg in (timeline.get("audio") or {}).get("narration") or ():
        start, dur = float(seg.get("at", 0.0)), seg.get("duration")
        if dur is None and seg.get("file"):
            wav_path = resolve_source(timeline, seg["file"], base_dir)
            if wav_path.is_file():
                try:
                    with wave.open(str(wav_path), "rb") as wf:
                        dur = wf.getnframes() / float(wf.getframerate() or 1)
                except (OSError, wave.Error):
                    dur = 0.0
        dur_f = float(dur or 0.0)
        if dur_f > 0:
            windows.append((start, start + dur_f))
    return windows


def bgm_duck_level(duck: dict[str, Any] | None, bgm_gain: float) -> float | None:
    """Return ducked BGM gain under narration only when explicitly configured below `bgm_gain`."""
    raw = (duck or {}).get("bgm_under_narration")
    if raw is None:
        return None
    val = max(0.0, float(raw))
    return val if val < bgm_gain else None


def ducking_keyframes(timeline: dict[str, Any], *, base_dir: Path | None = None) -> dict[str, list[dict[str, float]]]:
    """Derive canonical `{"original": [...], "bgm": [...]}` keyframes from `timeline.json` v3."""
    _spans, total_dur = timeline_video_spans(timeline)
    if total_dur <= 0:
        return {"original": [], "bgm": []}
    duck = (timeline.get("mix") or {}).get("duck") or {}
    fade_s = float(duck.get("fade_s", 0.25))
    bridge_s = float(duck.get("bridge_s", default_bridge(fade_s)))
    orig_under = float(duck.get("under_narration", 0.18))
    narr_spans = _narration_windows(timeline, base_dir=base_dir)
    bgm_tracks = (timeline.get("audio") or {}).get("bgm") or []
    bgm_idle = float(bgm_tracks[0].get("gain", 0.25)) if bgm_tracks else 0.25
    bgm_under = bgm_duck_level(duck, bgm_idle)
    return {
        "original": ducking_keyframes_for_span([(s, e, orig_under) for s, e in narr_spans], 1.0, fade_s, 0.0, total_dur, bridge_s),
        "bgm": ducking_keyframes_for_span([(s, e, bgm_under) for s, e in narr_spans], bgm_idle, fade_s, 0.0, total_dur, bridge_s)
        if bgm_under is not None else [],
    }


def normalize_wav_rms(
    src_wav: str | Path, dst_wav: str | Path, *, target_rms_dbfs: float = -20.0, peak_limit: float = 0.98
) -> dict[str, float | None]:
    """Normalize a 16-bit PCM WAV to `target_rms_dbfs` with peak guard (stdlib only)."""
    src, dst = Path(src_wav), Path(dst_wav)
    with wave.open(str(src), "rb") as wf:
        ch, sw, sr, frames = wf.getnchannels(), wf.getsampwidth(), wf.getframerate(), wf.getnframes()
        data = wf.readframes(frames)
    if sw != 2:
        raise ValueError(f"Only 16-bit PCM WAV is supported: {src}")
    samples = array.array("h")
    samples.frombytes(data)
    if sys.byteorder != "little":
        samples.byteswap()
    if not samples:
        dst.write_bytes(src.read_bytes())
        return {"rms_dbfs_before": None, "rms_dbfs_after": None, "peak_after": 0.0, "gain_db": 0.0}
    count = len(samples)
    rms = math.sqrt(sum(s * s for s in samples) / count)
    peak = max(max(samples), -min(samples)) / 32768.0
    rms_before = 20.0 * math.log10(max(rms, 1e-9) / 32768.0)
    gain = ((10.0 ** (target_rms_dbfs / 20.0)) * 32768.0) / max(rms, 1e-9)
    if peak > 0:
        gain = min(gain, peak_limit / peak)
    out_samples = array.array("h", bytes(2 * count))
    sq_sum, out_peak = 0, 0
    for idx in range(count):
        val = max(-32768, min(32767, int(round(samples[idx] * gain))))
        out_samples[idx] = val
        sq_sum += val * val
        out_peak = max(out_peak, abs(val))
    if sys.byteorder != "little":
        out_samples.byteswap()
    with wave.open(str(dst), "wb") as wf:
        wf.setnchannels(ch)
        wf.setsampwidth(sw)
        wf.setframerate(sr)
        wf.writeframes(out_samples.tobytes())
    out_rms = math.sqrt(sq_sum / count)
    return {
        "rms_dbfs_before": round(rms_before, 3),
        "rms_dbfs_after": round(20.0 * math.log10(max(out_rms, 1e-9) / 32768.0), 3),
        "peak_after": round(out_peak / 32768.0, 4),
        "gain_db": round(20.0 * math.log10(max(gain, 1e-9)), 3),
    }


@functools.lru_cache(maxsize=1)
def _alimiter_has_latency() -> bool:
    return bool(has_tool("ffmpeg")) and "latency" in (run_cmd(["ffmpeg", "-hide_banner", "-h", "filter=alimiter"], timeout=20).stdout or "")


def _parse_loudnorm_json(text: str) -> dict[str, Any] | None:
    req = {"input_i", "input_tp", "input_lra", "input_thresh", "target_offset"}
    for match in reversed(list(re.finditer(r"\{[\s\S]*?\}", text))):
        try:
            data = json.loads(match.group(0))
        except ValueError:
            continue
        if req <= set(data):
            return data
    return None


def _summary_peak(text: str) -> float | None:
    matches = re.findall(r"Peak:\s*([+-]?\d+(?:\.\d+)?)\b", text.split("Summary:")[-1])
    return float(matches[-1]) if matches else None


def measure_loudness(
    path: str | Path | None = None,
    *,
    inputs: Sequence[str] = (),
    filter_complex: str | None = None,
    audio_map: str = "0:a:0",
    work_dir: Path | None = None,
    target_lufs: float = -14.0,
    true_peak: float = -1.5,
    target_lra: float = 11.0,
) -> dict[str, float] | None:
    """Measure integrated LUFS, true peak (max of loudnorm & ebur128), LRA, and offset."""
    if not has_tool("ffmpeg"):
        return None
    ln_probe = f"loudnorm=I={target_lufs}:TP={true_peak}:LRA={target_lra}:print_format=json"
    script_path: Path | None = None
    try:
        if filter_complex is not None:
            probe_fc = f"{filter_complex};[{audio_map.strip('[]')}]ebur128=peak=true:framelog=quiet,{ln_probe}[lnprobe]"
            f_args, script_path = filter_script_args("filter_complex", probe_fc, work_dir or Path("."))
            cmd = ["ffmpeg", "-hide_banner", "-nostats", *inputs, *f_args, "-map", "[lnprobe]", "-f", "null", "-"]
        else:
            if path is None:
                return None
            cmd = [
                "ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-map", audio_map,
                "-af", f"ebur128=peak=true:framelog=quiet,{ln_probe}", "-f", "null", "-",
            ]
        res = run_cmd(cmd)
    finally:
        if script_path is not None:
            script_path.unlink(missing_ok=True)
    text = f"{res.stdout}\n{res.stderr}"
    data = _parse_loudnorm_json(text) if res.returncode == 0 else None
    if not data:
        return None
    try:
        vals = {
            "integrated": float(data["input_i"]), "true_peak": float(data["input_tp"]),
            "lra": float(data["input_lra"]), "threshold": float(data["input_thresh"]),
            "target_offset": float(data["target_offset"]),
        }
    except (KeyError, TypeError, ValueError):
        return None
    if not all(math.isfinite(v) for v in vals.values()) or vals["threshold"] <= -70.0:
        return None
    ebur_tp = _summary_peak(text)
    if ebur_tp is not None and math.isfinite(ebur_tp):
        vals["true_peak"] = max(vals["true_peak"], ebur_tp)
    return vals


def build_loudnorm_filter(
    measured: dict[str, float] | None,
    *,
    target_lufs: float = -14.0,
    true_peak: float = -1.5,
    target_lra: float = 11.0,
    max_limiter_db: float = 6.0,
) -> tuple[str, dict[str, Any]]:
    """Return `(ffmpeg_filter_str, plan_meta)` for linear two-pass loudnorm + oversampled limiter."""
    tail_limiter = f"alimiter=limit={10.0 ** (true_peak / 20.0):.6f}:level=false"
    if not measured:
        return (
            f"loudnorm=I={target_lufs}:TP={true_peak}:LRA={target_lra}:linear=true,{tail_limiter}",
            {"mode": "single_pass", "target_lufs": target_lufs, "true_peak": true_peak},
        )
    m_i, m_tp, m_lra = measured["integrated"], measured["true_peak"], measured["lra"]
    lra, gain_needed = max(target_lra, m_lra), target_lufs - m_i
    pre_chain, effective_tp, limiter_info = "", m_tp, None
    if m_tp + gain_needed > true_peak and max_limiter_db > 0 and lra <= _LOUDNORM_MAX_LRA:
        ceiling = round(true_peak - LIMITER_HEADROOM_DB, 2)
        pre_gain = min(gain_needed, ceiling + max_limiter_db - m_tp)
        if pre_gain > 0.1:
            lim = 10.0 ** (ceiling / 20.0)
            lat = ":latency=true" if _alimiter_has_latency() else ""
            pre_chain = f"volume={pre_gain:.2f}dB,aresample={_LIMITER_OVERSAMPLE_RATE},alimiter=limit={lim:.6f}:attack=5:release=100:level=false{lat},aresample=48000"
            effective_tp, m_i = ceiling, m_i + pre_gain
            limiter_info = {"pre_gain_db": round(pre_gain, 2), "ceiling_dbtp": ceiling}
    peak_limited = math.floor((true_peak - effective_tp + m_i) * 100) / 100.0 - 0.01
    integrated = round(min(target_lufs, peak_limited), 2)
    if integrated < -70.0 or lra > _LOUDNORM_MAX_LRA:
        return (
            f"loudnorm=I={target_lufs}:TP={true_peak}:LRA={min(_LOUDNORM_MAX_LRA, target_lra)},{tail_limiter}",
            {"mode": "dynamic_fallback", "target_lufs": target_lufs, "true_peak": true_peak},
        )
    ln = (
        f"loudnorm=I={integrated}:TP={true_peak}:LRA={lra:.2f}:linear=true"
        f":measured_I={m_i:.2f}:measured_TP={effective_tp:.2f}:measured_LRA={m_lra:.2f}"
        f":measured_thresh={measured['threshold']:.2f}:offset={measured['target_offset']:.2f}:print_format=summary"
    )
    return f"{pre_chain},{ln},{tail_limiter}" if pre_chain else f"{ln},{tail_limiter}", {
        "mode": "two_pass_linear_limited" if limiter_info else "two_pass_linear",
        "integrated_target": integrated, "true_peak_target": true_peak, "limiter": limiter_info,
    }


def correct_aac_true_peak(
    mp4_path: str | Path,
    reencode_fn: Callable[[float], None],
    *,
    target_tp: float = -1.5,
    initial_target: float | None = None,
    max_tries: int = 3,
) -> dict[str, Any]:
    """Measure delivered AAC true peak; if over `target_tp`, lower pre-encode target and re-encode."""
    peak_target = round(target_tp - CODEC_PEAK_HEADROOM_DB, 2) if initial_target is None else initial_target
    delivered, corrections = measure_loudness(mp4_path), 0
    while delivered is not None and delivered["true_peak"] > target_tp and corrections < max_tries:
        peak_target = round(peak_target - (delivered["true_peak"] - target_tp) - _CODEC_PEAK_MARGIN_DB, 2)
        reencode_fn(peak_target)
        corrections += 1
        delivered = measure_loudness(mp4_path)
    return {
        "integrated": round(delivered["integrated"], 2) if delivered else None,
        "true_peak": round(delivered["true_peak"], 2) if delivered else None,
        "peak_target_dbtp": peak_target, "corrections": corrections,
    }


def pcm_rms_20ms(media: str | Path, lo: float, hi: float) -> list[float]:
    """Return 20 ms linear RMS samples across `[max(0, lo), hi]` via 16 kHz mono PCM decode."""
    lo_c = max(0.0, float(lo))
    dur = float(hi) - lo_c
    if dur < 0.04 or not has_tool("ffmpeg"):
        return []
    res = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", f"{lo_c:.3f}", "-t", f"{dur:.3f}", "-i", str(media),
         "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
        capture_output=True, timeout=60,
    )
    if res.returncode != 0:
        return []
    pcm = array.array("h")
    pcm.frombytes(res.stdout[:len(res.stdout) // 2 * 2])
    if sys.byteorder != "little":
        pcm.byteswap()
    return [math.sqrt(sum(v * v for v in pcm[i * 320:(i + 1) * 320]) / 320) for i in range(len(pcm) // 320)]


def detect_subtitle_offset_hints(
    media: str | Path, blocks: Sequence[tuple[str, Sequence[dict[str, Any]]]],
    segs: Sequence[dict[str, Any]], src_label: str,
) -> list[str]:
    """Detect edge speech bleed and systematic transcript shift against local PCM audio."""
    if not blocks or not segs or not Path(media).is_file():
        return []
    hints: list[str] = []
    shifts: list[float] = []
    text_segs = [s for s in segs if str(s.get("text") or "").strip()]
    for iid, parts in blocks:
        win_lo = max(0.0, min(p["in"] for p in parts) - 1.5)
        win_hi = max(p["out"] for p in parts) + 1.5
        rms = pcm_rms_20ms(media, win_lo, win_hi)
        if len(rms) < 10:
            continue
        dbs = [20.0 * math.log10(max(r, 1e-9) / 32768.0) for r in rms]
        s_dbs = sorted(dbs)
        floor_db = s_dbs[int(0.15 * (len(s_dbs) - 1))]
        speech_db = s_dbs[int(0.85 * (len(s_dbs) - 1))]
        if speech_db - floor_db < 12.0:
            continue
        thr = min(speech_db - 4.0, max(-34.0, floor_db + 10.0))

        def _max_db(t0: float, t1: float) -> float:
            i0 = max(0, int((t0 - win_lo) / 0.02))
            i1 = min(len(dbs), int(math.ceil((t1 - win_lo) / 0.02)))
            return max(dbs[i0:i1]) if i1 > i0 else -99.0

        for p in parts:
            g = p["segs"]
            if g and g[0].get("text") and p["in"] < g[0]["start"] - 0.08 and _max_db(p["in"], min(p["in"] + 0.12, g[0]["start"] - 0.04)) >= thr:
                hints.append(f"{iid}: audio at cut-in {p['in']:.2f}s is active before subtitle {g[0]['start']:.2f}s; check for previous-line bleed or subtitle offset")
            if g and g[-1].get("text") and p["out"] > g[-1]["end"] + 0.08 and _max_db(max(p["out"] - 0.12, g[-1]["end"] + 0.04), p["out"]) >= thr:
                hints.append(f"{iid}: audio at cut-out {p['out']:.2f}s is still active after subtitle {g[-1]['end']:.2f}s; check for clipped tail or subtitle offset")

        for idx, s in enumerate(text_segs):
            if s["end"] <= win_lo + 0.5 or s["start"] >= win_hi - 0.5:
                continue
            prev_end = text_segs[idx - 1]["end"] if idx > 0 else 0.0
            nxt_start = text_segs[idx + 1]["start"] if idx + 1 < len(text_segs) else win_hi + 2.0
            if s["start"] - prev_end >= 0.45:
                k0 = max(3, int((s["start"] - 1.2 - win_lo) / 0.02))
                k1 = min(len(dbs) - 3, int((min(s["start"] + 1.2, s["end"] + 0.6) - win_lo) / 0.02))
                cands = [win_lo + k * 0.02 - s["start"] for k in range(k0, k1)
                         if all(dbs[j] < thr - 3.0 for j in range(k - 3, k)) and all(dbs[j] >= thr for j in range(k, k + 3))]
                if cands:
                    shifts.append(min(cands, key=abs))
            if nxt_start - s["end"] >= 0.45:
                k0 = max(3, int((max(s["start"] - 0.6, s["end"] - 1.2) - win_lo) / 0.02))
                k1 = min(len(dbs) - 3, int((s["end"] + 1.2 - win_lo) / 0.02))
                cands = [win_lo + k * 0.02 - s["end"] for k in range(k0, k1)
                         if all(dbs[j] >= thr for j in range(k - 3, k)) and all(dbs[j] < thr - 3.0 for j in range(k, k + 3))]
                if cands:
                    shifts.append(min(cands, key=abs))

    if len(shifts) >= 2:
        med = statistics.median(shifts)
        agree = sum(1 for d in shifts if abs(d - med) <= 0.30)
        if abs(med) >= 0.25 and agree >= max(2, len(shifts) // 2 + 1):
            hints.append(f"{src_label}: subtitle timestamps appear shifted by {med:+.2f}s vs audio ({agree}/{len(shifts)} edges); align external/multi-lang subtitles to prevent clipping or previous-line bleed")
    return hints


def _active_rms_db(samples: Sequence[float]) -> float | None:
    vals = sorted(20.0 * math.log10(max(r, 1e-9) / 32768.0) for r in samples if r > 1e-6)
    active = [db for db in vals if db > -50.0]
    if not active:
        return None
    # Upper-half RMS approximates speech loudness reliably even on short (<1s) clips.
    top = active[len(active) // 3:]
    lin = [10.0 ** (db / 20.0) for db in top]
    return 20.0 * math.log10(math.sqrt(sum(v * v for v in lin) / len(lin)))


def _sample_audible_orig(spans: Sequence[dict[str, Any]], timeline: dict[str, Any], base_dir: Path | None, limit: int = 8, cap_s: float = 6.0) -> list[float]:
    aud = [sp for sp in spans if str(sp["clip"].get("audio", "keep")).lower() != "mute" and float(sp["clip"].get("audio_gain", 1.0)) > 0][:limit]
    out: list[float] = []
    for sp in aud:
        aref, ain = clip_audio_ref(sp)
        out.extend(r * float(sp["clip"].get("audio_gain", 1.0)) for r in pcm_rms_20ms(resolve_source(timeline, aref, base_dir), ain, ain + min(cap_s, sp["timeline_end"] - sp["timeline_start"])))
    return out


def auto_balance_voice_gains(
    spans: Sequence[dict[str, Any]], narrs: Sequence[dict[str, Any]], timeline: dict[str, Any], base_dir: Path | None = None,
    *, tolerance_db: float = 1.0, max_boost_db: float = 8.0, max_cut_db: float = 6.0,
) -> dict[str, Any]:
    """Measure active narration vs audible original dialogue levels and return a linear narration scale factor."""
    if not narrs or not spans:
        return {"applied": False, "narration_scale": 1.0, "reason": "single_voice_layer"}
    orig_samples = _sample_audible_orig(spans, timeline, base_dir, limit=8, cap_s=6.0)
    narr_samples = [r * float(n.get("gain", 1.0)) for n in narrs[:8] if float(n.get("gain", 1.0)) > 0 for r in pcm_rms_20ms(n["path"], 0.0, min(6.0, float(n["duration"])))]
    orig_db, narr_db = _active_rms_db(orig_samples), _active_rms_db(narr_samples)
    if orig_db is None or narr_db is None:
        return {"applied": False, "narration_scale": 1.0, "orig_db": orig_db, "narration_db": narr_db}
    diff_db = orig_db - narr_db
    if abs(diff_db) <= tolerance_db:
        return {"applied": False, "narration_scale": 1.0, "orig_db": round(orig_db, 2), "narration_db": round(narr_db, 2), "delta_db": round(diff_db, 2)}
    adj_db = max(-max_cut_db, min(max_boost_db, diff_db))
    return {"applied": True, "narration_scale": round(10.0 ** (adj_db / 20.0), 4), "adjust_db": round(adj_db, 2), "orig_db": round(orig_db, 2), "narration_db": round(narr_db, 2), "delta_db": round(diff_db, 2)}


def measure_voice_bgm_snr_db(
    spans: Sequence[dict[str, Any]], narrs: Sequence[dict[str, Any]], timeline: dict[str, Any], base_dir: Path | None = None,
    *, voice_bal: dict[str, Any] | None = None,
) -> float | None:
    """Estimate active speech-to-BGM level margin (dB) for render telemetry."""
    bgms = (timeline.get("audio") or {}).get("bgm") or ()
    if not bgms:
        return None
    b0 = bgms[0]
    bpath, bgain, bin_s = resolve_source(timeline, str(b0["source"]), base_dir), float(b0.get("gain", 0.25)), float(b0.get("in", 0.0))
    bgm_db = _active_rms_db([r * bgain for r in pcm_rms_20ms(bpath, bin_s, bin_s + 6.0)]) if (bgain > 0 and bpath.is_file()) else None
    if bgm_db is None:
        return None
    bal = voice_bal or auto_balance_voice_gains(spans, narrs, timeline, base_dir)
    v_levels = [float(bal[k]) for k in ("orig_db", "narration_db") if bal.get(k) is not None]
    if not v_levels:
        v_s = [r * float(n.get("gain", 1.0)) for n in narrs[:4] for r in pcm_rms_20ms(n["path"], 0.0, min(4.0, float(n["duration"])))] or _sample_audible_orig(spans, timeline, base_dir, limit=4, cap_s=4.0)
        vd = _active_rms_db(v_s)
        if vd is not None:
            v_levels.append(vd)
    return round(max(v_levels) - bgm_db, 2) if v_levels else None


def clip_audio_ref(span: dict[str, Any]) -> tuple[str, float]:
    c = span["clip"]
    return str(c.get("audio_source") or span["source"]), float(c["audio_in"] if c.get("audio_in") is not None else span["in"])


def end_fade_window(
    spans: Sequence[dict[str, Any]], narrs: Sequence[dict[str, Any]], subtitles: Sequence[dict[str, Any]], total_dur: float, req_fade_s: float
) -> tuple[tuple[float, float] | None, str | None]:
    if req_fade_s <= 0 or total_dur <= 0:
        return None, None
    voice_ends = [float(n["end"]) for n in narrs]
    voice_ends.extend(
        sp["timeline_start"] + (min(sp["out"], float(kw[1])) - sp["in"]) / sp["speed"]
        for sp in spans for kw in (sp["clip"].get("keep_windows") or ())
        if min(sp["out"], float(kw[1])) > max(sp["in"], float(kw[0]))
    )
    voice_ends.extend(float(s["end"]) for s in subtitles if str(s.get("text") or "").strip())
    last_voice = max(voice_ends, default=0.0)
    safe_start = max(0.0, total_dur - req_fade_s, last_voice)
    fade_dur = total_dur - safe_start
    if fade_dur < 0.05:
        return None, f"end_fade {req_fade_s:.2f}s skipped: last speech ends at {last_voice:.2f}s (video {total_dur:.2f}s)"
    warn = f"end_fade clamped from {req_fade_s:.2f}s to {fade_dur:.2f}s after last speech ({last_voice:.2f}s)" if fade_dur < req_fade_s - 0.02 else None
    return (round(safe_start, 4), round(fade_dur, 4)), warn
