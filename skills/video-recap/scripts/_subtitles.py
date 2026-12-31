"""SRT/ASS subtitle parsing, semantic balanced wrapping, and canvas-scaled ASS rendering."""

from __future__ import annotations

import re
import statistics
from decimal import Decimal
from pathlib import Path
from typing import Any, Sequence

__all__ = [
    "align_cues_with_words",
    "check_subtitle_structure",
    "parse_srt",
    "wrap_subtitle_text",
    "write_ass",
    "write_srt",
]

_HEX_COLOR_RE = re.compile(r"^#([0-9a-fA-F]{6})([0-9a-fA-F]{2})?$")
_ASS_COLOR_RE = re.compile(r"^&H([0-9a-fA-F]{6}|[0-9a-fA-F]{8})&?$", re.IGNORECASE)
_SRT_TIME_RE = re.compile(
    r"(?:(\d{1,2}):)?(\d{2}):(\d{2})(?:[,.](\d{1,3}))?\s*-->\s*(?:(\d{1,2}):)?(\d{2}):(\d{2})(?:[,.](\d{1,3}))?"
)
_TRAILING_PUNCT = "。，、；：,.;:،؛"
_CLAUSE_PUNCT = set("，、；：,;！？!?。،؛؟")
_SOFT_BREAK_HEAD = set("但却而在把被让用从到和与又就才也")
_RTL_RE = re.compile(r"[\u0590-\u08FF\uFB1D-\uFDFF\uFE70-\uFEFF]")
_RTL_LANGS = frozenset({"ar", "arc", "dv", "fa", "ha", "he", "iw", "khw", "ks", "ku", "ps", "sd", "ug", "ur", "yi"})
_REF_W, _REF_H = 1280.0, 720.0


def seconds_to_srt_time(seconds: float) -> str:
    """Format seconds as `HH:MM:SS,mmm` using Decimal flooring."""
    total_ms = int(Decimal(str(max(0.0, float(seconds)))) * 1000)
    h, rem = divmod(total_ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def seconds_to_ass_time(seconds: float) -> str:
    """Format seconds as ASS `H:MM:SS.cc`."""
    cs_total = int(round(max(0.0, float(seconds)) * 100))
    h, rem = divmod(cs_total, 360_000)
    m, rem = divmod(rem, 6_000)
    s, cs = divmod(rem, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def normalize_ass_color(value: Any, default: str = "&H00FFFFFF") -> str:
    """Convert `#RRGGBB[AA]` or `&HAABBGGRR` into canonical `&HAABBGGRR`."""
    raw = str(value or "").strip()
    if not raw:
        return default
    m_hex = _HEX_COLOR_RE.match(raw)
    if m_hex:
        rgb, alpha_hex = m_hex.group(1).upper(), m_hex.group(2)
        ass_alpha = f"{255 - int(alpha_hex, 16):02X}" if alpha_hex else "00"
        return f"&H{ass_alpha}{rgb[4:6]}{rgb[2:4]}{rgb[0:2]}"
    m_ass = _ASS_COLOR_RE.match(raw)
    if m_ass:
        digits = m_ass.group(1).upper()
        return f"&H00{digits}" if len(digits) == 6 else f"&H{digits}"
    return raw


def escape_ass_text(text: str) -> str:
    return (
        str(text).replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")
        .replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\\N")
    )


def _is_wide_glyph(ch: str) -> bool:
    cp = ord(ch)
    return (
        0x1100 <= cp <= 0x11FF
        or 0x2E80 <= cp <= 0x9FFF
        or 0xAC00 <= cp <= 0xD7AF
        or 0xF900 <= cp <= 0xFAFF
        or 0xFE10 <= cp <= 0xFE6F
        or 0xFF00 <= cp <= 0xFF60
        or cp >= 0x1F000
    )


def _display_width(text: str) -> float:
    return sum(1.0 if _is_wide_glyph(ch) else 0.55 for ch in text)


def _tokenize_atomic(text: str) -> list[str]:
    return re.findall(
        r"[A-Za-z0-9\u00C0-\u024F\u1E00-\u1EFF]+(?:[.'%/:+-][A-Za-z0-9\u00C0-\u024F\u1E00-\u1EFF]+)*[%％]?|[\u0590-\u08FF\u0400-\u04FF\uFB1D-\uFEFF]+|[\u0E00-\u0E7F]+|\s+|.",
        text,
    )


def _is_rtl_style(cfg: dict[str, Any], cues: Sequence[dict[str, Any]]) -> bool:
    if cfg.get("rtl") is not None:
        return bool(cfg["rtl"])
    lang = str(cfg.get("language") or cfg.get("lang") or "").strip().lower()
    if lang and re.split(r"[-_]", lang)[0] in _RTL_LANGS:
        return True
    return any(_RTL_RE.search(str(c.get("text") or "")) for c in cues)


def _rtl_line_mark(text: str, *, force: bool = False) -> str:
    return "\n".join(
        ("\u200F" + ln if ln and not ln.startswith("\u200F") and (force or _RTL_RE.search(ln)) else ln)
        for ln in text.split("\n")
    )


def _clean_line(line: str, strip_trailing_punct: bool) -> str:
    s = line.strip()
    return s.rstrip(_TRAILING_PUNCT).strip() if strip_trailing_punct else s


def wrap_subtitle_text(
    text: str,
    max_chars: int = 16,
    *,
    strip_trailing_punct: bool = True,
) -> str:
    """Wrap CJK/Latin subtitle text with semantic balanced 2-line preference, keeping numbers intact."""
    clean = _clean_line(re.sub(r"\s+", " ", str(text or "").strip()), strip_trailing_punct)
    if not clean or max_chars <= 0 or _display_width(clean) <= max_chars:
        return clean

    tokens = _tokenize_atomic(clean)
    total_w = _display_width(clean)
    best: tuple[float, str, str] | None = None
    for idx in range(1, len(tokens)):
        left = _clean_line("".join(tokens[:idx]), strip_trailing_punct)
        right = _clean_line("".join(tokens[idx:]), strip_trailing_punct)
        if not left or not right:
            continue
        wl, wr = _display_width(left), _display_width(right)
        if wl > max_chars or wr > max_chars:
            continue
        score = abs(wl - wr) / max(total_w, 1.0)
        prev_tok, next_tok = tokens[idx - 1], tokens[idx]
        if prev_tok and prev_tok[-1] in _CLAUSE_PUNCT:
            score -= 0.65
        elif prev_tok.isspace() or next_tok.isspace():
            score -= 0.35
        elif next_tok and next_tok[0] in _SOFT_BREAK_HEAD:
            score -= 0.12
        if best is None or score < best[0]:
            best = (score, left, right)
    if best is not None:
        return f"{best[1]}\n{best[2]}"

    lines: list[str] = []
    buf = ""
    for tok in tokens:
        if not buf and tok.isspace():
            continue
        if _display_width(buf + tok) <= max_chars or not buf:
            buf += tok
        else:
            lines.append(_clean_line(buf, strip_trailing_punct))
            buf = "" if tok.isspace() else tok
    if buf.strip():
        lines.append(_clean_line(buf, strip_trailing_punct))
    return "\n".join(line for line in lines if line)


def _parse_ts(h: str | None, m: str, s: str, ms: str | None) -> float:
    ms_val = int(ms.ljust(3, "0")) if ms else 0
    return int(h or 0) * 3600 + int(m) * 60 + int(s) + ms_val / 1000.0


def parse_srt(path: str | Path) -> list[dict[str, Any]]:
    """Parse an SRT or WebVTT file into `[{"start", "end", "text"}]`."""
    raw = Path(path).read_text(encoding="utf-8", errors="replace").lstrip("\ufeff")
    lines = [line.strip() for line in raw.splitlines()]
    is_vtt = bool(lines and lines[0].upper().startswith("WEBVTT"))
    ts_hits = [(idx, m) for idx, line in enumerate(lines) if (m := _SRT_TIME_RE.search(line))]
    cues: list[dict[str, Any]] = []
    for pos, (ts_idx, match) in enumerate(ts_hits):
        start, end = _parse_ts(*match.groups()[:4]), _parse_ts(*match.groups()[4:])
        stop = ts_hits[pos + 1][0] if pos + 1 < len(ts_hits) else len(lines)
        body: list[str] = []
        broke = False
        last_idx = -1
        for idx in range(ts_idx + 1, stop):
            line = lines[idx]
            if is_vtt and not lines[idx - 1] and line.split(" ", 1)[0] in {"NOTE", "STYLE", "REGION"}:
                broke = True
                break
            if line:
                body.append(line)
                last_idx = idx
        has_next = pos + 1 < len(ts_hits)
        vtt_cue_id = is_vtt and last_idx == stop - 1 and last_idx >= 2 and not lines[last_idx - 1]
        if has_next and not broke and body and (body[-1].isdigit() or vtt_cue_id):
            body.pop()
        text = "\n".join(body).strip()
        if text and end > start:
            cues.append({"start": round(start, 4), "end": round(end, 4), "text": text})
    return cues


def write_srt(
    cues: Sequence[dict[str, Any]],
    out_path: str | Path,
    *,
    strip_trailing_punct: bool = False,
) -> Path:
    """Write cues to UTF-8 SRT file."""
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    idx = 0
    for cue in cues:
        text, start, end = str(cue.get("text") or "").strip(), float(cue["start"]), float(cue["end"])
        if not text or end <= start:
            continue
        if strip_trailing_punct:
            text = text.rstrip(_TRAILING_PUNCT)
        idx += 1
        lines.extend([str(idx), f"{seconds_to_srt_time(start)} --> {seconds_to_srt_time(end)}", text, ""])
    out.write_text("\n".join(lines), encoding="utf-8")
    return out


def write_ass(
    cues: Sequence[dict[str, Any]],
    canvas: dict[str, Any],
    out_path: str | Path,
    *,
    style: dict[str, Any] | None = None,
    safe_y: Sequence[float] | None = None,
) -> Path:
    """Generate canvas-scaled ASS subtitles with balanced wrapping, fade-in, and optional glow."""
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    cfg = dict(style or {})
    cw, ch = int(canvas.get("width", 1280)), int(canvas.get("height", 720))
    max_chars = int(cfg.get("max_chars", 16 if ch >= cw else 22))
    kx, ky = cw / _REF_W, ch / _REF_H

    margin_l = int(round(float(cfg.get("margin_l", 40)) * kx))
    margin_r = int(round(float(cfg.get("margin_r", 40)) * kx))
    band = safe_y or cfg.get("safe_y")
    margin_v = (
        max(8, int(round(ch * max(0.0, 1.0 - float(band[1])))))
        if band and len(band) == 2
        else int(round(float(cfg.get("margin_v", 48)) * ky))
    )
    usable_w = max(1.0, cw - margin_l - margin_r)
    req_font = float(cfg.get("font_size", 46))
    font_size = max(14, int(min(req_font * (ky if "font_size" not in cfg else 1.0), usable_w / max(1, max_chars))))
    font_name = str(cfg.get("font_name") or "PingFang SC")
    has_narr = any(c.get("style") != "dialogue" and str(c.get("text") or "").strip() for c in cues)
    has_dial = any(c.get("style") == "dialogue" and str(c.get("text") or "").strip() for c in cues)
    mixed_roles = has_narr and has_dial
    narr_default = "&H0000E6FF" if mixed_roles else "&H00FFFFFF"  # warm yellow #FFE600 when paired with white dialogue
    primary = normalize_ass_color(cfg.get("narration_color") or cfg.get("primary_color"), narr_default)
    dialogue_col = normalize_ass_color(cfg.get("dialogue_color"), "&H00FFFFFF" if mixed_roles else "&H00E8E8E8")
    outline_col = normalize_ass_color(cfg.get("outline_color"), "&H00000000")
    outline, shadow, glow = round(float(cfg.get("outline", 2.5)), 2), round(float(cfg.get("shadow", 1.0)), 2), float(cfg.get("glow", 0.0))
    strip_punct = bool(cfg.get("strip_trailing_punct", True))
    rtl = _is_rtl_style(cfg, cues)
    raw_enc = cfg.get("encoding")
    encoding = int(raw_enc) if raw_enc is not None else (-1 if rtl else 1)

    # Auto-fit max_chars/font_size slightly if long non-CJK cues would spill past 2 lines.
    if cues and any(len(wrap_subtitle_text(str(c.get("text") or ""), max_chars, strip_trailing_punct=strip_punct).splitlines()) > 2 for c in cues):
        max_chars = int(round(max_chars * 1.25))
        font_size = max(14, int(min(font_size, round(usable_w / max(1, max_chars)))))

    lines = [
        "[Script Info]", "ScriptType: v4.00+", "WrapStyle: 0", "ScaledBorderAndShadow: yes",
        f"PlayResX: {cw}", f"PlayResY: {ch}", "", "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Default,{font_name},{font_size},{primary},&H000000FF,{outline_col},&H64000000,-1,0,0,0,100,100,0,0,1,{outline},{shadow},2,{margin_l},{margin_r},{margin_v},{encoding}",
        f"Style: Dialogue,{font_name},{font_size},{dialogue_col},&H000000FF,{outline_col},&H64000000,0,0,0,0,100,100,0,0,1,{outline},{shadow},2,{margin_l},{margin_r},{margin_v},{encoding}",
    ]
    if glow > 0:
        lines.append(
            f"Style: Glow,{font_name},{font_size},&H96000000,&H000000FF,&H88000000,&H00000000,-1,0,0,0,100,100,0,0,1,{round(max(3.6, outline + 2.0), 2)},0,2,{margin_l},{margin_r},{margin_v},{encoding}"
        )
    lines.extend(["", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"])

    for cue in cues:
        raw_text, start, end = str(cue.get("text") or "").strip(), float(cue["start"]), float(cue["end"])
        if not raw_text or end <= start:
            continue
        wrapped_raw = wrap_subtitle_text(raw_text, max_chars, strip_trailing_punct=strip_punct)
        if rtl:
            wrapped_raw = _rtl_line_mark(wrapped_raw, force=bool(cfg.get("rtl")))
        wrapped = escape_ass_text(wrapped_raw)
        style_name = "Dialogue" if cue.get("style") == "dialogue" else "Default"
        s_ts, e_ts = seconds_to_ass_time(start), seconds_to_ass_time(end)
        if glow > 0:
            lines.append(f"Dialogue: 0,{s_ts},{e_ts},Glow,,0,0,0,,{{\\blur{glow:.1f}\\fad(90,70)}}{wrapped}")
            lines.append(f"Dialogue: 1,{s_ts},{e_ts},{style_name},,0,0,0,,{{\\fad(90,70)}}{wrapped}")
        else:
            lines.append(f"Dialogue: 0,{s_ts},{e_ts},{style_name},,0,0,0,,{{\\fad(90,70)}}{wrapped}")

    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


_SENTENCE_END_PUNCT = frozenset("。！？!?.…؟۔")
_ALIGN_NORM_RE = re.compile(r"[^\w\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]+", re.UNICODE)


def _merge_spans(intervals: Sequence[tuple[float, float]], *, bridge_s: float = 0.5) -> list[tuple[float, float]]:
    ordered = sorted((a, b) for a, b in intervals if b > a)
    merged: list[tuple[float, float]] = []
    for a, b in ordered:
        if merged and a <= merged[-1][1] + bridge_s:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


def check_subtitle_structure(
    subs: Sequence[dict[str, Any]], dur: float, timeline: dict[str, Any], spans: Sequence[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Flag >12s subtitle gaps inside dialogue/narration zones and <40ms truncated final subtitles."""
    hints: list[dict[str, Any]] = []
    zones_raw: list[tuple[float, float]] = []
    for n in (timeline.get("audio") or {}).get("narration") or ():
        at, nd = float(n.get("at", 0.0)), float(n.get("duration") or 0.0)
        if nd > 0:
            zones_raw.append((max(0.0, at), min(dur, at + nd)))
    for sp in spans:
        c = sp.get("clip") or {}
        if str(c.get("audio", "keep")).lower() != "mute" and float(c.get("audio_gain", 1.0)) > 0:
            zones_raw.append((max(0.0, float(sp["timeline_start"])), min(dur, float(sp["timeline_end"]))))
    if not zones_raw and subs and dur > 0:
        zones_raw.append((0.0, dur))
    sub_spans = _merge_spans([(float(s["start"]), float(s["end"])) for s in subs if float(s["end"]) > float(s["start"])], bridge_s=0.05)
    for z0, z1 in _merge_spans(zones_raw, bridge_s=0.5):
        if z1 - z0 <= 12.0:
            continue
        cursor = z0
        for s0, s1 in sub_spans:
            if s1 <= cursor:
                continue
            if s0 >= z1:
                break
            if s0 - cursor > 12.0:
                hints.append({"check": "subtitle_and_timing", "code": "subtitle_long_gap", "start_s": round(cursor, 3), "end_s": round(s0, 3), "duration_s": round(s0 - cursor, 3), "at_s": round(cursor, 3), "detail": f"对白/解说区 {cursor:.2f}–{s0:.2f}s 连续 {s0 - cursor:.1f}s 无字幕（>12s）"})
            cursor = max(cursor, min(z1, s1))
        if z1 - cursor > 12.0:
            hints.append({"check": "subtitle_and_timing", "code": "subtitle_long_gap", "start_s": round(cursor, 3), "end_s": round(z1, 3), "duration_s": round(z1 - cursor, 3), "at_s": round(cursor, 3), "detail": f"对白/解说区 {cursor:.2f}–{z1:.2f}s 连续 {z1 - cursor:.1f}s 无字幕（>12s）"})
    if subs and dur > 0:
        last = subs[-1]
        l_end, l_txt = float(last["end"]), str(last.get("text") or "").rstrip("”’\"'」』）)】》] \n")
        gap_s = dur - l_end
        if l_txt and gap_s < 0.04 and l_txt[-1] not in _SENTENCE_END_PUNCT:
            hints.append({"check": "subtitle_and_timing", "code": "subtitle_tail_truncated", "index": len(subs) - 1, "end_s": round(l_end, 3), "video_end_s": round(dur, 3), "gap_ms": round(gap_s * 1000.0, 1), "at_s": round(float(last["start"]), 3), "detail": f"末条字幕距片尾仅 {gap_s * 1000.0:.0f}ms（<40ms）且无句末标点，疑似末句截尾"})
    return hints


def _norm_tokens(text: str) -> set[str]:
    clean = _ALIGN_NORM_RE.sub(" ", text.lower()).strip()
    toks = set(clean.split())
    cjk = {ch for ch in clean if "\u4e00" <= ch <= "\u9fff" or "\u3040" <= ch <= "\u30ff" or "\uac00" <= ch <= "\ud7af"}
    return toks | cjk


def align_cues_with_words(
    cues: Sequence[dict[str, Any]], words: Sequence[dict[str, Any]], *, max_shift_s: float = 1.5,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Align external manual SRT cues to Whisper word timestamps (handles both same-language and foreign dubs)."""
    w_list = sorted(
        [{"start": float(w["start"]), "end": float(w["end"]), "word": str(w.get("word") or w.get("text") or "").strip()}
         for w in words if float(w.get("end") or 0) > float(w.get("start") or 0)],
        key=lambda x: x["start"],
    )
    if not cues or not w_list:
        return [dict(c) for c in cues], {"requested": True, "applied": False, "reason": "no_words", "aligned_cues": 0, "total_cues": len(cues)}

    # Utterances come from every word, so a search window can never fake a boundary inside continuous speech.
    utts: list[list[dict[str, Any]]] = []
    for w in w_list:
        if utts and w["start"] - utts[-1][-1]["end"] <= 0.35:
            utts[-1].append(w)
        else:
            utts.append([w])

    def _pick_span(c0: float, c1: float, c_toks: set[str], lo: float, hi: float) -> tuple[float, float, list[dict[str, Any]]] | None:
        cand = [w for w in w_list if w["end"] >= lo and w["start"] <= hi]
        if not cand:
            return None
        if c_toks:
            best_score, best_pair = 0.0, None
            c_mid = (c0 + c1) / 2.0
            for i in range(len(cand)):
                acc: set[str] = set()
                for j in range(i, min(len(cand), i + 28)):
                    acc |= _norm_tokens(cand[j]["word"])
                    inter = len(acc & c_toks)
                    if not inter:
                        continue
                    dice = 2.0 * inter / max(1, len(acc) + len(c_toks))
                    dist_pen = 0.08 * abs((cand[i]["start"] + cand[j]["end"]) / 2.0 - c_mid)
                    score = dice - dist_pen
                    if dice >= 0.25 and score > best_score:
                        best_score, best_pair = score, (i, j)
            if best_pair is not None:
                i, j = best_pair
                return cand[i]["start"], cand[j]["end"], cand[i : j + 1]
        # Cross-lingual / dubbed fallback: trust an utterance only when it is as long as the cue and inside the window.
        near = [u for u in utts if u[0]["start"] >= lo and u[-1]["end"] <= hi and abs((u[-1]["end"] - u[0]["start"]) - (c1 - c0)) <= 0.6]
        best_u = min(near, key=lambda u: abs((u[0]["start"] + u[-1]["end"]) / 2.0 - (c0 + c1) / 2.0), default=None)
        return (best_u[0]["start"], best_u[-1]["end"], best_u) if best_u else None

    probe_shifts: list[float] = []
    for idx, c in enumerate(cues):
        c0, c1 = float(c["start"]), float(c["end"])
        m = _pick_span(c0, c1, _norm_tokens(str(c.get("text") or "")), c0 - max_shift_s, c1 + max_shift_s)
        if m and abs(m[0] - c0) <= max_shift_s and abs(m[1] - c1) <= max_shift_s:
            probe_shifts.append((m[0] - c0 + m[1] - c1) / 2.0)
    g_shift = statistics.median(probe_shifts) if len(probe_shifts) >= 3 else 0.0
    if abs(g_shift) < 0.08:
        g_shift = 0.0

    aligned: list[dict[str, Any]] = []
    s_shifts: list[float] = []
    e_shifts: list[float] = []
    for idx, c in enumerate(cues):
        c0, c1 = float(c["start"]), float(c["end"])
        s_c0, s_c1 = c0 + g_shift, c1 + g_shift
        # Bilingual / overlapping cues share speech on purpose: only sequential neighbours bound each other.
        nxt_c0 = next((float(n["start"]) + g_shift for n in cues[idx + 1:] if float(n["start"]) >= c1 - 0.05), None)
        floor = max((float(a["end"]) for p, a in zip(cues[:idx], aligned) if float(p["end"]) <= c0 + 0.05), default=0.0)
        lo = max(floor, s_c0 - 0.55)
        hi = min(s_c1 + 0.55, (s_c1 + nxt_c0) / 2.0 + 0.15) if nxt_c0 is not None else s_c1 + 0.55
        m = _pick_span(s_c0, s_c1, _norm_tokens(str(c.get("text") or "")), lo, hi)
        item = dict(c)
        if g_shift and s_c1 > floor + 0.08:
            item["start"], item["end"] = max(floor, round(s_c0, 4)), round(s_c1, 4)
        if m and abs(m[0] - c0) <= max_shift_s and abs(m[1] - c1) <= max_shift_s:
            ns = max(floor, round(m[0], 4))
            ne = round(m[1], 4)
            if ne > ns + 0.08:
                item["start"], item["end"], item["words"] = ns, ne, m[2]
                s_shifts.append(ns - c0)
                e_shifts.append(ne - c1)
        aligned.append(item)
    stats = {
        "requested": True, "applied": bool(s_shifts), "aligned_cues": len(s_shifts), "total_cues": len(cues),
        "global_shift_s": round(g_shift, 4),
        "median_start_shift_s": round(statistics.median(s_shifts), 4) if s_shifts else 0.0,
        "median_end_shift_s": round(statistics.median(e_shifts), 4) if e_shifts else 0.0,
    }
    return aligned, stats
