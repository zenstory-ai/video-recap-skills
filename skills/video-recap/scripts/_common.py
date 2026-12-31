"""Shared stdlib + ffprobe/ffmpeg utilities for video-recap atomic primitives."""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import tempfile
from fractions import Fraction
from pathlib import Path
from typing import Any, Sequence

__all__ = [
    "canvas_cover_aspect",
    "check_cold_open_hollow",
    "check_opening_immediate_repeat",
    "color_tag_args",
    "cover_crop_filter",
    "filter_script_args",
    "fit_scale_filter",
    "frame_count",
    "has_tool",
    "load_json",
    "output_color_tags",
    "parse_focus",
    "parse_fps",
    "parse_pan",
    "slice_pan",
    "probe_media",
    "resolve_source",
    "run_cmd",
    "sanitize_api_error",
    "save_json",
    "timeline_video_spans",
]

_STANDARD_FPS = (
    (23.976, Fraction(24000, 1001)), (24.0, Fraction(24, 1)), (25.0, Fraction(25, 1)),
    (29.97, Fraction(30000, 1001)), (30.0, Fraction(30, 1)), (50.0, Fraction(50, 1)),
    (59.94, Fraction(60000, 1001)), (60.0, Fraction(60, 1)),
)
_DATA_URL_RE = re.compile(r"data:[a-zA-Z0-9.+/-]+;base64,[A-Za-z0-9+/=_-]+", re.IGNORECASE)
_KEY_RE = re.compile(r"\b(?:tp|sk)-[A-Za-z0-9_-]{12,}\b")
_COLOR_FIELDS = (("color_space", "colorspace"), ("color_primaries", "color_primaries"), ("color_transfer", "color_trc"))
_UNTAGGED_COLOR = {None, "", "unknown", "unspecified", "reserved", "N/A"}
_RGB_PREFIXES = ("rgb", "bgr", "gbr", "argb", "abgr", "0rgb", "0bgr", "x2rgb", "x2bgr", "pal8", "bayer_")
_KNOWN_COLOR = {
    "colorspace": {"bt709", "fcc", "bt470bg", "smpte170m", "smpte240m", "ycgco", "bt2020nc", "bt2020c", "smpte2085", "chroma-derived-nc", "chroma-derived-c", "ictcp"},
    "color_primaries": {"bt709", "bt470m", "bt470bg", "smpte170m", "smpte240m", "film", "bt2020", "smpte428", "smpte431", "smpte432"},
    "color_trc": {"bt709", "bt470m", "bt470bg", "smpte170m", "smpte240m", "linear", "log100", "log316", "iec61966-2-4", "bt1361e", "iec61966-2-1", "bt2020-10", "bt2020-12", "smpte2084", "smpte428", "arib-std-b67"},
}
_TRC_ALIAS = {"bt470m": "gamma22", "bt470bg": "gamma28"}


def has_tool(name: str) -> str | None:
    return shutil.which(name)


def run_cmd(cmd: Sequence[str], *, timeout: float | None = None, check: bool = False) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        [str(p) for p in cmd], stdin=subprocess.DEVNULL, capture_output=True,
        text=True, encoding="utf-8", errors="replace", timeout=timeout,
    )
    if check and result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()[:500]
        raise RuntimeError(f"Command failed ({result.returncode}): {cmd[0]}: {detail}")
    return result


def load_json(path: str | Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def save_json(path: str | Path, payload: Any) -> Path:
    dest = Path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=dest.parent,
            prefix=f".{dest.stem}.", suffix=".tmp", delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, dest)
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
    return dest


def sanitize_api_error(text: Any, extra_secrets: Sequence[str] = ()) -> str:
    cleaned = _DATA_URL_RE.sub("<redacted-data-url>", str(text or ""))
    cleaned = _KEY_RE.sub("<redacted-key>", cleaned)
    for secret in extra_secrets:
        if secret:
            cleaned = cleaned.replace(str(secret), "<redacted-key>")
    return cleaned.strip()[:400]



def parse_fps(value: Any, default: Fraction = Fraction(30, 1)) -> Fraction:
    if isinstance(value, Fraction):
        return value if value > 0 else default
    if isinstance(value, int) and not isinstance(value, bool):
        return Fraction(value, 1) if 0 < value <= 240 else default
    if isinstance(value, str):
        text = value.strip()
        if "/" in text:
            num_s, den_s = text.split("/", 1)
            try:
                num, den = int(num_s), int(den_s)
                if num > 0 and den > 0:
                    return Fraction(num, den)
            except ValueError:
                pass
        if text.isdigit():
            iv = int(text)
            return Fraction(iv, 1) if 0 < iv <= 240 else default
        try:
            value = float(text)
        except ValueError:
            return default
    try:
        flt = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(flt) or not (0 < flt <= 240):
        return default
    if abs(flt - round(flt)) < 1e-6:
        return Fraction(int(round(flt)), 1)
    nearest_nom, nearest_frac = min(_STANDARD_FPS, key=lambda item: abs(flt - item[0]))
    if abs(flt - nearest_nom) <= 0.05:
        return nearest_frac
    return Fraction(flt).limit_denominator(1001)


def frame_count(duration_s: float, fps: Fraction) -> int:
    dur = float(duration_s)
    return 0 if dur <= 0 else max(1, int(round(dur * float(fps))))


_OPTION_FILES: list[bool] = []


def ffmpeg_reads_option_files() -> bool:
    """True when PATH ffmpeg accepts `-/option file` (7.0+; 9.0 removed `-filter_complex_script`). Probed once by behaviour."""
    if not _OPTION_FILES:
        ok = False
        if shutil.which("ffmpeg"):
            with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as fh:
                fh.write("anullsrc")
            try:
                res = run_cmd(["ffmpeg", "-hide_banner", "-/filter_complex", fh.name, "-t", "0.01", "-f", "null", "-"], timeout=30)
                ok = "Unrecognized option" not in (res.stderr or "")
            except (OSError, subprocess.SubprocessError):
                ok = False
            finally:
                os.unlink(fh.name)
        _OPTION_FILES.append(ok)
    return _OPTION_FILES[0]


def filter_script_args(flag: str, expr: str, work_dir: Path, threshold: int = 4096) -> tuple[list[str], Path | None]:
    if len(expr.encode("utf-8")) <= threshold:
        return [f"-{flag}", expr], None
    legacy = {"filter_complex": "-filter_complex_script", "vf": "-filter_script:v", "af": "-filter_script:a"}
    script_flag = f"-/{flag}" if ffmpeg_reads_option_files() or flag not in legacy else legacy[flag]
    work_dir.mkdir(parents=True, exist_ok=True)
    path = work_dir / f".filter_{flag}_{os.getpid()}.txt"
    path.write_text(expr, encoding="utf-8")
    return [script_flag, str(path)], path


def parse_focus(focus: Any) -> tuple[float, float] | None:
    """Parse normalized `[cx, cy]` focus point clamped to `[0.0, 1.0]` (None if unset/invalid)."""
    if not isinstance(focus, (list, tuple)) or len(focus) != 2:
        return None
    try:
        fx, fy = float(focus[0]), float(focus[1])
    except (TypeError, ValueError):
        return None
    return (max(0.0, min(1.0, fx)), max(0.0, min(1.0, fy))) if math.isfinite(fx) and math.isfinite(fy) else None


def parse_pan(pan: Any, clip_dur: float | None = None) -> dict[str, Any] | None:
    """Validate optional `video[].pan` (`from`/`to` `[cx,cy]`, clip-relative `start_s`/`end_s` >= 0.35s)."""
    if pan is None:
        return None
    if not isinstance(pan, dict):
        raise ValueError("pan must be an object with 'from' and 'to' [cx, cy] coordinates")
    p_from, p_to = parse_focus(pan.get("from")), parse_focus(pan.get("to"))
    if p_from is None or p_to is None:
        raise ValueError("pan requires valid numeric 'from' and 'to' [cx, cy] coordinates")
    try:
        t0 = float(pan.get("start_s", 0.0))
        t1 = float(clip_dur if pan.get("end_s") is None and clip_dur is not None else pan["end_s"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("pan requires numeric 'start_s' and 'end_s' (clip-relative seconds)") from exc
    if not (math.isfinite(t0) and math.isfinite(t1)) or t0 < 0.0 or t1 <= t0:
        raise ValueError(f"pan requires 0 <= start_s < end_s, got [{t0}, {t1}]")
    if t1 - t0 < 0.35 - 1e-6:
        raise ValueError(f"pan duration {t1 - t0:.3f}s is shorter than minimum 0.35s")
    if clip_dur is not None and (t0 >= clip_dur or t1 > clip_dur + 0.15):
        raise ValueError(f"pan window [{t0:.3f}, {t1:.3f}] exceeds clip duration {clip_dur:.3f}s")
    return {"from": p_from, "to": p_to, "start_s": t0, "end_s": min(t1, clip_dur) if clip_dur is not None else t1}


def slice_pan(clip: dict[str, Any], old_dur: float, t0: float, t1: float) -> None:
    """Rebase `clip["pan"]` in place after trimming to clip-relative `[t0, t1]`; moves under 0.35s become a static `focus`."""
    p = parse_pan(clip.get("pan"), clip_dur=old_dur)
    if p is None or (t0 <= 1e-6 and t1 >= old_dur - 1e-6):
        return

    def at(t: float) -> list[float]:
        u = max(0.0, min(1.0, (t - p["start_s"]) / (p["end_s"] - p["start_s"])))
        return [round(a + (b - a) * u * u * (3 - 2 * u), 4) for a, b in zip(p["from"], p["to"])]

    lo, hi = max(t0, p["start_s"]), min(t1, p["end_s"])
    if hi - lo < 0.35:
        del clip["pan"]
        clip["focus"] = at((t0 + t1) / 2)
    else:
        clip["pan"] = {"from": at(lo), "to": at(hi), "start_s": round(lo - t0, 4), "end_s": round(hi - t0, 4)}


def cover_crop_filter(aspect_ratio: float, focus: Any = None) -> str:
    """Crop source frame to `aspect_ratio` centering the window on normalized subject `focus` `[cx, cy]`."""
    fx, fy = parse_focus(focus) or (0.5, 0.5)
    r = max(0.05, float(aspect_ratio))
    return (
        f"crop=if(gt(iw/ih\\,{r:.6f})\\,trunc(ih*{r:.6f}/2)*2\\,iw)"
        f":if(gt(iw/ih\\,{r:.6f})\\,ih\\,trunc(iw/{r:.6f}/2)*2)"
        f":min(iw-ow\\,max(0\\,iw*{fx:.3f}-ow/2)):min(ih-oh\\,max(0\\,ih*{fy:.3f}-oh/2))"
    )


def fit_scale_filter(tw: int, th: int, fit: str, focus: Any = None, *, pan: Any = None, clip_dur: float | None = None) -> str:
    """Build ffmpeg scale+crop/pad filter for `contain` or `cover` (static `focus` or smoothstep `pan`)."""
    if str(fit or "contain") == "cover":
        p = parse_pan(pan, clip_dur=clip_dur)
        if p is not None:
            (fx0, fy0), (fx1, fy1), t0, t1 = p["from"], p["to"], p["start_s"], p["end_s"]
            dur = max(0.35, t1 - t0)
            u = f"clip((t-{t0:.4f})/{dur:.4f}\\,0\\,1)"
            s = f"pow({u}\\,2)*(3-2*{u})"
            cx = f"{fx0:.4f}" if abs(fx1 - fx0) < 1e-6 else f"({fx0:.4f}+({fx1 - fx0:.4f})*{s})"
            cy = f"{fy0:.4f}" if abs(fy1 - fy0) < 1e-6 else f"({fy0:.4f}+({fy1 - fy0:.4f})*{s})"
            return (
                f"scale={tw}:{th}:force_original_aspect_ratio=increase,"
                f"crop={tw}:{th}:min(iw-ow\\,max(0\\,iw*{cx}-ow/2)):min(ih-oh\\,max(0\\,ih*{cy}-oh/2)),setsar=1"
            )
        fx, fy = parse_focus(focus) or (0.5, 0.5)
        return (
            f"scale={tw}:{th}:force_original_aspect_ratio=increase,"
            f"crop={tw}:{th}:min(iw-ow\\,max(0\\,iw*{fx:.3f}-ow/2)):min(ih-oh\\,max(0\\,ih*{fy:.3f}-oh/2)),setsar=1"
        )
    return f"scale={tw}:{th}:force_original_aspect_ratio=decrease,pad={tw}:{th}:(ow-iw)/2:(oh-ih)/2,setsar=1"


def check_cold_open_hollow(spans: Sequence[dict[str, Any]], *, tol_s: float = 1.0) -> list[dict[str, Any]]:
    """Detect when body clips `[*, a] -> [b, *]` skip the exact cold-open hook span `video[0]` `[a, b]`."""
    if len(spans) < 3:
        return []
    hook = spans[0]
    h_src, a, b = str(hook["source"]), float(hook["in"]), float(hook["out"])
    if b - a < 0.5:
        return []
    hints: list[dict[str, Any]] = []
    for i in range(1, len(spans) - 1):
        prev, cur = spans[i], spans[i + 1]
        if str(prev["source"]) != h_src or str(cur["source"]) != h_src:
            continue
        p_out, c_in = float(prev["out"]), float(cur["in"])
        removed = min(c_in, b) - max(p_out, a)  # 钩子被正文真正剪掉的长度
        if removed >= 0.5 * (b - a) and abs(p_out - a) <= tol_s and abs(c_in - b) <= tol_s:
            hints.append({
                "check": "visual_health", "code": "cold_open_body_hollow",
                "clip_ids": [hook["id"], prev["id"], cur["id"]],
                "hook_range": [round(a, 3), round(b, 3)], "body_gap": [round(p_out, 3), round(c_in, 3)],
                "at_s": round(float(cur["timeline_start"]), 3),
                "detail": f"正文 {prev['id']}→{cur['id']} 在 [{p_out:.2f}s, {c_in:.2f}s] 原位跳过冷开场钩子 {hook['id']} [{a:.2f}s, {b:.2f}s]，疑似叙事挖空",
            })
    return hints


def check_opening_immediate_repeat(
    spans: Sequence[dict[str, Any]], *, max_hook_s: float = 4.5, min_overlap_s: float = 0.4,
) -> list[dict[str, Any]]:
    """Flag when an opening hook (first 1-2 contiguous same-source clips <= 4.5s) overlaps >= 0.4s with the very next clip."""
    if len(spans) < 2:
        return []
    candidates: list[tuple[list[dict[str, Any]], dict[str, Any]]] = []
    if float(spans[0]["duration"]) <= max_hook_s:
        candidates.append(([spans[0]], spans[1]))
    if (
        len(spans) >= 3
        and str(spans[0]["source"]) == str(spans[1]["source"])
        and abs(float(spans[1]["in"]) - float(spans[0]["out"])) <= 0.15
        and float(spans[0]["duration"]) + float(spans[1]["duration"]) <= max_hook_s
    ):
        candidates.append(([spans[0], spans[1]], spans[2]))
    for head, nxt in candidates:
        src = str(head[0]["source"])
        if str(nxt["source"]) != src:
            continue
        h_in = min(float(c["in"]) for c in head)
        h_out = max(float(c["out"]) for c in head)
        ov_s, ov_e = max(h_in, float(nxt["in"])), min(h_out, float(nxt["out"]))
        if ov_e - ov_s >= min_overlap_s:
            return [{
                "check": "visual_health", "code": "opening_immediate_repeat",
                "clip_id": nxt["id"], "clip_ids": [c["id"] for c in head] + [nxt["id"]],
                "overlap_s": round(ov_e - ov_s, 3),
                "source_window": [round(ov_s, 3), round(ov_e, 3)],
                "at_s": round(float(nxt["timeline_start"]), 3),
                "detail": f"片头钩子 {'+'.join(str(c['id']) for c in head)} 与紧接正文首镜 {nxt['id']} 同源重叠 {ov_e - ov_s:.2f}s（[{ov_s:.2f}s, {ov_e:.2f}s]），疑似 0 秒贴脸复读",
            }]
    return []


def canvas_cover_aspect(timeline: dict[str, Any]) -> float | None:
    """Target foreground aspect ratio (w/h) when `canvas.viewport.fit == 'cover'`, else None."""
    canvas = timeline.get("canvas") or {}
    vp = canvas.get("viewport") or {}
    if str(vp.get("fit") or "contain") != "cover":
        return None
    cw, ch = float(canvas.get("width") or 0), float(canvas.get("height") or 0)
    if cw <= 0 or ch <= 0:
        return None
    if str((canvas.get("backdrop") or {}).get("kind") or "none") in {"blur", "color"}:
        return (float(vp.get("w", 1.0)) * cw) / max(1.0, float(vp.get("h", 1.0)) * ch)
    return cw / ch


def resolve_source(timeline: dict[str, Any], ref: str, base_dir: str | Path | None = None) -> Path:
    raw = (timeline.get("sources") or {}).get(ref, ref)
    candidate = Path(str(raw))
    return candidate if (candidate.is_absolute() or base_dir is None) else (Path(base_dir) / candidate).resolve()


def timeline_video_spans(timeline: dict[str, Any], *, default_fps: Any = None) -> tuple[list[dict[str, Any]], float]:
    spans: list[dict[str, Any]] = []
    cursor = 0.0
    fps = parse_fps((timeline.get("canvas") or {}).get("fps"), default=parse_fps(default_fps))
    for idx, clip in enumerate(timeline.get("video") or ()):
        src_in, src_out = float(clip["in"]), float(clip["out"])
        speed = float(clip.get("speed") or 1.0)  # <1 slows the picture down: timeline length = source length / speed
        if not 0.5 <= speed <= 2.0:
            raise ValueError(f"Video clip {clip.get('id', idx)} speed {speed} outside [0.5, 2.0]")
        dur = (src_out - src_in) / speed
        if dur <= 0:
            raise ValueError(f"Video clip {clip.get('id', idx)} has non-positive duration")
        out_dur = frame_count(dur, fps) / float(fps)  # 画面按整帧出，游标同口径累加，几百段不漂移
        spans.append({
            "index": idx, "id": clip.get("id", f"v{idx + 1}"), "source": clip["source"],
            "in": src_in, "out": src_out, "duration": dur, "speed": speed,
            "timeline_start": round(cursor, 6), "timeline_end": round(cursor + out_dur, 6), "clip": clip,
        })
        cursor += out_dur
    return spans, round(cursor, 6)


def _parse_ratio(value: Any) -> float | None:
    if value in (None, "", "0:1", "0/1", "N/A"):
        return None
    left, sep, right = str(value).replace("/", ":").partition(":")
    try:
        num, den = float(left), (float(right) if sep else 1.0)
    except ValueError:
        return None
    return num / den if num > 0 and den > 0 else None


def _stream_rotation(stream: dict[str, Any]) -> int:
    for raw in (stream.get("tags", {}).get("rotate"), stream.get("rotation")):
        if raw not in (None, ""):
            return int(round(float(raw))) % 360
    for item in stream.get("side_data_list") or ():
        if item.get("rotation") not in (None, ""):
            return int(round(float(item["rotation"]))) % 360
    return 0


def output_color_tags(stream: dict[str, Any]) -> dict[str, Any]:
    declared = {opt: stream.get(key) for key, opt in _COLOR_FIELDS}
    from_rgb = declared["colorspace"] == "gbr" or str(stream.get("pix_fmt") or "").startswith(_RGB_PREFIXES)
    if from_rgb:
        declared["colorspace"] = "bt709"
    if all(v in _UNTAGGED_COLOR or v == "bt709" for v in declared.values()):
        tags: dict[str, Any] = {opt: "bt709" for _, opt in _COLOR_FIELDS}
    else:
        tags = {opt: v for opt, v in declared.items() if v in _KNOWN_COLOR[opt]}
    tags["color_range"] = "tv" if from_rgb else ("pc" if stream.get("color_range") == "pc" else "tv")
    if from_rgb:
        tags["from_rgb"] = True
    return tags


def color_tag_args(tags: dict[str, Any]) -> list[str]:
    args: list[str] = []
    for _, opt in _COLOR_FIELDS:
        if opt in tags:
            val = _TRC_ALIAS.get(tags[opt], tags[opt]) if opt == "color_trc" else tags[opt]
            args.extend([f"-{opt}", str(val)])
    return [*args, "-color_range", str(tags.get("color_range", "tv"))]


def _pos_float(val: Any) -> float | None:
    try:
        flt = float(val)
        return flt if math.isfinite(flt) and flt > 0 else None
    except (TypeError, ValueError):
        return None


def probe_media(path: str | Path) -> dict[str, Any]:
    media_path = Path(path)
    if not media_path.is_file():
        raise FileNotFoundError(f"Media file not found: {media_path}")
    if not has_tool("ffprobe"):
        raise RuntimeError("ffprobe not found on PATH")
    res = run_cmd([
        "ffprobe", "-v", "error", "-print_format", "json",
        "-show_format", "-show_streams", str(media_path),
    ], check=True)
    raw = json.loads(res.stdout)
    fmt, streams = raw.get("format") or {}, raw.get("streams") or []
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    sub_streams = [
        {"index": s.get("index"), "codec_name": s.get("codec_name"), "language": (s.get("tags") or {}).get("language")}
        for s in streams if s.get("codec_type") == "subtitle"
    ]
    duration_s = next(
        (v for cand in (fmt.get("duration"), (v_stream or {}).get("duration"), (a_stream or {}).get("duration")) if (v := _pos_float(cand)) is not None),
        0.0,
    )

    info: dict[str, Any] = {
        "path": str(media_path), "format_name": fmt.get("format_name"),
        "size_bytes": media_path.stat().st_size, "duration_s": round(duration_s, 4),
        "has_video": v_stream is not None, "has_audio": a_stream is not None,
        "subtitle_streams": sub_streams,
    }
    if v_stream is not None:
        coded_w, coded_h = int(v_stream.get("width") or 0), int(v_stream.get("height") or 0)
        sar_str, dar_str = v_stream.get("sample_aspect_ratio") or "1:1", v_stream.get("display_aspect_ratio") or ""
        sar, dar, rot = _parse_ratio(sar_str) or 1.0, _parse_ratio(dar_str), _stream_rotation(v_stream)
        disp_w = coded_w * sar if _parse_ratio(sar_str) else (coded_h * dar if dar else float(coded_w))
        disp_h = float(coded_h)
        if rot in {90, 270}:
            disp_w, disp_h = disp_h, disp_w
        w, h = max(1, int(round(disp_w))), max(1, int(round(disp_h)))
        avg_r = v_stream.get("avg_frame_rate")
        fps_frac = parse_fps(avg_r if avg_r not in (None, "", "0/0", "0/1") else v_stream.get("r_frame_rate"))
        info.update({
            "width": w, "height": h, "coded_width": coded_w, "coded_height": coded_h,
            "rotation": rot, "sar": sar_str, "dar": dar_str or f"{w}:{h}",
            "fps": round(float(fps_frac), 3), "fps_rational": f"{fps_frac.numerator}/{fps_frac.denominator}",
            "codec_name": v_stream.get("codec_name"), "pix_fmt": v_stream.get("pix_fmt"),
            "color_tags": output_color_tags(v_stream),
        })
    if a_stream is not None:
        info.update({
            "audio_codec": a_stream.get("codec_name"),
            "sample_rate": int(a_stream.get("sample_rate") or 0),
            "channels": int(a_stream.get("channels") or 0),
            "audio_duration_s": round(_pos_float(a_stream.get("duration")) or duration_s, 4),
        })
    return info
