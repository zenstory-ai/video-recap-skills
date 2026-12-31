#!/usr/bin/env python3
"""Host-first speech transcription primitive with pause-chunked reading blocks & visual-active gap hints."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Sequence

from _common import has_tool, load_json, probe_media, run_cmd, sanitize_api_error, save_json
from _subtitles import align_cues_with_words, parse_srt, write_srt

__all__ = [
    "build_reading_blocks",
    "find_visual_active_gaps",
    "format_digest_markdown",
    "main",
    "transcribe_media",
]


def _format_segments(raw_cues: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    segments: list[dict[str, Any]] = []
    for idx, cue in enumerate(raw_cues, start=1):
        text = str(cue.get("text") or "").strip()
        start = round(float(cue["start"]), 4)
        end = round(float(cue["end"]), 4)
        if not text or end <= start:
            continue
        seg: dict[str, Any] = {"id": idx, "start": start, "end": end, "text": text}
        if cue.get("words"):
            seg["words"] = cue["words"]
        segments.append(seg)
    return segments


def _fmt_mmss(sec: float) -> str:
    s = max(0, int(round(float(sec))))
    h, rem = divmod(s, 3600)
    m, sec_i = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{sec_i:02d}" if h else f"{m:02d}:{sec_i:02d}"


def _gap_has_silence(a: float, b: float, silences: Sequence[dict[str, Any]]) -> bool:
    for item in silences:
        s0, s1 = float(item.get("start", 0.0)), float(item.get("end", 0.0))
        if min(b, s1) - max(a, s0) >= 0.3:
            return True
    return False


def build_reading_blocks(
    segments: Sequence[dict[str, Any]],
    *,
    pause_gap_s: float = 5.0,
    target_block_s: float = 150.0,
    max_block_s: float = 210.0,
    silences: Sequence[dict[str, Any]] = (),
) -> list[dict[str, Any]]:
    """Chunk subtitle segments into readable blocks at natural pauses (>= pause_gap_s) or every ~2-3 min."""
    ordered = sorted(
        (s for s in segments if str(s.get("text") or "").strip() and float(s["end"]) > float(s["start"])),
        key=lambda s: float(s["start"]),
    )
    if not ordered:
        return []
    blocks: list[list[dict[str, Any]]] = [[ordered[0]]]
    for seg in ordered[1:]:
        cur = blocks[-1]
        prev = cur[-1]
        gap = float(seg["start"]) - float(prev["end"])
        block_dur = float(prev["end"]) - float(cur[0]["start"])
        split_for_pause = gap >= pause_gap_s
        split_for_target = block_dur >= target_block_s and (gap >= 1.0 or _gap_has_silence(float(prev["end"]), float(seg["start"]), silences))
        split_for_cap = float(seg["end"]) - float(cur[0]["start"]) >= max_block_s
        if split_for_pause or split_for_target or split_for_cap:
            blocks.append([seg])
        else:
            cur.append(seg)

    out: list[dict[str, Any]] = []
    for idx, items in enumerate(blocks, start=1):
        start_s = round(float(items[0]["start"]), 3)
        end_s = round(float(items[-1]["end"]), 3)
        lines = [str(x["text"]).strip() for x in items]
        joined = " / ".join(lines)
        out.append({
            "id": f"b{idx:02d}",
            "start": start_s,
            "end": end_s,
            "duration_s": round(end_s - start_s, 3),
            "line_count": len(items),
            "char_count": sum(len(t) for t in lines),
            "text": joined,
        })
    return out


def find_visual_active_gaps(
    segments: Sequence[dict[str, Any]],
    cuts: Sequence[float],
    duration_s: float,
    *,
    min_gap_s: float = 10.0,
    min_cuts: int = 3,
    min_cuts_per_10s: float = 1.2,
) -> list[dict[str, Any]]:
    """Identify speech-free windows (>= min_gap_s) with dense scene cuts so pure-visual scenes are not missed."""
    dur = max(0.0, float(duration_s))
    if dur < min_gap_s or not cuts:
        return []
    spans = sorted(
        ((max(0.0, float(s["start"])), min(dur, float(s["end"]))) for s in segments if float(s["end"]) > float(s["start"])),
        key=lambda item: item[0],
    )
    merged: list[list[float]] = []
    for a, b in spans:
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    gaps: list[tuple[float, float]] = []
    cur = 0.0
    for a, b in merged:
        if a - cur >= min_gap_s:
            gaps.append((cur, a))
        cur = max(cur, b)
    if dur - cur >= min_gap_s:
        gaps.append((cur, dur))

    hits: list[dict[str, Any]] = []
    for a, b in gaps:
        span_s = b - a
        in_gap = [c for c in cuts if a < float(c) < b]
        density = len(in_gap) * 10.0 / span_s
        if len(in_gap) >= min_cuts and density >= min_cuts_per_10s:
            hits.append({
                "start": round(a, 3),
                "end": round(b, 3),
                "duration_s": round(span_s, 3),
                "cut_count": len(in_gap),
                "cuts_per_10s": round(density, 2),
                "hint": "无台词但切点密集，建议定向抽帧核实是否为纯画面名场面。",
            })
    return hits


def format_digest_markdown(
    blocks: Sequence[dict[str, Any]],
    visual_active_gaps: Sequence[dict[str, Any]] = (),
    *,
    media_name: str = "",
    duration_s: float = 0.0,
) -> str:
    """Format reading blocks and dialogue-free visually active spans into a compact Markdown digest."""
    title = f"# 字幕分块速读：{media_name}" if media_name else "# 字幕分块速读"
    lines = [title, ""]
    if duration_s > 0:
        lines.append(f"- 片长：`{_fmt_mmss(duration_s)}`（{duration_s:.1f}s）｜字幕块：{len(blocks)} 块｜无声视觉活跃段：{len(visual_active_gaps)} 处")
        lines.append("")
    if visual_active_gaps:
        lines.append("## 无声视觉活跃段（建议定向抽帧核实）")
        lines.append("")
        for g in visual_active_gaps:
            lines.append(
                f"- `{_fmt_mmss(g['start'])}–{_fmt_mmss(g['end'])}`（{g['duration_s']:.1f}s，{g['cut_count']} 切点 / {g['cuts_per_10s']} 次/10s）：{g['hint']}"
            )
        lines.append("")
    lines.append("## 字幕分块")
    lines.append("")
    for b in blocks:
        lines.append(f"### {b['id']} `{_fmt_mmss(b['start'])}–{_fmt_mmss(b['end'])}`（{b['line_count']} 句）")
        lines.append(str(b["text"]))
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _match_probe_source(probe_data: dict[str, Any], media_path: Path) -> dict[str, Any] | None:
    rows = probe_data.get("sources") if isinstance(probe_data, dict) else None
    if not isinstance(rows, list) or not rows:
        return None
    target_abs = media_path.resolve()
    for row in rows:
        raw = row.get("path")
        if raw and Path(str(raw)).resolve() == target_abs:
            return row
    by_name = [row for row in rows if row.get("path") and Path(str(row["path"])).name == media_path.name]
    if len(by_name) == 1:
        return by_name[0]
    return rows[0] if len(rows) == 1 else None


def _try_sidecar_srt(media_path: Path, explicit_srt: str | Path | None) -> tuple[str, list[dict[str, Any]]] | None:
    candidates: list[Path] = []
    if explicit_srt:
        p = Path(explicit_srt)
        if not p.is_file():
            raise FileNotFoundError(f"Subtitle file not found: {p}")
        candidates.append(p)
    else:
        for ext in (".srt", ".vtt"):
            cand = media_path.with_suffix(ext)
            if cand.is_file():
                candidates.append(cand)
    for path in candidates:
        cues = parse_srt(path)
        if cues:
            return "srt", _format_segments(cues)
    return None


def _try_embedded_subtitles(media_path: Path, info: dict[str, Any]) -> tuple[str, list[dict[str, Any]]] | None:
    if not info.get("subtitle_streams") or not has_tool("ffmpeg"):
        return None
    with tempfile.TemporaryDirectory(prefix="transcribe_sub_") as tmp:
        out_srt = Path(tmp) / "embedded.srt"
        res = run_cmd([
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(media_path), "-map", "0:s:0", str(out_srt),
        ])
        if res.returncode == 0 and out_srt.is_file():
            cues = parse_srt(out_srt)
            if cues:
                return "embedded", _format_segments(cues)
    return None


def _extract_mono_wav(media_path: Path, out_wav: Path) -> bool:
    if not has_tool("ffmpeg"):
        return False
    res = run_cmd([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(media_path), "-vn", "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(out_wav),
    ])
    return res.returncode == 0 and out_wav.is_file() and out_wav.stat().st_size > 44


def _try_local_whisper(media_path: Path, lang: str | None, *, word_timestamps: bool = False) -> tuple[str, list[dict[str, Any]]] | None:
    """Probe local Whisper CLIs on PATH without requiring pip packages."""
    with tempfile.TemporaryDirectory(prefix="transcribe_whisper_") as tmp:
        tmp_dir = Path(tmp)
        wav = tmp_dir / "audio.wav"
        if not _extract_mono_wav(media_path, wav):
            return None

        for cli_name in ("whisper", "faster-whisper", "mlx_whisper"):
            exe = has_tool(cli_name)
            if not exe:
                continue
            if cli_name == "mlx_whisper":
                cmd = [exe, str(wav), "--output-format", "json", "--output-dir", str(tmp_dir)]
                if word_timestamps:
                    cmd.extend(["--word-timestamps", "True"])
            else:
                cmd = [exe, str(wav), "--output_format", "json", "--output_dir", str(tmp_dir)]
                if word_timestamps:
                    cmd.extend(["--word_timestamps", "True"])
            if lang:
                cmd.extend(["--language", lang])
            res = run_cmd(cmd, timeout=600)
            json_out = tmp_dir / "audio.json"
            if res.returncode == 0 and json_out.is_file():
                data = json.loads(json_out.read_text(encoding="utf-8"))
                segs = _format_segments(data.get("segments") or [])
                if segs:
                    return f"local:{cli_name}", segs

        whisper_cpp = has_tool("whisper-cli")
        model_path = os.environ.get("WHISPER_MODEL_PATH", "").strip()
        if whisper_cpp and model_path and Path(model_path).is_file():
            out_prefix = tmp_dir / "wcpp"
            cmd = [whisper_cpp, "-m", model_path, "-f", str(wav), "-ojf" if word_timestamps else "-osrt", "-of", str(out_prefix)]
            if lang:
                cmd.extend(["-l", lang])
            res = run_cmd(cmd, timeout=600)
            if word_timestamps and res.returncode == 0 and Path(f"{out_prefix}.json").is_file():
                raw_j = json.loads(Path(f"{out_prefix}.json").read_text(encoding="utf-8", errors="replace"))  # older whisper.cpp splits CJK bytes across tokens
                cues = []
                for item in raw_j.get("transcription") or ():
                    off = item.get("offsets") or {}
                    st, en = float(off.get("from", 0)) / 1000.0, float(off.get("to", 0)) / 1000.0
                    words = [{"start": float(t["offsets"]["from"]) / 1000.0, "end": float(t["offsets"]["to"]) / 1000.0, "word": str(t.get("text") or "").strip()}
                             for t in item.get("tokens") or () if isinstance(t.get("offsets"), dict) and str(t.get("text") or "").strip()]
                    if en > st:
                        cues.append({"start": st, "end": en, "text": str(item.get("text") or "").strip(), "words": words})
                if cues:
                    return "local:whisper-cli", _format_segments(cues)
            srt_out = Path(f"{out_prefix}.srt")
            if res.returncode == 0 and srt_out.is_file():
                cues = parse_srt(srt_out)
                if cues:
                    return "local:whisper-cli", _format_segments(cues)
    return None


def _flatten_whisper_words(segs: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    words: list[dict[str, Any]] = []
    for seg in segs:
        sw = seg.get("words") or ()
        if sw:
            words.extend({"start": float(w["start"]), "end": float(w["end"]), "word": str(w.get("word") or w.get("text") or "").strip()} for w in sw if float(w.get("end") or 0) > float(w.get("start") or 0))
        elif float(seg.get("end") or 0) > float(seg.get("start") or 0):
            words.append({"start": float(seg["start"]), "end": float(seg["end"]), "word": str(seg.get("text") or "").strip()})
    return words


def _multipart_body(fields: dict[str, str], file_field: str, filename: str, file_bytes: bytes) -> tuple[bytes, str]:
    boundary = f"----VideoRecapBoundary{uuid.uuid4().hex}"
    chunks: list[bytes] = []
    for key, val in fields.items():
        chunks.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"\r\n\r\n{val}\r\n".encode("utf-8")
        )
    chunks.append(
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"{file_field}\"; filename=\"{filename}\"\r\n"
        f"Content-Type: audio/wav\r\n\r\n".encode("utf-8")
    )
    chunks.append(file_bytes)
    chunks.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def _try_http_asr(media_path: Path, lang: str | None) -> tuple[str, list[dict[str, Any]]] | None:
    """Optional OpenAI-compatible /audio/transcriptions HTTP call (only when explicitly configured)."""
    url = os.environ.get("ASR_API_URL", "").strip()
    api_key = os.environ.get("ASR_API_KEY", "").strip()
    if not url or not api_key:
        return None
    model = os.environ.get("ASR_MODEL", "whisper-1").strip() or "whisper-1"
    with tempfile.TemporaryDirectory(prefix="transcribe_api_") as tmp:
        wav = Path(tmp) / "audio.wav"
        if not _extract_mono_wav(media_path, wav):
            return None
        fields = {"model": model, "response_format": "verbose_json"}
        if lang:
            fields["language"] = lang
        body, content_type = _multipart_body(fields, "file", "audio.wav", wav.read_bytes())
        req = urllib.request.Request(
            url,
            data=body,
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": content_type},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=180) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as exc:
            detail = sanitize_api_error(exc.read().decode("utf-8", errors="replace"), (api_key,))
            raise RuntimeError(f"ASR HTTP {exc.code}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"ASR network error: {sanitize_api_error(exc.reason, (api_key,))}") from exc
        raw_segs = data.get("segments") or []
        if not raw_segs and data.get("text"):
            dur = float(data.get("duration") or probe_media(media_path).get("duration_s") or 1.0)
            raw_segs = [{"start": 0.0, "end": dur, "text": data["text"]}]
        return "api", _format_segments(raw_segs)


def _subtitle_duration_warning(segments: Sequence[dict[str, Any]], duration_s: float, provider: str) -> dict[str, Any] | None:
    if not provider.startswith("srt") or duration_s <= 0 or not segments:
        return None
    last_end = max(float(s.get("end") or 0.0) for s in segments)
    if last_end > duration_s + 5.0:
        return {
            "code": "subtitle_duration_mismatch", "severity": "high",
            "last_cue_end_s": round(last_end, 2), "video_duration_s": round(duration_s, 2),
            "detail": f"外挂字幕末句 {last_end:.2f}s 超过视频总长 {duration_s:.2f}s 逾 5s，疑似片源与字幕版本不一致。",
        }
    if duration_s > 180.0 and last_end < duration_s * 0.75:
        return {
            "code": "subtitle_duration_mismatch", "severity": "high",
            "last_cue_end_s": round(last_end, 2), "video_duration_s": round(duration_s, 2),
            "detail": f"长片（{duration_s:.1f}s）外挂字幕末句仅到 {last_end:.1f}s（<75%），疑似片源与字幕版本不一致。",
        }
    return None


def transcribe_media(
    media_path: str | Path,
    *,
    srt_path: str | Path | None = None,
    provider: str = "auto",
    lang: str | None = None,
    probe_path: str | Path | None = None,
    pause_gap_s: float = 5.0,
    target_block_s: float = 150.0,
    align: bool = False,
) -> dict[str, Any]:
    """Transcribe speech using host-first order; attach pause-chunked reading blocks, visual-active gaps, and optional --align."""
    media = Path(media_path)
    info = probe_media(media)
    if provider not in {"auto", "srt", "embedded", "whisper", "api"}:
        raise ValueError(f"Unsupported provider: {provider}")

    probe_row = _match_probe_source(load_json(probe_path), media) if probe_path else None
    cuts = list((probe_row or {}).get("cuts") or ())
    silences = list((probe_row or {}).get("silences") or ())
    dur_s = float(info.get("duration_s") or (probe_row or {}).get("duration_s") or 0.0)

    def _finalize(status: str, used: str, segments: list[dict[str, Any]], note: str | None = None, alignment: dict[str, Any] | None = None) -> dict[str, Any]:
        blocks = build_reading_blocks(
            segments, pause_gap_s=pause_gap_s, target_block_s=target_block_s, silences=silences,
        )
        payload: dict[str, Any] = {
            "status": status, "provider": used, "language": lang, "media": str(media),
            "duration_s": round(dur_s, 4), "segments": segments, "blocks": blocks,
        }
        if alignment is not None:
            payload["alignment"] = alignment
        if cuts:
            payload["visual_active_gaps"] = find_visual_active_gaps(segments, cuts, dur_s)
        mm_warn = _subtitle_duration_warning(segments, dur_s, used)
        warns = [mm_warn] if mm_warn else []
        if align and not (alignment or {}).get("applied"):
            warns.append({"code": "subtitle_align_skipped", "detail": f"--align 未生效，时间戳保持原样（{(alignment or {}).get('reason') or used}）"})
        payload.update({"warnings": warns} if warns else {})
        if note:
            payload["note"] = note
        return payload

    if not info.get("has_audio") and not srt_path and not info.get("subtitle_streams"):
        return _finalize("unavailable", "none", [], "Media has no audio or subtitle stream.")

    order = [provider] if provider != "auto" else ["srt", "embedded", "whisper", "api"]
    for step in order:
        found = None
        if step == "srt":
            found = _try_sidecar_srt(media, srt_path)
        elif step == "embedded":
            found = _try_embedded_subtitles(media, info)
        elif step == "whisper":
            found = _try_local_whisper(media, lang)
        elif step == "api":
            found = _try_http_asr(media, lang)
        if found is not None:
            used, segs = found
            align_meta: dict[str, Any] | None = None
            if align and used == "srt":
                w_res, reason = None, "local_whisper_unavailable"
                try:
                    w_res = _try_local_whisper(media, lang, word_timestamps=True) if info.get("has_audio") else None
                except (subprocess.TimeoutExpired, OSError, ValueError) as exc:
                    reason = f"local_whisper_failed: {type(exc).__name__}"
                if w_res is not None:
                    aligned, align_meta = align_cues_with_words(segs, _flatten_whisper_words(w_res[1]))
                    align_meta["whisper_provider"] = w_res[0]
                    segs = _format_segments(aligned)
                    if align_meta.get("applied"):
                        used = f"srt+aligned({w_res[0]})"
                else:
                    align_meta = {"requested": True, "applied": False, "reason": reason, "aligned_cues": 0, "total_cues": len(segs)}
            return _finalize("ok", used, segs, alignment=align_meta)

    return _finalize("unavailable", "none", [], "No sidecar SRT, embedded subtitle, local whisper CLI, or ASR_API_URL configured.")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Extract speech transcript with readable pause blocks & visual-active gap hints.")
    parser.add_argument("media", help="Input media path.")
    parser.add_argument("--srt", help="Explicit existing SRT/VTT path.")
    parser.add_argument("--align", action="store_true", help="Align external SRT timestamps against local Whisper word timestamps to fix 0.2-0.4s dub/manual offsets.")
    parser.add_argument("--provider", default="auto", choices=("auto", "srt", "embedded", "whisper", "api"))
    parser.add_argument("--lang", help="Optional ISO language code (e.g. zh, en, ja).")
    parser.add_argument("--probe", help="Optional probe.json path (adds silence-aware splits & dialogue-free visually active gap hints).")
    parser.add_argument("--pause-gap", type=float, default=5.0, help="Natural dialogue pause threshold (s) to start a new reading block.")
    parser.add_argument("--block-minutes", type=float, default=2.5, help="Target block duration in minutes (default 2.5).")
    parser.add_argument("--digest", help="Optional output Markdown path for readable block digest + visual-active gaps.")
    parser.add_argument("--out", help="Output JSON path (stdout if omitted).")
    parser.add_argument("--out-srt", help="Optional output SRT path.")
    args = parser.parse_args(argv)

    result = transcribe_media(
        args.media, srt_path=args.srt, provider=args.provider, lang=args.lang,
        probe_path=args.probe, pause_gap_s=args.pause_gap, target_block_s=max(30.0, args.block_minutes * 60.0),
        align=args.align,
    )
    for w in result.get("warnings") or ():
        sys.stderr.write(f"warning[{w['code']}]: {w['detail']}\n")
    if args.out_srt and result["segments"]:
        write_srt(result["segments"], args.out_srt)
    if args.digest:
        md = format_digest_markdown(
            result.get("blocks") or (), result.get("visual_active_gaps") or (),
            media_name=Path(args.media).name, duration_s=float(result.get("duration_s") or 0.0),
        )
        dest = Path(args.digest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(md, encoding="utf-8")
    if args.out:
        save_json(args.out, result)
    else:
        sys.stdout.write(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
