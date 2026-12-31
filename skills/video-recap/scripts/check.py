#!/usr/bin/env python3
"""Minimal physical-only media verifier emitting check.json v1 (zero subjective editorial blocking)."""

from __future__ import annotations

import argparse
import array
import json
import math
import re
import statistics
import subprocess
import sys
import tempfile
import wave
from pathlib import Path
from typing import Any, Sequence

from _audio import measure_loudness
from _common import canvas_cover_aspect, check_cold_open_hollow, check_opening_immediate_repeat, has_tool, load_json, parse_fps, probe_media, resolve_source, run_cmd, save_json, timeline_video_spans
from _qc_probes import (
    build_qa_report_html, check_cover_candidates, compare_with_reference, probe_border_bars,
    probe_flash_and_residual, probe_motion_and_luma, probe_portrait_and_mouth, probe_speech_tail_and_offset,
)
from _subtitles import check_subtitle_structure, wrap_subtitle_text
from _vision import build_transitions_preview, cut_sheet, scan_frame_changes, span_edge_focus

__all__ = ["check_media", "main"]

_BLACK_RE = re.compile(r"black_start:(\d+(?:\.\d+)?)\s+black_end:(\d+(?:\.\d+)?)\s+black_duration:(\d+(?:\.\d+)?)")
_FREEZE_START_RE = re.compile(r"freeze_start:\s*(\d+(?:\.\d+)?)")
_FREEZE_DUR_RE = re.compile(r"freeze_duration:\s*(\d+(?:\.\d+)?)")
_SILENCE_DUR_RE = re.compile(r"silence_duration:\s*(\d+(?:\.\d+)?)")
_QUOTE_RE = re.compile(r"[「“]([^」”\n]{4,60})[」”]")
_TS_RE = re.compile(r"(?<![\d.])(\d{1,2}):(\d{2})(?::(\d{2}))?(?![\d.])")
_ASPECT_TOKENS = frozenset({"1:1", "2:3", "3:2", "3:4", "4:3", "4:5", "9:16", "16:9", "16:10", "21:9"})
_NORM_RE = re.compile(r"[\s，。！？、；：“”\"'‘’「」『』,.!?;:()（）—…\-]+")


def _entry(status: str, detail: str, evidence: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"status": status, "detail": detail, "evidence": evidence or {}}


def _decode_check(media: Path) -> dict[str, Any]:
    if not has_tool("ffmpeg"):
        return _entry("skip", "ffmpeg unavailable")
    for label, extra in (("head", ["-t", "2"]), ("tail", ["-sseof", "-2"])):
        res = run_cmd(["ffmpeg", "-v", "error", "-xerror", *extra, "-i", str(media), "-f", "null", "-"], timeout=60)
        if res.returncode != 0:
            return _entry("fail", f"{label} decode error", {"stderr": (res.stderr or "").strip()[:300]})
    return _entry("pass", "head+tail decoded with -xerror")


def _scan_visual(media: Path) -> tuple[list[dict[str, float]], list[dict[str, float]]]:
    if not has_tool("ffmpeg"):
        return [], []
    res = run_cmd(["ffmpeg", "-hide_banner", "-i", str(media), "-vf", "blackdetect=d=0.5:pix_th=0.10,freezedetect=n=-60dB:d=2.0", "-f", "null", "-"], timeout=120)
    err = res.stderr or ""
    blacks = [{"start": round(float(m.group(1)), 3), "end": round(float(m.group(2)), 3), "duration": round(float(m.group(3)), 3)} for m in _BLACK_RE.finditer(err)]
    freezes, f_start = [], None
    for line in err.splitlines():
        if ms := _FREEZE_START_RE.search(line):
            f_start = float(ms.group(1))
        if (md := _FREEZE_DUR_RE.search(line)) and f_start is not None:
            dur = float(md.group(1))
            freezes.append({"start": round(f_start, 3), "end": round(f_start + dur, 3), "duration": round(dur, 3)})
            f_start = None
    return blacks, freezes


def _scan_dead_air(media: Path, min_s: float = 3.0) -> list[float]:
    if not has_tool("ffmpeg"):
        return []
    res = run_cmd(["ffmpeg", "-hide_banner", "-i", str(media), "-af", f"silencedetect=noise=-55dB:d={min_s:.2f}", "-f", "null", "-"], timeout=120)
    return [round(float(m.group(1)), 3) for m in _SILENCE_DUR_RE.finditer(res.stderr or "")]


def _scan_edge_audio(media: Path, timeline: dict[str, Any] | None, spans: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    if not timeline or not spans:
        return []
    warns: list[dict[str, Any]] = []
    narrs = [(n.get("id"), float(n.get("at", 0.0)), float(n.get("at", 0.0)) + float(n.get("duration") or 0.0)) for n in (timeline.get("audio") or {}).get("narration") or ()]
    for s in spans:
        c = s["clip"]
        if str(c.get("audio", "keep")) != "mute" and float(c.get("audio_gain", 1.0)) > 0 and not c.get("keep_windows"):
            for nid, n0, n1 in narrs:
                if n1 > n0 and s["timeline_start"] < n1 - 0.05 and s["timeline_end"] > n1 + 0.35:
                    warns.append({"code": "narration_bed_audio_leak", "clip_id": s["id"], "narration_id": nid, "tail_s": round(s["timeline_end"] - n1, 3)})
    if not has_tool("ffmpeg") or not media.is_file():
        return warns
    with tempfile.TemporaryDirectory(prefix="chk_edge_") as td:
        wav_p = Path(td) / "a.wav"
        if run_cmd(["ffmpeg", "-y", "-v", "error", "-i", str(media), "-vn", "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(wav_p)], timeout=60).returncode != 0 or not wav_p.is_file():
            return warns
        with wave.open(str(wav_p), "rb") as wf:
            sr, samples = wf.getframerate(), array.array("h", wf.readframes(wf.getnframes()))
    def _rms_db(t0: float, t1: float) -> float:
        seg = samples[max(0, int(t0 * sr)) : min(len(samples), int(t1 * sr))]
        return 20.0 * math.log10(max(math.sqrt(sum(x * x for x in seg) / len(seg)), 1e-9) / 32768.0) if seg else -99.0
    for i, s in enumerate(spans):
        if str(s["clip"].get("audio", "keep")) == "mute" or float(s["clip"].get("audio_gain", 1.0)) <= 0:
            continue
        if i > 0 and (spans[i - 1]["source"] != s["source"] or abs(spans[i - 1]["out"] - s["in"]) > 0.05):
            if (db := _rms_db(s["timeline_start"], s["timeline_start"] + 0.08)) > -22.0:
                warns.append({"code": "edge_speech_truncation", "clip_id": s["id"], "edge": "in", "rms_dbfs": round(db, 1)})
        if i + 1 < len(spans) and (spans[i + 1]["source"] != s["source"] or abs(s["out"] - spans[i + 1]["in"]) > 0.05):
            if (db := _rms_db(s["timeline_end"] - 0.08, s["timeline_end"])) > -22.0:
                warns.append({"code": "edge_speech_truncation", "clip_id": s["id"], "edge": "out", "rms_dbfs": round(db, 1)})
    return warns


def _scan_edge_luma(media: Path, dur: float, end_fade_s: float) -> list[dict[str, Any]]:
    if not has_tool("ffmpeg") or dur < 0.5:
        return []
    hints: list[dict[str, Any]] = []
    for tag, s0, s1 in (("head", 0.0, min(3.0, dur)), ("tail", max(0.0, dur - 3.0), max(0.0, dur - max(0.0, end_fade_s)))):
        if s1 - s0 < 0.5:
            continue
        res = subprocess.run(
            ["ffmpeg", "-v", "error", "-ss", f"{s0:.3f}", "-t", f"{s1 - s0:.3f}", "-i", str(media),
             "-vf", "fps=2,scale=64:48,format=gray", "-f", "rawvideo", "-"],
            capture_output=True, timeout=30,
        )
        raw = res.stdout or b""
        if res.returncode != 0 or len(raw) < 3072:
            continue
        frame_means = [sum(raw[i * 3072:(i + 1) * 3072]) / 3072.0 for i in range(len(raw) // 3072)]
        mean_y, min_y = sum(frame_means) / len(frame_means), min(frame_means)
        if mean_y < 28.0 or min_y < 16.0:
            hints.append({"check": "visual_health", "code": f"dark_{tag}_frames", "mean_y": round(mean_y, 1),
                          "min_y": round(min_y, 1), "detail": f"{tag} frames very dark (mean_y={mean_y:.1f}, min_y={min_y:.1f})"})
    return hints


def _framing_hints(timeline: dict[str, Any] | None, base_dir: Path | None) -> list[dict[str, Any]]:
    if not timeline:
        return []
    hints: list[dict[str, Any]] = []
    clips = timeline.get("video") or ()
    aspect = canvas_cover_aspect(timeline)
    if aspect is not None and aspect < 0.9:
        src_dims: dict[str, tuple[int, int]] = {}
        unfocused: list[str] = []
        for idx, c in enumerate(clips):
            if c.get("focus") is not None or c.get("pan") is not None or c.get("crop"):
                continue
            ref = str(c.get("source") or "")
            if ref not in src_dims:
                sp = resolve_source(timeline, ref, base_dir)
                if sp.is_file():
                    try:
                        inf = probe_media(sp)
                        src_dims[ref] = (int(inf.get("width") or 0), int(inf.get("height") or 0))
                    except Exception:
                        src_dims[ref] = (0, 0)
                else:
                    src_dims[ref] = (0, 0)
            sw, sh = src_dims[ref]
            if sw > sh > 0:
                unfocused.append(str(c.get("id") or f"v{idx + 1}"))
        if unfocused:
            hints.append({"check": "visual_health", "code": "unfocused_portrait_cover", "clip_ids": unfocused[:8],
                          "detail": f"{len(unfocused)} landscape clip(s) use portrait cover without focus/crop; verify faces are centered"})
    def edge(c: dict[str, Any], side: str) -> Any:
        return span_edge_focus({"clip": c, "duration": (float(c.get("out", 0.0)) - float(c.get("in", 0.0))) / float(c.get("speed") or 1.0)}, side)
    for i, (p, q) in enumerate(zip(clips, clips[1:]), start=1):
        if p.get("source") == q.get("source") and 0.0 < float(q.get("in", 0.0)) - float(p.get("out", 0.0)) <= 4.0:
            if edge(p, "end") != edge(q, "start") or p.get("crop") != q.get("crop"):
                hints.append({"check": "visual_health", "code": "same_source_framing_jump",
                              "clip_ids": [p.get("id", f"v{i}"), q.get("id", f"v{i + 1}")],
                              "detail": "adjacent clips from same source jump pause with different focus/crop"})
    return hints


def _check_promo_alignment(promo_path: Path | None, timeline: dict[str, Any] | None, dur: float) -> tuple[bool, list[dict[str, Any]]]:
    if not promo_path or not promo_path.is_file() or not timeline:
        return False, []
    text = promo_path.read_text(encoding="utf-8", errors="replace")
    parts = [str(s.get("text") or "") for s in (timeline.get("subtitles") or ())]
    parts.extend(str(n.get("text") or "") for n in (timeline.get("audio") or {}).get("narration") or ())
    parts.extend(str(n.get("spoken_text") or "") for n in (timeline.get("audio") or {}).get("narration") or ())
    parts.append(str((timeline.get("meta") or {}).get("title") or ""))
    corpus = _NORM_RE.sub("", " ".join(parts))
    hints: list[dict[str, Any]] = []
    seen_q: set[str] = set()
    for m in _QUOTE_RE.finditer(text):
        q = m.group(1).strip()
        nq = _NORM_RE.sub("", q)
        if len(nq) >= 4 and nq not in seen_q:
            seen_q.add(nq)
            if nq not in corpus:
                hints.append({"check": "subtitle_and_timing", "code": "promo_quote_mismatch", "quote": q,
                              "detail": f"PROMO.md quote not found in timeline narration/subtitles: {q}"})
    for m in _TS_RE.finditer(text):
        raw_ts = m.group(0)
        if raw_ts in _ASPECT_TOKENS:
            continue
        a, b, c = int(m.group(1)), int(m.group(2)), m.group(3)
        if (c is None and b >= 60) or (c is not None and (b >= 60 or int(c) >= 60)):
            continue
        sec = (a * 3600 + b * 60 + int(c)) if c is not None else (a * 60 + b)
        if sec > dur + 0.5:
            hints.append({"check": "subtitle_and_timing", "code": "promo_timestamp_out_of_range", "timestamp": raw_ts,
                          "seconds": sec, "video_end": round(dur, 2),
                          "detail": f"PROMO.md timestamp {raw_ts} ({sec}s) exceeds video duration {dur:.2f}s"})
    return True, hints


def _render_tile_sheet(media: Path, timestamps: Sequence[float], out_img: Path) -> str | None:
    if not timestamps or not has_tool("ffmpeg"):
        return None
    out_img.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="chk_insp_") as td:
        tmp = Path(td)
        for idx, t_s in enumerate(timestamps):
            run_cmd(["ffmpeg", "-y", "-v", "error", "-ss", f"{max(0.0, t_s):.3f}", "-i", str(media),
                     "-frames:v", "1", "-vf", "scale=256:-2", "-q:v", "3", str(tmp / f"t_{idx:02d}.jpg")], check=True)
        cols = min(3, len(timestamps))
        rows = (len(timestamps) + cols - 1) // cols
        run_cmd(["ffmpeg", "-y", "-v", "error", "-framerate", "1", "-i", str(tmp / "t_%02d.jpg"),
                 "-vf", f"tile={cols}x{rows}:padding=2:margin=2:color=black", "-frames:v", "1", "-q:v", "3", str(out_img)], check=True)
    return str(out_img)


def _build_inspect_sheets(media: Path, dur: float, timeline: dict[str, Any] | None, out_dir: Path, cover_ts: Sequence[float] = (), *, fps: float = 25.0, spans: Sequence[dict[str, Any]] = ()) -> dict[str, str]:
    sheets: dict[str, str] = {}
    if dur <= 0:
        return sheets
    head_ts = [min(max(0.0, dur - 0.05), min(3.0, dur) * (i + 0.5) / 6.0) for i in range(6)]
    tail_s0 = max(0.0, dur - 3.0)
    tail_ts = [min(max(0.0, dur - 0.05), tail_s0 + (dur - tail_s0) * (i + 0.5) / 6.0) for i in range(6)]
    for key, ts in (("head_3s", head_ts), ("tail_3s", tail_ts), ("cover_candidates", cover_ts)):
        if ts and (p := _render_tile_sheet(media, ts, out_dir / f"{key}.jpg")):
            sheets[key] = p
    narrs = sorted((timeline or {}).get("audio", {}).get("narration") or (), key=lambda n: float(n.get("at", 0.0))) if timeline else []
    if narrs:
        pick = narrs if len(narrs) <= 6 else [narrs[int(i * len(narrs) / 6)] for i in range(6)]
        pts = [min(max(0.0, dur - 0.05), float(n.get("at", 0.0)) + float(n.get("duration") or 0.4) * 0.5) for n in pick]
        if p := _render_tile_sheet(media, pts, out_dir / "narr_frames.jpg"):
            sheets["narr_frames"] = p
    if spans and (p := build_transitions_preview(media, dur, fps, spans, out_dir / "transitions_preview.jpg")):
        sheets["transitions_preview"] = p
    return sheets


def _cut_review(media, fps, dur, spans, hints, inspect_dir, limitations):
    edits = {round(sp["timeline_start"] * fps) for sp in spans[1:]}
    summary = {"frames_scanned": 0, "candidate_count": 0, "source_warnings": len(hints), "sheets": 0}
    try:
        total, runs = scan_frame_changes(media, fps, sorted(edits), dur)
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
        limitations.append(f"成片切点扫描未完成，请手动核对切点前后画面。{str(exc)[:160]}")
        return summary
    summary.update(frames_scanned=total, candidate_count=len(runs))
    rendered = []
    for a, b, code in runs:
        clips = [sp for sp in spans if round(sp["timeline_start"] * fps) < b and round(sp["timeline_end"] * fps) > a]
        ids = [sp["id"] for sp in clips]
        nearby = sorted(n for n in range(a, b + 1) if n in edits)
        if code == "rendered_cut_offset":
            kind = "画面切换早于计划" if b in edits else "画面切换晚于计划"
        else:
            kind = "两次突变间的短画面"
        repair = ("检查前镜出点，确认误带后回收尾帧" if b in edits else
                  "检查后镜入点，确认误带后跳过头帧" if a in edits else
                  "核对两侧源切点，确认误带后调整取景区间" if nearby else "核对源片内切镜或叠层起止")
        repair += "。保留有意快切，改画面时保持对白、字幕和拍点同步，重导复查。"
        rendered.append({"check": "visual_health", "code": code, "clip_ids": ids, "cut_frames": nearby,
                         "frame_range": [a, b], "at_s": round(a / fps, 6), "end_s": round(b / fps, 6),
                         "detail": f"{kind}，{a/fps:.3f}–{b/fps:.3f}s，{b-a} 帧，{' / '.join(map(str, ids))}",
                         "repair_hint": repair})
    hints[:0] = rendered
    if inspect_dir:
        if len(hints) > 24:
            limitations.append("仅为前 24 条切点提示生成拼图，其余请按时间码逐帧复看。")
        for h in hints[:24]:
            a, b = h.get("frame_range") or [round(h.get("preview_s", h["at_s"]) * fps), 0]
            b = b or a + max(1, round(h.get("duration_s", 0) * fps))
            if 0 <= a < b <= total:
                try:
                    h["sheet"] = str(cut_sheet(media, fps, a, b, total, Path(inspect_dir)))
                    summary["sheets"] += 1
                except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
                    limitations.append(f"切点拼图生成中断，仍可按帧号复核。{str(exc)[:120]}")
                    break
    return summary


def check_media(
    media_path: str | Path,
    *,
    timeline: dict[str, Any] | None = None,
    timeline_path: str | Path | None = None,
    promo_path: str | Path | None = None,
    inspect_dir: str | Path | None = None,
    probe_path: str | Path | None = None,
    transcript_path: str | Path | Sequence[str | Path] | None = None,
    separate_report: str | Path | None = None,
    allow_download: bool = True, compare_media: str | Path | None = None,
    reference_path: str | Path | None = None, face_detector=None,
) -> dict[str, Any]:
    """Run all 7 physical-only checks and return check.json v1 payload."""
    media = Path(media_path)
    base_dir = Path(timeline_path).resolve().parent if timeline_path else None
    limitations = ["Physical checks only: story arc, framing taste, BGM fit, and subtitle prose require Agent or human review."]
    checks: dict[str, dict[str, Any]] = {}
    review_hints: list[dict[str, Any]] = []
    telemetry: dict[str, Any] = {
        "duration_s": 0.0, "clip_count": 0, "median_clip_s": 0.0, "lufs_i": None,
        "true_peak_dbtp": None, "black_spans": [], "freeze_spans": [],
        "flash_sliver_warnings": [], "edge_audio_warnings": [],
    }

    # 1. container_valid
    info: dict[str, Any] | None = None
    if not media.is_file() or media.stat().st_size == 0:
        checks["container_valid"] = _entry("fail", f"Missing or empty media file: {media}")
        for key in ("decode_integrity", "geometry_and_cfr", "av_sync", "audio_health", "visual_health", "subtitle_and_timing"):
            checks[key] = _entry("skip", "Skipped because container_valid failed")
        return {"schema_version": 1, "media": str(media), "timeline": str(timeline_path) if timeline_path else None, "ok": False, "checks": checks, "review_hints": review_hints, "telemetry": telemetry, "limitations": limitations}

    try:
        info = probe_media(media)
        if not info.get("has_video") or info.get("duration_s", 0.0) <= 0:
            checks["container_valid"] = _entry("fail", "No playable video stream or zero duration", info)
        else:
            checks["container_valid"] = _entry("pass", f"{info.get('format_name')}, video+{'audio' if info.get('has_audio') else 'no-audio'}, {info['size_bytes']}B", {"size_bytes": info["size_bytes"], "duration_s": info["duration_s"]})
    except Exception as exc:
        checks["container_valid"] = _entry("fail", f"ffprobe failed: {exc}")

    dur = float((info or {}).get("duration_s") or 0.0)
    telemetry["duration_s"] = round(dur, 4)

    # 2. decode_integrity
    checks["decode_integrity"] = _decode_check(media) if info else _entry("skip", "No probed container")

    # 3. geometry_and_cfr
    if info and info.get("has_video"):
        w, h, pix, problems = info["width"], info["height"], info.get("pix_fmt"), []
        if w % 2 != 0 or h % 2 != 0:
            problems.append(f"odd dimensions {w}x{h}")
        if pix != "yuv420p":
            problems.append(f"pix_fmt={pix} (expected yuv420p)")
        if timeline and timeline.get("canvas"):
            c = timeline["canvas"]
            if c.get("width") and int(c["width"]) != w:
                problems.append(f"width {w} != canvas {c['width']}")
            if c.get("height") and int(c["height"]) != h:
                problems.append(f"height {h} != canvas {c['height']}")
            if c.get("fps") and abs(float(info["fps"]) - float(parse_fps(c["fps"]))) > 0.25:
                problems.append(f"fps {info['fps']} != canvas {float(parse_fps(c['fps'])):.3f}")
        checks["geometry_and_cfr"] = _entry("fail" if problems else "pass", "; ".join(problems) if problems else f"{w}x{h} {pix} @ {info.get('fps_rational')}", {"width": w, "height": h, "pix_fmt": pix, "fps": info.get("fps")})
    else:
        checks["geometry_and_cfr"] = _entry("skip", "No video stream")

    # 4. av_sync
    expected_dur, spans = None, []
    if timeline and timeline.get("video"):
        spans, expected_dur = timeline_video_spans(timeline, default_fps=(info or {}).get("fps_rational"))
        durs = [s["duration"] for s in spans]
        telemetry["clip_count"] = len(spans)
        telemetry["median_clip_s"] = round(statistics.median(durs), 3) if durs else 0.0
        telemetry["flash_sliver_warnings"] = [{"id": s["id"], "duration_s": round(s["duration"], 4), "at_s": s["timeline_start"]} for s in spans if s["duration"] < 0.1]

    sync_issues = []
    if info and info.get("has_audio") and abs(dur - float(info.get("audio_duration_s") or dur)) > 0.2:
        sync_issues.append(f"video={dur:.3f}s vs audio={float(info.get('audio_duration_s') or dur):.3f}s")
    if expected_dur is not None and abs(dur - expected_dur) > 0.25:
        sync_issues.append(f"actual={dur:.3f}s vs timeline={expected_dur:.3f}s")
    checks["av_sync"] = _entry("fail" if sync_issues else "pass", "; ".join(sync_issues) if sync_issues else f"v={dur:.3f}s" + (f" timeline={expected_dur:.3f}s" if expected_dur else ""), {"duration_s": dur, "expected_duration_s": expected_dur})

    loud: dict[str, Any] | None = None
    # 5. audio_health
    expect_audio = bool((info or {}).get("has_audio"))
    if timeline:
        v_audio = any(str(c.get("audio", "keep")) != "mute" and float(c.get("audio_gain", 1.0)) > 0 for c in timeline.get("video") or ())
        a_sec = timeline.get("audio") or {}
        expect_audio = v_audio or bool(a_sec.get("narration") or a_sec.get("bgm") or a_sec.get("sfx"))
    if not expect_audio:
        checks["audio_health"] = _entry("skip", "Timeline/media is intentionally silent")
        limitations.append("Audio health skipped: no active audio expected.")
    elif not (info and info.get("has_audio")):
        checks["audio_health"] = _entry("fail", "Expected audio stream is missing")
    else:
        loud = measure_loudness(media)
        if not loud:
            checks["audio_health"] = _entry("fail", "Audio stream is silent or unmeasurable")
        else:
            telemetry["lufs_i"], telemetry["true_peak_dbtp"] = round(loud["integrated"], 2), round(loud["true_peak"], 2)
            a_fails = [f"clipping true_peak={loud['true_peak']:.2f} dBTP > 0.0"] if loud["true_peak"] > 0.0 else []
            a_warns: list[str] = []
            if loud["integrated"] < -55.0:
                a_warns.append(f"near-silent integrated={loud['integrated']:.2f} LUFS")
                review_hints.append({"check": "audio_health", "code": "near_silent_audio", "lufs_i": telemetry["lufs_i"], "detail": a_warns[-1]})
            dead_air = _scan_dead_air(media, min_s=3.0) if dur >= 4.0 else []
            if dead_air:
                a_warns.append(f"{len(dead_air)} dead-air span(s) >= 3s")
                review_hints.append({"check": "audio_health", "code": "dead_air", "spans_s": dead_air, "detail": a_warns[-1]})
            edge_warns = _scan_edge_audio(media, timeline, spans)
            tail_offset_warns = probe_speech_tail_and_offset(
                media, dur, timeline, spans, base_dir=base_dir,
                transcript_path=transcript_path, separate_report=separate_report,
            )
            telemetry["edge_audio_warnings"] = edge_warns
            if edge_warns:
                a_warns.append(f"{len(edge_warns)} edge audio warning(s)")
                review_hints.extend({"check": "audio_health", **w} for w in edge_warns)
            if tail_offset_warns:
                a_warns.append(f"{len(tail_offset_warns)} speech/separation hint(s)")
                review_hints.extend(tail_offset_warns)
            status = "fail" if a_fails else ("warn" if a_warns else "pass")
            detail = "; ".join(a_fails) if a_fails else f"{loud['integrated']:.1f} LUFS, {loud['true_peak']:.1f} dBTP" + (f" ({'; '.join(a_warns)})" if a_warns else "")
            checks["audio_health"] = _entry(status, detail, {"lufs_i": telemetry["lufs_i"], "true_peak_dbtp": telemetry["true_peak_dbtp"], "dead_air_spans_s": dead_air, "edge_audio_warnings": edge_warns})

    # 6. visual_health (soft warn only: black cards / freezes / flash / residual / framing / mouth / motion / cover)
    blacks, freezes = _scan_visual(media)
    edge_dark = _scan_edge_luma(media, dur, float((timeline or {}).get("end_fade_s") or 0.0))
    frame_warns = _framing_hints(timeline, base_dir)
    flash_res_warns = [{"check": "av_sync", "code": "flash_sliver", **w} for w in telemetry["flash_sliver_warnings"]]
    if timeline and spans:
        if not probe_path and base_dir:
            probe_path = base_dir / "media" / "probe.json"
        flash_res_warns.extend(probe_flash_and_residual(spans, timeline, probe_path=probe_path, limitations=limitations))
        flash_res_warns.extend(check_cold_open_hollow(spans) + check_opening_immediate_repeat(spans))
    if info and info.get("has_video") and info.get("fps"):
        telemetry["cut_review"] = _cut_review(media, float(info["fps"]), dur, spans, flash_res_warns, inspect_dir, limitations)
    bar_warns = probe_border_bars(media, dur)
    vision_warns = probe_portrait_and_mouth(media, dur, timeline, spans, base_dir=base_dir, transcript_path=transcript_path, allow_download=allow_download, face_detector=face_detector, limitations=limitations)
    motion_warns = probe_motion_and_luma(media, dur, spans) if spans else []
    cover_rep, cover_warns = check_cover_candidates(media, dur, allow_download=allow_download, face_detector=face_detector, limitations=limitations)
    telemetry["black_spans"], telemetry["freeze_spans"], telemetry["cover_check"] = blacks, freezes, cover_rep
    extra_v_hints = [*flash_res_warns, *edge_dark, *frame_warns, *bar_warns, *vision_warns, *motion_warns, *cover_warns]
    review_hints.extend({"check": "visual_health", "code": "black_span", **b} for b in blacks)
    review_hints.extend({"check": "visual_health", "code": "freeze_span", **f} for f in freezes)
    review_hints.extend(extra_v_hints)
    v_warns = bool(blacks or freezes or extra_v_hints)
    checks["visual_health"] = _entry(
        "warn" if v_warns else "pass",
        f"black_spans={len(blacks)}, freeze_spans={len(freezes)}" + (f", hints={len(extra_v_hints)}" if extra_v_hints else ""),
        {"black_spans": blacks, "freeze_spans": freezes, "edge_dark": edge_dark, "framing_hints": frame_warns, "qc_probe_hints": len(flash_res_warns) + len(bar_warns) + len(vision_warns) + len(cover_warns)},
    )

    # 7. subtitle_and_timing (hard fail only on deterministic non-positive spans; overlaps/trailing are soft warns)
    if not timeline:
        checks["subtitle_and_timing"] = _entry("skip", "No --timeline provided")
    else:
        subs = sorted([s for s in (timeline.get("subtitles") or ()) if str(s.get("text") or "").strip()], key=lambda s: float(s["start"]))
        narrs = sorted((timeline.get("audio") or {}).get("narration") or (), key=lambda n: float(n.get("at", 0.0)))
        struct_hints = check_subtitle_structure(subs, dur, timeline, spans)
        if not subs and not narrs and not struct_hints:
            checks["subtitle_and_timing"] = _entry("skip", "Timeline has no subtitles or narration")
        else:
            t_fails, t_warns = [], [h["detail"] for h in struct_hints]
            review_hints.extend(struct_hints)
            st_cfg = timeline.get("subtitle_style") or {}
            cw_sub = int((timeline.get("canvas") or {}).get("width") or 1080)
            ch_sub = int((timeline.get("canvas") or {}).get("height") or 1920)
            max_c = int(st_cfg.get("max_chars", 16 if ch_sub >= cw_sub else 22))
            strip_p = bool(st_cfg.get("strip_trailing_punct", True))
            for i, s in enumerate(subs):
                st, en = float(s["start"]), float(s["end"])
                if en <= st:
                    t_fails.append(f"subtitle[{i}] non-positive [{st}, {en}]")
                if en > dur + 0.15:
                    msg = f"subtitle[{i}] ends at {en:.2f}s past video {dur:.2f}s"
                    t_warns.append(msg)
                    review_hints.append({"check": "subtitle_and_timing", "code": "subtitle_past_video_end", "index": i, "end": en, "video_end": round(dur, 3), "detail": msg})
                if i > 0 and st < float(subs[i - 1]["end"]) - 0.02:
                    msg = f"subtitle[{i - 1}]/{i} overlap at {st:.2f}s"
                    t_warns.append(msg)
                    review_hints.append({"check": "subtitle_and_timing", "code": "subtitle_overlap", "indices": [i - 1, i], "at": st, "detail": msg})
                wrapped = wrap_subtitle_text(str(s.get("text") or ""), max_c, strip_trailing_punct=strip_p)
                if len(wrapped.splitlines()) > 2:
                    msg = f"subtitle[{i}] at {st:.2f}s wraps into {len(wrapped.splitlines())} lines (> 2)"
                    t_warns.append(msg)
                    review_hints.append({"check": "subtitle_and_timing", "code": "subtitle_exceeds_two_lines", "index": i, "at_s": round(st, 3), "lines": len(wrapped.splitlines()), "detail": msg})
            for i in range(1, len(narrs)):
                prev_end = float(narrs[i - 1].get("at", 0.0)) + float(narrs[i - 1].get("duration") or 0.0)
                cur_at = float(narrs[i].get("at", 0.0))
                if cur_at < prev_end - 0.02:
                    msg = f"narration[{i - 1}]/{i} overlap at {cur_at:.2f}s"
                    t_warns.append(msg)
                    review_hints.append({"check": "subtitle_and_timing", "code": "narration_overlap", "indices": [i - 1, i], "at": cur_at, "detail": msg})
            status = "fail" if t_fails else ("warn" if t_warns else "pass")
            checks["subtitle_and_timing"] = _entry(status, "; ".join(t_fails + t_warns) if (t_fails or t_warns) else f"{len(subs)} subtitles, {len(narrs)} narration segs, 0 collisions")

    p_path = Path(promo_path) if promo_path else (base_dir / "PROMO.md" if base_dir else None)
    promo_checked, promo_hints = _check_promo_alignment(p_path, timeline, dur)
    if promo_checked:
        telemetry["promo_checked"] = True
        telemetry["promo_warnings"] = promo_hints
        review_hints.extend(promo_hints)
        if promo_hints and checks["subtitle_and_timing"]["status"] == "pass":
            checks["subtitle_and_timing"] = _entry("warn", f"{len(promo_hints)} PROMO.md alignment hint(s)")
    r_path = Path(reference_path) if reference_path else (base_dir / "reference_metrics.json" if base_dir and (base_dir / "reference_metrics.json").is_file() else None)
    if r_path:
        ref_cmp = compare_with_reference(r_path, info=info, dur=dur, spans=spans, timeline=timeline, loud=loud)
        if ref_cmp:
            telemetry["reference_comparison"] = ref_cmp
    if inspect_dir and info and info.get("has_video"):
        cov_ts = [c["at_s"] for c in (cover_rep.get("candidates") or ())]
        telemetry["inspect_sheets"] = _build_inspect_sheets(media, dur, timeline, Path(inspect_dir), cover_ts=cov_ts, fps=float(info.get("fps") or 25.0), spans=spans)
    if inspect_dir and info and info.get("has_audio") and has_tool("ffmpeg"):
        aq = Path(inspect_dir) / "audio_qa_16k.wav"
        aq.parent.mkdir(parents=True, exist_ok=True)
        if run_cmd(["ffmpeg", "-y", "-v", "error", "-i", str(media), "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(aq)]).returncode == 0 and aq.is_file():
            telemetry["audio_qa_wav"] = str(aq)
            review_hints.append({"check": "audio_health", "code": "audio_qa_ready", "audio_path": str(aq), "sample_rate": 16000, "channels": 1, "detail": f"已导出 16kHz 单声道听审音频 {aq}，供听查双唱、吞字、截词与音乐盖声"})

    result = {"schema_version": 1, "media": str(media), "timeline": str(timeline_path) if timeline_path else None, "ok": all(row["status"] != "fail" for row in checks.values()), "checks": checks, "review_hints": review_hints, "telemetry": telemetry, "limitations": limitations}
    if inspect_dir and info and info.get("has_video"):
        telemetry["report_html"] = build_qa_report_html(result, media, Path(inspect_dir), compare_media=compare_media)
    return result


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run physical-only + non-blocking QC probes (check.json v1).")
    parser.add_argument("media", help="Rendered media path.")
    parser.add_argument("--timeline", help="Optional canonical timeline.json to verify geometry/sync/timing against.")
    parser.add_argument("--probe", help="Optional probe.json path (enables +/-3 frame residual native cut bleed detection).")
    parser.add_argument("--transcript", action="append", default=[], help="Optional transcript JSON (`path` or `sid=path`; repeatable for multi-source timelines).")
    parser.add_argument("--separate-report", help="Optional separate.py report JSON to forward vocal-drop review hints.")
    parser.add_argument("--promo", help="Optional PROMO.md path to check quotes/timestamps against timeline (defaults to PROMO.md next to --timeline).")
    parser.add_argument("--inspect-dir", help="Optional directory to dump QA sheets and single-file report.html.")
    parser.add_argument("--compare", help="Optional previous render MP4 path to enable side-by-side A/B blind review in report.html.")
    parser.add_argument("--reference", help="Optional reference_metrics.json path for non-blocking output-vs-reference comparison in check.json and report.html.")
    parser.add_argument("--no-download", action="store_true", help="Do not download missing ONNX model weights during vision QC probes.")
    parser.add_argument("--out", help="Output check.json path (prints to stdout if omitted).")
    args = parser.parse_args(argv)
    tl = load_json(args.timeline) if args.timeline else None
    report = check_media(
        args.media, timeline=tl, timeline_path=args.timeline, promo_path=args.promo,
        inspect_dir=args.inspect_dir, probe_path=args.probe, transcript_path=args.transcript or None,
        separate_report=args.separate_report, allow_download=not args.no_download,
        compare_media=args.compare, reference_path=args.reference,
    )
    save_json(args.out, report) if args.out else sys.stdout.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    cut = report["telemetry"].get("cut_review")
    if cut and (cut["candidate_count"] or cut["source_warnings"] or not cut["frames_scanned"]):
        times = [f"{h.get('preview_s', h.get('at_s', 0)):.3f}s" for h in report["review_hints"]
                 if str(h.get("code")).startswith(("rendered_", "residual_cut", "flash_"))]
        where = report["telemetry"].get("report_html") or "review_hints（可加 --inspect-dir 看拼图）"
        print(f"切点待复核 · 已扫 {cut['frames_scanned']} 帧，成片候选 {cut['candidate_count']} 处，"
              f"时间线提示 {cut['source_warnings']} 条。{' '.join(times[:8])} 见 {where}。"
              "看前后帧，误带才修，重导复查。", file=sys.stderr)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
