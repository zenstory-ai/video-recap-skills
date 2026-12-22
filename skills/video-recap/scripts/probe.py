#!/usr/bin/env python3
"""Atomic media prober: container/stream facts, cuts, silences, visual-active gaps, and preflight."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Sequence

from _common import has_tool, load_json, probe_media, run_cmd, save_json
from _models import model_status
from _subtitles import parse_srt
from _vision import probe_video_faces

__all__ = [
    "PLAYBOOK_FORMATS",
    "detect_scenes",
    "detect_silences",
    "detect_visual_active_gaps",
    "main",
    "preflight_report",
    "probe_sources",
]

PLAYBOOK_FORMATS = ("montage-short", "dialogue-fastcut", "commentary-short", "long-form-recap")

_PTS_RE = re.compile(r"pts_time:(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)")
_SCORE_RE = re.compile(r"lavfi\.scene_score=(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)")
_SILENCE_START_RE = re.compile(r"silence_start:\s*(-?\d+(?:\.\d+)?)")
_SILENCE_END_RE = re.compile(r"silence_end:\s*(-?\d+(?:\.\d+)?)")
_PY_DEPS = ("numpy", "scipy", "cv2", "onnxruntime", "demucs")


def detect_scenes(video_path: str | Path, *, threshold: float = 0.08) -> list[float]:
    """Return sorted hard-cut timestamps (seconds).

    Per-frame scene scores come from ffmpeg (bottom 10% cropped so burned-in subtitles do not count, downscaled); a frame is a
    cut when its score is at least `threshold` and above 3x the median of the 15 frames on either side plus 0.02. The local
    median keeps fast motion from reading as cuts while catching low-contrast cuts a single global threshold misses."""
    if not has_tool("ffmpeg"):
        raise RuntimeError("ffmpeg not found on PATH")
    res = run_cmd([
        "ffmpeg", "-hide_banner", "-i", str(video_path), "-an",
        "-vf", r"crop=iw:ih*0.9:0:0,scale=96:54,select=gte(scene\,0),metadata=print:file=-", "-f", "null", "-",
    ], check=True)
    pts: list[float] = []
    score: list[float] = []
    cur_pts: float | None = None
    for line in (res.stdout or "").splitlines():
        if line.startswith("frame:"):
            m_pts = _PTS_RE.search(line)
            cur_pts = float(m_pts.group(1)) if m_pts else None
        elif cur_pts is not None and (m_score := _SCORE_RE.search(line)):
            pts.append(cur_pts)
            score.append(float(m_score.group(1)))
            cur_pts = None
    cuts: list[float] = []
    for i, val in enumerate(score):
        if val < threshold:
            continue
        near = sorted(score[max(0, i - 15):i] + score[i + 1:i + 16])
        med = near[len(near) // 2] if near else 0.0
        if val > 3 * med + 0.02 and pts[i] > 0 and (not cuts or pts[i] - cuts[-1] > 0.12):
            cuts.append(round(pts[i], 4))
    return cuts


def detect_silences(
    media_path: str | Path,
    *,
    noise_db: float = -45.0,
    min_duration: float = 0.4,
    total_duration: float | None = None,
) -> list[dict[str, float]]:
    """Return silence intervals `[{"start", "end", "duration"}]` via ffmpeg `silencedetect`."""
    if not has_tool("ffmpeg"):
        raise RuntimeError("ffmpeg not found on PATH")
    res = run_cmd([
        "ffmpeg", "-hide_banner", "-i", str(media_path),
        "-af", f"silencedetect=noise={float(noise_db):.1f}dB:d={float(min_duration):.3f}",
        "-f", "null", "-",
    ], check=True)
    intervals: list[dict[str, float]] = []
    open_start: float | None = None
    for line in (res.stderr or "").splitlines():
        m_start = _SILENCE_START_RE.search(line)
        if m_start:
            open_start = max(0.0, float(m_start.group(1)))
            continue
        m_end = _SILENCE_END_RE.search(line)
        if m_end and open_start is not None:
            end_s = max(open_start, float(m_end.group(1)))
            intervals.append({
                "start": round(open_start, 4),
                "end": round(end_s, 4),
                "duration": round(end_s - open_start, 4),
            })
            open_start = None
    if open_start is not None and total_duration is not None and total_duration > open_start:
        intervals.append({
            "start": round(open_start, 4),
            "end": round(total_duration, 4),
            "duration": round(total_duration - open_start, 4),
        })
    return intervals


def detect_visual_active_gaps(
    cuts: Sequence[float],
    segments: Sequence[dict[str, Any]],
    duration_s: float,
    *,
    min_gap_s: float = 10.0,
    min_cuts: int = 3,
    min_cuts_per_10s: float = 1.2,
) -> list[dict[str, Any]]:
    """Flag dialogue-free intervals (`>= min_gap_s`) with dense scene cuts so pure-visual climaxes are not missed."""
    dur = max(0.0, float(duration_s))
    if dur < min_gap_s or not cuts:
        return []
    ordered_segs = sorted(
        ((max(0.0, float(s["start"])), min(dur, float(s["end"]))) for s in segments if float(s["end"]) > float(s["start"])),
        key=lambda item: item[0],
    )
    merged: list[list[float]] = []
    for a, b in ordered_segs:
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])

    gaps: list[tuple[float, float]] = []
    cursor = 0.0
    for a, b in merged:
        if a - cursor >= min_gap_s:
            gaps.append((cursor, a))
        cursor = max(cursor, b)
    if dur - cursor >= min_gap_s:
        gaps.append((cursor, dur))

    hits: list[dict[str, Any]] = []
    for g_start, g_end in gaps:
        span_s = g_end - g_start
        in_gap = [c for c in cuts if g_start < float(c) < g_end]
        density = len(in_gap) * 10.0 / span_s
        if len(in_gap) >= min_cuts and density >= min_cuts_per_10s:
            hits.append({
                "start": round(g_start, 3),
                "end": round(g_end, 3),
                "duration_s": round(span_s, 3),
                "cut_count": len(in_gap),
                "cuts_per_10s": round(density, 2),
                "hint": "无台词但镜头切换密集，建议用 frames.py 定向抽图核实是否有纯画面名场面或动作高潮。",
            })
    return hits


def _find_sidecar_sub(path: Path) -> Path | None:
    for ext in (".srt", ".vtt"):
        cand = path.with_suffix(ext)
        if cand.is_file():
            return cand
    if path.parent.is_dir():
        for ext in (".srt", ".vtt"):
            hit = next(iter(sorted(path.parent.glob(f"{path.stem}.*{ext}"))), None)
            if hit is not None and hit.is_file():
                return hit
    return None


def check_subtitle_duration_mismatch(sub_path: str | Path, duration_s: float) -> dict[str, Any] | None:
    """Flag when an external .srt/.vtt ends >5s past the video or <75% into a >180s video (version mismatch)."""
    target = Path(sub_path)
    if duration_s <= 0 or not target.is_file():
        return None
    try:
        segs = parse_srt(target)
    except OSError:
        return None
    if not segs:
        return None
    last_end = max(float(s.get("end") or 0.0) for s in segs)
    if last_end > duration_s + 5.0:
        return {
            "subtitle": str(target), "last_cue_end_s": round(last_end, 2),
            "video_duration_s": round(duration_s, 2), "reason": "subtitle_exceeds_video_duration",
        }
    if duration_s > 180.0 and last_end < duration_s * 0.75:
        return {
            "subtitle": str(target), "last_cue_end_s": round(last_end, 2),
            "video_duration_s": round(duration_s, 2), "reason": "subtitle_ends_too_early",
        }
    return None


def _probe_python_deps() -> dict[str, bool]:
    return {name: bool(importlib.util.find_spec(name)) for name in _PY_DEPS}


def preflight_report(
    sources: Sequence[dict[str, Any]] = (),
    *,
    srt: str | Path | None = None,
    bgm: str | Path | None = None,
    remotion_dir: str | Path | None = None,
    edit_format: str | None = None,
    reference_path: str | Path | None = None,
) -> dict[str, Any]:
    """Inspect local setup and provided assets to surface quality/degradation risks before editing."""
    ref_summary: dict[str, Any] | None = None
    if reference_path and Path(reference_path).is_file():
        try:
            rdata = load_json(reference_path)
            if isinstance(rdata, dict):
                rhints = rdata.get("recap_hints") or {}
                ref_summary = {"path": str(reference_path), "reference_count": int(rdata.get("reference_count") or 1), "mode": rdata.get("mode") or "single_reference", "recap_hints": rhints}
                if not edit_format and rhints.get("recommended_playbook") in PLAYBOOK_FORMATS:
                    edit_format = str(rhints["recommended_playbook"])
        except (OSError, ValueError, TypeError):
            ref_summary = None
    if edit_format is not None and edit_format not in PLAYBOOK_FORMATS:
        raise ValueError(f"Unsupported edit_format {edit_format!r}; expected one of {PLAYBOOK_FORMATS}")
    ffmpeg_ok, ffprobe_ok = bool(has_tool("ffmpeg")), bool(has_tool("ffprobe"))
    video_audio = [s for s in sources if s.get("has_video") and s.get("has_audio")]
    explicit_srt = Path(srt).expanduser() if (srt and Path(srt).expanduser().is_file()) else None
    sidecar_pairs: list[tuple[dict[str, Any], Path]] = []
    for s in video_audio:
        if not s.get("path"):
            continue
        matched = explicit_srt if (explicit_srt and len(video_audio) == 1) else _find_sidecar_sub(Path(s["path"]))
        if matched is not None:
            sidecar_pairs.append((s, matched))
    sidecar = bool(explicit_srt) or bool(sidecar_pairs)
    embedded = any(bool(s.get("subtitle_streams")) for s in video_audio)
    local_whisper = any(has_tool(c) for c in ("whisper", "faster-whisper", "mlx_whisper")) or bool(has_tool("whisper-cli") and os.environ.get("WHISPER_MODEL_PATH", "").strip())
    remote_asr = bool(os.environ.get("ASR_API_URL", "").strip() and os.environ.get("ASR_API_KEY", "").strip())
    fish = bool((os.environ.get("FISH_API_KEY") or os.environ.get("FISH_AUDIO_API_KEY") or "").strip())
    fish_voice, indextts = bool(os.environ.get("FISH_VOICE_ID", "").strip()), bool(os.environ.get("INDEX_TTS_ENDPOINT", "").strip())
    openai_key = bool(os.environ.get("OPENAI_API_KEY", "").strip())
    local_tts = next((t for t in ("say", "espeak-ng", "espeak") if has_tool(t)), None)
    node_ok, npx_ok, npm_ok = bool(has_tool("node")), bool(has_tool("npx")), bool(has_tool("npm"))
    remotion_cached = bool((remotion_dir and (Path(remotion_dir).expanduser() / "node_modules").is_dir()) or (Path(__file__).resolve().parents[1] / "assets" / "remotion" / "node_modules").is_dir())
    static_pkg = "pillow" if importlib.util.find_spec("PIL") else ("imagemagick" if (has_tool("magick") or has_tool("convert")) else ("ffmpeg" if ffmpeg_ok else None))
    bgm_ok = bool(bgm and Path(bgm).expanduser().is_file()) or any(s.get("has_audio") and not s.get("has_video") for s in sources)
    py_deps = _probe_python_deps()
    models = model_status()
    needs_tts = edit_format not in {"montage-short", "dialogue-fastcut"}
    risks: list[dict[str, str]] = []

    def add(code: str, sev: str, area: str, impact: str, rec: str) -> None:
        risks.append({"code": code, "severity": sev, "area": area, "impact": impact, "recommendation": rec})

    if not (ffmpeg_ok and ffprobe_ok):
        add("missing_ffmpeg_ffprobe", "blocker", "core", "缺少 ffmpeg/ffprobe，无法探测、抽帧或渲染成片。", "安装 ffmpeg 与 ffprobe 并加入 PATH。")
    if (not sources or video_audio) and not sidecar and not embedded:
        if not local_whisper and not remote_asr:
            add("no_subtitles_or_asr", "high", "subtitles", "无外挂/内封字幕且无本机 Whisper 或远程 ASR，无法精准卡原声台词与核对剧情。", "提供同名 .srt/.vtt（或 --srt），安装本机 Whisper，或配置 ASR_API_URL + ASR_API_KEY。")
        else:
            add("no_subtitle_file_asr_fallback", "medium", "subtitles", "未提供现成字幕，将依赖 Whisper/ASR 自动转写，耗时更长且人名/专有名词偶有误识。", "如有现成 .srt/.vtt 字幕建议一并提供，精准度与速度更佳。")
    for src_row, sub_file in sidecar_pairs:
        mm = check_subtitle_duration_mismatch(sub_file, float(src_row.get("duration_s") or 0.0))
        if mm:
            add(
                "subtitle_duration_mismatch", "high", "subtitles",
                f"外挂字幕 {sub_file.name} 末句时间 {mm['last_cue_end_s']}s 与视频总长 {mm['video_duration_s']}s 不匹配（{mm['reason']}），疑似片源与字幕版本不一致。",
                "先核对片源与外挂字幕版本（帧率/剪辑版/集数）是否匹配，再决定替换字幕或改用本片 ASR，避免下游徒劳做偏移校准。",
            )
    if needs_tts:
        if not (fish or indextts or openai_key):
            if local_tts:
                add("tts_local_fallback_only", "high", "tts", f"未配置 Fish Audio 等高质量 TTS，旁白将回退至系统机械语音（{local_tts}），情绪与停顿感明显下降。", "配置 FISH_API_KEY（免费模型 s2.1-pro-free 即可用）或 INDEX_TTS_ENDPOINT / OPENAI_API_KEY；若做纯原声剪辑可忽略。")
            else:
                add("tts_unavailable", "high", "tts", "未配置云端 TTS 且本机无系统语音工具，无法生成旁白解说。", "配置 FISH_API_KEY / INDEX_TTS_ENDPOINT / OPENAI_API_KEY，或改做纯原声剪辑。")
        elif fish and not fish_voice:
            add("fish_voice_id_unset", "low", "tts", "已配 Fish Audio 密钥但未设 FISH_VOICE_ID，开工前需明确音色 ID。", "设置 FISH_VOICE_ID 或在 timeline.json 中指定 voice_id。")
    if not (node_ok and npx_ok):
        add("remotion_unavailable", "medium", "packaging", "缺少 node/npx，无法用 Remotion 做动态片头与花字包装，只能退回静态 PNG 或纯字幕。", "安装 Node.js 18+ 以启用 Remotion 动态包装，或确认接受静态包装/纯字幕。")
    elif not remotion_cached and not npm_ok:
        add("remotion_npm_missing", "medium", "packaging", "缺少 npm 且无本地 Remotion node_modules 缓存，无法安装动效包装依赖。", "安装 npm 或通过 --node-modules 复用已缓存依赖，否则改用 packaging.py apply。")
    elif not remotion_cached:
        add("remotion_not_preinstalled", "low", "packaging", "本地尚未安装 Remotion 依赖，启用动态包装时首次需联网 npm install（约数十秒至数分钟）。", "允许首次联网安装，或改用离线静态包装 packaging.py apply。")
    if video_audio and not bgm_ok:
        bgm_sev = "high" if edit_format == "montage-short" else "medium"
        add("no_bgm_provided", bgm_sev, "bgm", "未提供独立 BGM 音频，纯靠原片声音或无垫乐可能削弱情绪与节奏感。", "补充 1–2 首纯音乐 BGM，或确认本次仅使用原片声音。")
    if edit_format == "dialogue-fastcut" and not py_deps["demucs"]:
        add("demucs_unavailable", "medium", "audio_separation", "未安装 demucs，对白快剪无法自动分离原片 BGM 换新曲，只能压低原声或保留原底乐。", "执行 pip install -e . 安装主依赖（含 demucs），或确认保留原片原声。")
    if edit_format == "montage-short" and not (py_deps["numpy"] and py_deps["scipy"]):
        add("beat_deps_missing", "low", "beats", "未安装 numpy/scipy，混剪 BGM 能量起段与重拍吸附将退回粗粒度检测。", "执行 pip install -e . 安装 numpy 与 scipy。")
    return {
        "edit_format": edit_format,
        "ready_for_best_quality": not any(r["severity"] in {"blocker", "high", "medium"} for r in risks),
        "capabilities": {
            "ffmpeg": ffmpeg_ok, "ffprobe": ffprobe_ok, "bgm_provided": bgm_ok,
            "python_deps": py_deps,
            "models": models,
            "subtitles": {"sidecar_srt": sidecar, "embedded_subtitles": embedded, "local_whisper": local_whisper, "remote_asr": remote_asr, "best_provider": "srt" if sidecar else "embedded" if embedded else "whisper" if local_whisper else "api" if remote_asr else "none"},
            "tts": {"fish": fish, "fish_voice_id": fish_voice, "indextts": indextts, "openai": openai_key, "local": local_tts, "best_engine": "fish" if fish else "indextts" if indextts else "openai" if openai_key else ("local" if local_tts else "none")},
            "packaging": {"node": node_ok, "npx": npx_ok, "npm": npm_ok, "remotion_cached": remotion_cached, "static_renderer": static_pkg, "best_mode": "remotion_ready" if (node_ok and npx_ok and remotion_cached) else ("remotion_cold_start" if (node_ok and npx_ok and npm_ok) else ("static" if static_pkg else "none"))},
        },
        "risks": risks,
        **({"reference": ref_summary} if ref_summary else {}),
    }


def probe_sources(
    paths: Sequence[str | Path], *, scenes: bool = False, scene_threshold: float = 0.08,
    silence: bool = False, silence_db: float = -45.0, silence_min: float = 0.4,
    srt: str | Path | None = None, bgm: str | Path | None = None, remotion_dir: str | Path | None = None,
    edit_format: str | None = None, transcript_path: str | Path | None = None,
    reference_path: str | Path | None = None, faces: bool = False, allow_download: bool = True,
    face_detector: Any = None,
) -> dict[str, Any]:
    """Probe one or more media files, attach optional cuts/silences/visual-active gaps/faces, and run preflight."""
    transcript_segs: list[dict[str, Any]] | None = None
    if transcript_path:
        raw_tr = load_json(transcript_path)
        transcript_segs = list(raw_tr.get("segments") or []) if isinstance(raw_tr, dict) else list(raw_tr or [])
    rows: list[dict[str, Any]] = []
    for idx, raw_path in enumerate(paths, start=1):
        info = probe_media(raw_path)
        entry: dict[str, Any] = {"id": f"s{idx}", **info}
        if scenes and info.get("has_video"):
            entry["cuts"] = detect_scenes(raw_path, threshold=scene_threshold)
            if transcript_segs is not None:
                entry["visual_active_gaps"] = detect_visual_active_gaps(
                    entry["cuts"], transcript_segs, float(info.get("duration_s") or 0.0),
                )
        if faces and info.get("has_video"):
            entry["faces"] = probe_video_faces(
                raw_path, cuts=entry.get("cuts") or (), duration_s=float(info.get("duration_s") or 0.0),
                allow_download=allow_download, face_detector=face_detector,
            )
        if silence and info.get("has_audio"):
            entry["silences"] = detect_silences(raw_path, noise_db=silence_db, min_duration=silence_min, total_duration=info.get("duration_s"))
        rows.append(entry)
    return {
        "sources": rows,
        "preflight": preflight_report(rows, srt=srt, bgm=bgm, remotion_dir=remotion_dir, edit_format=edit_format, reference_path=reference_path),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Probe media metadata, scene cuts, silences, visual-active gaps, optional YuNet faces, and pre-edit risks.")
    parser.add_argument("media", nargs="*", help="Input media file paths (optional when --preflight is set).")
    parser.add_argument("--preflight", action="store_true", help="Run pre-edit capability & risk check (works even with no media files).")
    parser.add_argument("--format", dest="edit_format", choices=PLAYBOOK_FORMATS, help="Optional target format for tailored preflight risk checks.")
    parser.add_argument("--srt", help="Optional explicit subtitle file (.srt/.vtt) to include in preflight.")
    parser.add_argument("--bgm", help="Optional BGM audio path to include in preflight.")
    parser.add_argument("--remotion-dir", help="Optional Remotion directory to check cached node_modules.")
    parser.add_argument("--scenes", action="store_true", help="Detect hard-cut timestamps (per-frame scene score vs local median).")
    parser.add_argument("--scene-threshold", type=float, default=0.08, help="Minimum per-frame scene score for a cut (0..1).")
    parser.add_argument("--faces", action="store_true", help="Run upstream YuNet face hints per segment (`eye_cx`, `face_pair`) into probe.json for Agent reference.")
    parser.add_argument("--no-download", action="store_true", help="Do not download missing YuNet ONNX weights when --faces is enabled.")
    parser.add_argument("--silence", action="store_true", help="Detect silence intervals.")
    parser.add_argument("--silence-db", type=float, default=-45.0, help="Silence threshold in dB.")
    parser.add_argument("--silence-min", type=float, default=0.4, help="Minimum silence duration (s).")
    parser.add_argument("--transcript", help="Optional transcript JSON to pair with --scenes and flag dialogue-free visually active gaps.")
    parser.add_argument("--reference", help="Optional reference_metrics.json to load soft format/canvas/pacing starting hints into preflight.")
    parser.add_argument("--out", help="Optional output JSON path (prints to stdout if omitted).")
    args = parser.parse_args(argv)
    if not args.media and not args.preflight:
        parser.error("provide at least one media file, or pass --preflight")
    payload = probe_sources(
        args.media, scenes=args.scenes, scene_threshold=args.scene_threshold,
        silence=args.silence, silence_db=args.silence_db, silence_min=args.silence_min,
        srt=args.srt, bgm=args.bgm, remotion_dir=args.remotion_dir,
        edit_format=args.edit_format, transcript_path=args.transcript, reference_path=args.reference,
        faces=args.faces, allow_download=not args.no_download,
    )
    if args.out:
        save_json(args.out, payload)
        risks = payload["preflight"]["risks"]
        if risks:
            sys.stderr.write(f"preflight: {len(risks)} risk(s) ({', '.join(r['code'] for r in risks)})\n")
    else:
        sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
