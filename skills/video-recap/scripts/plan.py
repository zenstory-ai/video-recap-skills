#!/usr/bin/env python3
"""Long-form recap compiler: expands the agent-written `recap` section of timeline.json into clips, narration timing and subtitles.

Mechanical only: the agent writes every narration sentence, picks one source shot per clause and the source range of every
original-dialogue block; this tool measures, quantises and lays them out, and reports (never rewrites) what does not fit.

  plan.py voice timeline.json                       # recap narration -> audio.narration[] (then run tts.py --update-timeline)
  plan.py build timeline.json --probe media/probe.json [--report media/plan.json]
  plan.py qa timeline.json --out qa/ [--n 40]       # after build: sample sheets of narration clauses for the agent to judge
  plan.py script timeline.json                      # the whole script as text: narration and the dialogue of every original block
"""

from __future__ import annotations

import argparse
import math
import re
import sys
from pathlib import Path
from typing import Any, Callable, Sequence

from _audio import detect_subtitle_offset_hints, pcm_rms_20ms
from _common import (
    canvas_cover_aspect, cover_crop_filter, load_json, parse_focus, parse_fps, resolve_source, run_cmd, save_json,
    timeline_video_spans,
)

__all__ = ["align_cuts", "build_plan", "clause_durations", "clauses", "main", "orig_parts", "qa_samples", "quiet_point", "script_text", "sync_voice"]

_SPLIT = re.compile(r"[，,；;：:]")
_SILENCE_START = re.compile(r"silence_start:\s*(-?\d+(?:\.\d+)?)")
_SILENCE_END = re.compile(r"silence_end:\s*(-?\d+(?:\.\d+)?)")
_GAP, _KEEP, _HEAD, _TAIL, _TURN_TAIL = 1.2, 0.3, 0.14, 0.18, 0.34
_FAR = 45.0  # same-scene pictures a little outside the window are fine (frames.py --far); further away is likely another event
_MIN_SPEED = 0.90  # gentle tolerance only; avoid mechanical 0.75x slowdown on talking/blinking close-ups unless opted in
_OPT_IN_SLOW_SPEED = 0.75


def _units(text: str) -> int:
    return len(re.sub(r"[\s\W_]", "", text))


def clauses(text: str) -> list[str]:
    """Split a narration sentence at commas/semicolons/colons; short parts (<6 chars) merge forward with the next part (or backward if final)."""
    out: list[str] = []
    for part in (p.strip() for p in _SPLIT.split(text.strip().rstrip("。！？!?.…"))):
        if not part:
            continue
        if out and _units(out[-1]) < 6:
            out[-1] += "，" + part
        else:
            out.append(part)
    if len(out) > 1 and _units(out[-1]) < 6:
        tail = out.pop()
        out[-1] += "，" + tail
    return out or [text.strip()]


def _pauses(wav: Path) -> list[float]:
    res = run_cmd(["ffmpeg", "-hide_banner", "-i", str(wav), "-af", "silencedetect=n=-35dB:d=0.05", "-f", "null", "-"], timeout=120)
    mids: list[float] = []
    open_start: float | None = None
    for line in (res.stderr or "").splitlines():
        if m := _SILENCE_START.search(line):
            open_start = max(0.0, float(m.group(1)))
        elif (m := _SILENCE_END.search(line)) and open_start is not None:
            mids.append((open_start + max(open_start, float(m.group(1)))) / 2)
            open_start = None
    return mids


def clause_durations(parts: Sequence[str], total: float, pauses: Sequence[float]) -> list[float]:
    """Cut the measured sentence at the real pause nearest each clause's character-proportional boundary (else proportionally)."""
    weights = [max(1, _units(p)) for p in parts]
    edges = [0.0]
    for j, wgt in enumerate(weights[:-1]):
        share = (total - edges[-1]) * wgt / sum(weights[j:])
        expect, lim = edges[-1] + share, max(0.6, 0.45 * share)
        hi = total - 0.3 * (len(weights) - 1 - j)
        near = [(abs(m - expect), m) for m in pauses if edges[-1] + 0.3 < m < hi and abs(m - expect) <= lim]
        edges.append(min(near)[1] if near else expect)
    edges.append(total)
    return [round(b - a, 4) for a, b in zip(edges, edges[1:])]


def align_cuts(cuts: Sequence[float], x: float, y: float, t0: float, t1: float) -> tuple[float, float]:
    """Move block edges onto the nearest nearby source cut so no stray frames of the neighbouring shot slip in.

    Within 0.4s when it does not clip speech. A start within 0.12s (3 frames) and an end within 0.3s of a cut always move:
    a stray sliver of the next shot is more visible than trimming the padded tail of a subtitle cue."""
    nx = min((c for c in cuts if x < c <= x + 0.4 and (c <= t0 + 0.25 or c - x <= 0.12)), default=x)
    ny = max((c for c in cuts if y - 0.4 <= c < y and (c >= t1 - 0.25 or y - c <= 0.3)), default=y)
    return (nx, ny) if nx < ny else (x, y)


def quiet_point(media: str | Path, t: float, lo: float, hi: float) -> float:
    """The point in [lo, hi] nearest `t` whose 20 ms RMS is within the quietest fifth of that span (else `t`)."""
    if hi - lo < 0.06:
        return t
    rms = pcm_rms_20ms(media, lo, hi)
    if len(rms) < 3:
        return t
    thr = sorted(rms)[len(rms) // 5] * 1.2 + 1.0
    quiet = [max(0.0, lo) + (i + 0.5) * 0.02 for i, r in enumerate(rms) if r <= thr]
    return min(quiet, key=lambda q: abs(q - t)) if quiet else t


def orig_parts(item: dict[str, Any], segs: Sequence[dict[str, Any]], cuts: Sequence[float], fps: float,
               snap: Callable[[float, float, float], float] | None = None) -> list[dict[str, Any]]:
    """Split an original-dialogue block at pauses longer than 1.2s (keeping 0.3s either side), move each edge to a nearby quiet
    point (`snap`, never into the neighbouring line), align edges to cuts, floor to frames."""
    a, b = float(item["in"]), float(item["out"])
    inside = [s for s in segs if s["end"] > a and s["start"] < b]
    groups: list[list[dict[str, Any]]] = []
    for s in inside:
        if groups and s["start"] - groups[-1][-1]["end"] <= _GAP:
            groups[-1].append(s)
        else:
            groups.append([s])
    if not groups:
        groups = [[{"start": a, "end": b, "text": ""}]]
    parts = []
    for n, g in enumerate(groups):
        x = a if n == 0 else g[0]["start"] - _KEEP
        y = b if n == len(groups) - 1 else g[-1]["end"] + _KEEP
        if snap and g[0].get("text"):
            prev = max((s["end"] for s in segs if s["end"] <= g[0]["start"] and s is not g[0]), default=0.0)
            nxt = min((s["start"] for s in segs if s["start"] >= g[-1]["end"] and s is not g[-1]), default=y + 1.0)
            x = snap(x, max(prev + 0.05, x - 0.3), min(g[0]["start"] + 0.05, x + 0.3))
            y = snap(y, max(g[-1]["end"] - 0.05, y - 0.3), min(nxt - 0.05, y + 0.3))
        x, y = align_cuts(cuts, x, y, g[0]["start"], g[-1]["end"])
        frames = math.floor((y - x) * fps + 1e-6)
        if frames > 0:
            parts.append({"in": round(x, 4), "out": round(x + frames / fps, 4), "frames": frames, "segs": g})
    return parts


def sync_voice(tl: dict[str, Any]) -> int:
    """Mirror recap narration items into audio.narration[] (keeping measured file/duration when the text is unchanged)."""
    old = {str(n.get("id")): n for n in (tl.get("audio") or {}).get("narration") or []}
    gain = (tl.get("recap") or {}).get("narration_gain")  # 整体调旁白响度，与原声对齐
    new = []
    for it in (tl.get("recap") or {}).get("items") or []:
        if it.get("type") != "narr":
            continue
        prev = old.get(str(it["id"]), {})
        spoken = it.get("spoken_text") or it["text"]
        keep = prev.get("text") == it["text"] and (prev.get("spoken_text") or prev.get("text")) == spoken
        new.append({"id": it["id"], "text": it["text"], **({"spoken_text": it["spoken_text"]} if it.get("spoken_text") else {}),
                    **({"file": prev["file"], "duration": prev["duration"]} if keep and prev.get("file") and prev.get("duration") else {}),
                    **({"gain": float(gain)} if gain is not None else {})})
    tl.setdefault("audio", {})["narration"] = new
    return sum(1 for n in new if "file" not in n)


def _parse_shot(sh: Any) -> tuple[float, float, dict[str, Any]] | None:
    meta = sh if isinstance(sh, dict) else {}
    pair = (sh.get("range") if "range" in sh else (sh.get("in"), sh.get("out"))) if isinstance(sh, dict) else sh
    if not isinstance(pair, (list, tuple)) or len(pair) != 2:
        return None
    try:
        a, b = float(pair[0]), float(pair[1])
    except (TypeError, ValueError):
        return None
    return (a, b, meta) if math.isfinite(a) and math.isfinite(b) else None


def _shot_pair(sh: Any) -> tuple[float, float] | None:
    p = _parse_shot(sh)
    return (p[0], p[1]) if p is not None else None


def _item_span_bounds(it: dict[str, Any]) -> tuple[float, float] | None:
    win = it.get("window")
    if isinstance(win, (list, tuple)) and len(win) == 2:
        return float(win[0]), float(win[1])
    if it.get("type") == "orig" and it.get("in") is not None and it.get("out") is not None:
        return float(it["in"]), float(it["out"])
    pairs = [p for s in (it.get("shots") or ()) if (p := _shot_pair(s))]
    return (pairs[0][0], pairs[-1][1]) if pairs else None


def _tail_pause(it: dict[str, Any], nxt: dict[str, Any] | None) -> float:
    if it.get("pause") is not None:
        return max(0.0, float(it["pause"]))
    if nxt is None or nxt.get("type") != "narr":
        return _TAIL
    if it.get("beat") in {"turn", "scene"} or it.get("turn") or (it.get("seg") == "hook" and nxt.get("seg") != "hook") or it.get("source") != nxt.get("source"):
        return _TURN_TAIL
    b0, b1 = _item_span_bounds(it), _item_span_bounds(nxt)
    return _TURN_TAIL if (b0 and b1 and (b1[0] - b0[1] >= 60.0 or b1[0] < b0[1] - 1.0)) else _TAIL


def _clause_min_speed(it: dict[str, Any], sh_meta: dict[str, Any]) -> tuple[float, bool]:
    raw_min = sh_meta.get("min_speed") if "min_speed" in sh_meta else it.get("min_speed")
    if raw_min is not None:
        spd = max(0.5, min(1.0, float(raw_min)))
        return spd, spd < _MIN_SPEED
    raw_slow = sh_meta["slow"] if "slow" in sh_meta else it.get("slow")
    return (_OPT_IN_SLOW_SPEED, True) if raw_slow is True else ((1.0, False) if raw_slow is False else (_MIN_SPEED, False))


def _crop(it: dict[str, Any], recap: dict[str, Any], sh_meta: dict[str, Any] | None = None) -> dict[str, Any]:
    crop = (sh_meta or {}).get("crop") or it.get("crop") or recap.get("crop")  # per-shot / per-item crop overrides recap.crop
    return {"crop": crop} if crop else {}


def _focus(it: dict[str, Any], recap: dict[str, Any], sh_meta: dict[str, Any] | None = None,
           idx: int | None = None, *, err_ctx: str = "", errors: list[str] | None = None) -> dict[str, Any]:
    focuses = it.get("focuses")
    per_idx = focuses[idx] if isinstance(focuses, (list, tuple)) and idx is not None and idx < len(focuses) else None
    raw = (sh_meta or {}).get("focus") if (sh_meta or {}).get("focus") is not None else (per_idx if per_idx is not None else (it.get("focus") if it.get("focus") is not None else recap.get("focus")))
    if raw is None:
        return {}
    if (parsed := parse_focus(raw)) is None:
        if errors is not None:
            errors.append(f"{err_ctx}: invalid focus {raw!r}; expected [cx, cy] in [0, 1]")
        return {}
    return {"focus": [round(parsed[0], 4), round(parsed[1], 4)]}


def _overlap(p: dict[str, Any], q: dict[str, Any]) -> float:
    return min(p["out"], q["out"]) - max(p["in"], q["in"]) if p["source"] == q["source"] else 0.0


def build_plan(tl: dict[str, Any], base: Path, cuts: dict[str, list[float]]) -> dict[str, Any]:
    recap = tl.get("recap") or {}
    fps_f = parse_fps((tl.get("canvas") or {}).get("fps"))
    fps = float(fps_f)
    narr = {str(n["id"]): n for n in (tl.get("audio") or {}).get("narration") or []}
    trans = {k: load_json(base / v).get("segments") or [] for k, v in (recap.get("transcripts") or {}).items()}
    order = list((tl.get("sources") or {}).keys())
    video, subs, errors, warnings, frames = [], [], [], [], 0
    orig_blocks: dict[str, list[tuple[str, list[dict[str, Any]]]]] = {}
    items = recap.get("items") or []
    end_fade_s = float(tl.get("end_fade_s") or 0.0)
    for idx, it in enumerate(items):
        nxt_item = items[idx + 1] if idx + 1 < len(items) else None
        iid, src = str(it.get("id")), it.get("source")
        if src not in order:
            errors.append(f"{iid}: source {src!r} is not in sources")
            continue
        t0 = frames / fps
        if it.get("type") == "narr":
            n = narr.get(iid)
            if not n or not n.get("file") or not n.get("duration"):
                errors.append(f"{iid}: no measured narration; run plan.py voice then tts.py --update-timeline")
                continue
            if n.get("text") != it.get("text") or (n.get("spoken_text") or n.get("text")) != (it.get("spoken_text") or it.get("text")):
                errors.append(f"{iid}: narration text out of sync with audio.narration; re-run plan.py voice then tts.py --update-timeline")
                continue
            wav = resolve_source(tl, str(n["file"]), base)
            if not wav.is_file():
                errors.append(f"{iid}: narration audio file not found: {wav}")
                continue
            parts, shots = clauses(it["text"]), it.get("shots") or []
            if not isinstance(shots, (list, tuple)) or len(shots) != len(parts):
                errors.append(f"{iid}: {len(parts)} clauses {parts} need {len(parts)} shots, got {len(shots) if isinstance(shots, (list, tuple)) else type(shots).__name__}")
                continue
            durs = clause_durations(parts, float(n["duration"]), _pauses(wav))
            tail = _tail_pause(it, nxt_item)
            if nxt_item is None and end_fade_s > 0 and it.get("pause") is None and (last_pair := _shot_pair(shots[-1])):
                spare = (last_pair[1] - last_pair[0]) - durs[-1] - (_HEAD if len(parts) == 1 else 0.0)
                tail = max(tail, min(end_fade_s, spare))
            n["at"] = round(t0 + _HEAD, 4)
            spoken = n["at"]
            for j, (part, sh, d) in enumerate(zip(parts, shots, durs)):
                parsed = _parse_shot(sh)
                if parsed is None:
                    errors.append(f"{iid} clause {j} 「{part}」 has invalid shot {sh!r}; expected [in, out]")
                    continue
                a, b, sh_meta = parsed
                min_spd, slow_opt_in = _clause_min_speed(it, sh_meta)
                k = max(1, round((d + (_HEAD if j == 0 else 0) + (tail if j == len(parts) - 1 else 0)) * fps))
                need = k / fps
                if a < 0:
                    errors.append(f"{iid} clause {j} 「{part}」 shot [{a}, {b}] has negative start")
                    continue
                if b - a < min_spd * need - 1e-3:
                    errors.append(f"{iid} clause {j} 「{part}」 needs {need:.2f}s of picture (at least {min_spd * need:.2f}s at {min_spd:.2f}x), shot [{a}, {b}] has {b - a:.2f}s; pick a longer shot")
                    continue
                span = min(need, b - a)
                x = max(0.0, min(max(a, (a + b) / 2 - span / 2), b - span))
                cross = [c for c in cuts.get(src, []) if x + 0.04 < c < x + span - 0.04]
                if cross:
                    errors.append(f"{iid} clause {j} 「{part}」 picture [{x:.2f}, {x + span:.2f}] crosses a source cut at {cross[0]:.2f}; pick a range inside one shot")
                    continue
                clip = {"id": f"{iid}c{j}", "source": src, "in": round(x, 4), "out": round(x + span, 4), "audio": "mute",
                        **_crop(it, recap, sh_meta), **_focus(it, recap, sh_meta, j, err_ctx=f"{iid} clause {j}", errors=errors)}
                if span < need - 1e-3:  # slowed: timeline length stays `need`
                    spd = round((clip["out"] - clip["in"]) / need, 6)
                    clip["speed"] = spd
                    if spd < 0.95 and not slow_opt_in:
                        warnings.append(f"{iid} clause {j}: picture slowed to {spd:.2f}x; verify it is not a talking or blinking close-up")
                video.append(clip)
                subs.append({"start": round(spoken, 4), "end": round(spoken + d, 4), "text": part, "style": "narration"})
                spoken += d
                frames += k
        elif it.get("type") == "orig":
            try:
                oi, oo = float(it["in"]), float(it["out"])
            except (KeyError, TypeError, ValueError):
                errors.append(f"{iid}: original block needs numeric 'in' and 'out'")
                continue
            if not (math.isfinite(oi) and math.isfinite(oo)) or oi < 0 or oo <= oi:
                errors.append(f"{iid}: original block needs out > in >= 0, got [{oi}, {oo}]")
                continue
            media = resolve_source(tl, src, base)
            snap = (lambda t, lo, hi, m=media: quiet_point(m, t, lo, hi)) if media.is_file() else None
            parts = orig_parts(it, trans.get(src, []), cuts.get(src, []), fps, snap)
            if not parts:
                errors.append(f"{iid}: original block [{oi}, {oo}] produced 0 frames")
                continue
            if sum(p["frames"] for p in parts) / fps > 30:
                warnings.append(f"{iid}: original block runs {sum(p['frames'] for p in parts) / fps:.0f}s after trimming pauses; keep the key exchange")
            orig_blocks.setdefault(src, []).append((iid, parts))
            focus_d = _focus(it, recap, err_ctx=iid, errors=errors)
            for p_i, p in enumerate(parts):
                start = frames / fps
                video.append({"id": f"{iid}p{p_i}", "source": src, "in": p["in"], "out": p["out"], "audio": "keep",
                              "keep_windows": [[s["start"], s["end"]] for s in p["segs"] if s.get("text")], **_crop(it, recap), **focus_d})
                for s in p["segs"]:
                    s0, s1 = max(s["start"], p["in"]), min(s["end"], p["out"] - 0.05)
                    if s.get("text") and s1 > s0:
                        subs.append({"start": round(start + s0 - p["in"], 4), "end": round(start + s1 - p["in"], 4), "text": s["text"], "style": "dialogue"})
                frames += p["frames"]
        else:
            errors.append(f"{iid}: type must be narr or orig")
    cur = None  # soft structure hints: never block, never rewrite
    for i, it in enumerate(items):
        if it.get("type") == "narr" and not 8 <= _units(str(it.get("text") or "")) <= 40:
            warnings.append(f"{it.get('id')}: narration has {_units(str(it.get('text') or ''))} characters; keep one event per sentence (about 8–40)")
        win = it.get("window") if it.get("type") == "narr" else None
        if win:
            w0, w1 = float(win[0]), float(win[1])
            shots_raw = it.get("shots") if isinstance(it.get("shots"), (list, tuple)) else ()
            out = [j for j, sh in enumerate(shots_raw) if (p := _shot_pair(sh)) and (p[0] < w0 - _FAR or p[1] > w1 + _FAR)]
            if out:
                warnings.append(f"{it.get('id')}: clause shots {out} lie over {_FAR:.0f}s outside its window [{w0}, {w1}]; pick near the time it tells")
            nxt = items[i + 1] if i + 1 < len(items) else {}
            if nxt.get("type") == "orig" and nxt.get("source") == it.get("source") and nxt.get("in") is not None:
                try:
                    nxt_in = float(nxt["in"])
                except (TypeError, ValueError):
                    nxt_in = None
                if nxt_in is not None and w1 > nxt_in + 0.5:
                    warnings.append(f"{it.get('id')}: window [{w0}, {w1}] runs into {nxt.get('id')} [{nxt['in']}, {nxt.get('out')}] right after it; lead in without telling what it says")
        if it.get("seg") == "hook" or it.get("source") not in order:
            continue
        shots_raw = it.get("shots") if isinstance(it.get("shots"), (list, tuple)) else ()
        first_shot = _shot_pair(shots_raw[0]) if shots_raw else None
        t_val = win[0] if win else (it.get("in") if it.get("in") is not None else (first_shot[0] if first_shot else 0.0))
        try:
            key = (order.index(it["source"]), float(t_val))
        except (TypeError, ValueError):
            continue
        if cur and key < cur:
            warnings.append(f"{it.get('id')}: goes back in source time (source order / time {key} < {cur})")
        cur = max(cur, key) if cur else key
    origs = [it for it in items if it.get("type") == "orig" and _shot_pair([it.get("in"), it.get("out")])]
    for i, p in enumerate(origs):
        for q in origs[i + 1:]:
            if p.get("source") == q.get("source") and min(float(p["out"]), float(q["out"])) - max(float(p["in"]), float(q["in"])) > 0.2:
                why = " (the hook reuses a body original)" if "hook" in (p.get("seg"), q.get("seg")) else ""
                warnings.append(f"{p.get('id')} and {q.get('id')} play overlapping original audio{why}")
    for src_k, blocks in orig_blocks.items():
        warnings.extend(detect_subtitle_offset_hints(resolve_source(tl, src_k, base), blocks, trans.get(src_k, []), src_k))
    for i in range(1, len(video)):
        prev_c, cur_c = video[i - 1], video[i]
        src_cuts = cuts.get(cur_c["source"]) or ()
        if prev_c["source"] == cur_c["source"] and src_cuts and 0.0 <= cur_c["in"] - prev_c["out"] <= 10.0:
            if not any(prev_c["out"] + 0.04 < c < cur_c["in"] - 0.04 for c in src_cuts):
                if cur_c.get("focus") != prev_c.get("focus") or cur_c.get("crop") != prev_c.get("crop"):
                    warnings.append(f"{cur_c['id']}: same-shot jump cut after {prev_c['id']} changes focus/crop; align framing to avoid horizontal jump")
    for i, p in enumerate(video):
        for q in video[i + 1:]:
            if p["audio"] == q["audio"] == "keep":  # original vs original is reported per block above
                continue
            if _overlap(p, q) > 0.2:
                warnings.append(f"{p['id']} and {q['id']} reuse the same source picture ({_overlap(p, q):.1f}s)")
    return {"video": video, "subtitles": subs, "errors": errors, "warnings": warnings, "duration_s": round(frames / fps, 3)}


def _qa_vf(clip: dict[str, Any], cover_aspect: float | None, *, box: int = 0) -> str:
    crop = clip.get("crop")
    parts = [f"crop={int(crop['w'])}:{int(crop['h'])}:{int(crop['x'])}:{int(crop['y'])}"] if crop else []
    if cover_aspect is not None:
        parts.append(cover_crop_filter(cover_aspect, clip.get("focus")))
    if box > 0:
        parts.append(f"scale={box}:{box}:force_original_aspect_ratio=decrease,pad={box}:{box}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1")
    else:
        parts.append("scale=256:-2")
    return ",".join(parts)


def _edge_qa_sheet(tl: dict[str, Any], base: Path, spans: Sequence[dict[str, Any]], t_start: float, t_end: float,
                   out_img: Path, cover_aspect: float | None) -> None:
    if t_end <= t_start or not spans:
        return
    ins, fcs = [], []
    for i in range(6):
        tl_t = t_start + (t_end - t_start) * (i + 0.5) / 6.0
        sp = next((s for s in spans if s["timeline_start"] <= tl_t <= s["timeline_end"]), spans[-1])
        src_t = min(max(0.0, sp["out"] - 0.04), max(0.0, sp["in"] + (tl_t - sp["timeline_start"]) * sp["speed"]))
        ins.extend(["-ss", f"{src_t:.3f}", "-i", str(resolve_source(tl, sp["source"], base))])
        fcs.append(f"[{i}:v]{_qa_vf(sp['clip'], cover_aspect, box=256)}[e{i}]")
    run_cmd(["ffmpeg", "-y", "-v", "error", *ins, "-filter_complex",
             ";".join([*fcs, "".join(f"[e{i}]" for i in range(6)) + "concat=n=6:v=1:a=0,tile=3x2:padding=2:color=black"]),
             "-frames:v", "1", str(out_img)], check=True)


def qa_samples(tl: dict[str, Any], base: Path, out_dir: Path, n: int = 40) -> list[dict[str, Any]]:
    """Evenly sample `n` body narration clauses from the built timeline plus head/tail 3s sheets (with cover+focus crops)."""
    items = {str(it.get("id")): it for it in (tl.get("recap") or {}).get("items") or []}
    spans, total_dur = timeline_video_spans(tl)
    cover_aspect = canvas_cover_aspect(tl)
    pool = [s for s in spans if s["clip"].get("audio") == "mute" and "c" in str(s["id"])
            and items.get(str(s["id"]).rsplit("c", 1)[0], {}).get("seg") != "hook"]
    pick = pool if len(pool) <= n else [pool[int(i * len(pool) / n)] for i in range(n)]
    out_dir.mkdir(parents=True, exist_ok=True)
    meta: list[dict[str, Any]] = []
    for k, sp in enumerate(pick):
        nid, j = str(sp["id"]).rsplit("c", 1)
        vf = _qa_vf(sp["clip"], cover_aspect)
        ins: list[str] = []
        for t in (sp["in"] + 0.1, (sp["in"] + sp["out"]) / 2, sp["out"] - 0.1):
            ins += ["-ss", f"{max(0.0, t):.3f}", "-i", str(resolve_source(tl, sp["source"], base))]
        run_cmd(["ffmpeg", "-y", "-v", "error", *ins, "-filter_complex", ";".join(f"[{i}:v]{vf}[f{i}]" for i in range(3)) + ";[f0][f1][f2]hstack=3",
                 "-frames:v", "1", str(out_dir / f"row_{k:02d}.jpg")], check=True)
        text = str(items.get(nid, {}).get("text") or "")
        parts = clauses(text)
        row_meta: dict[str, Any] = {"k": k, "sheet": f"sample_{k // 10}.jpg", "row": k % 10, "at": round(sp["timeline_start"], 1),
                                    "id": sp["id"], "clause": parts[int(j)] if int(j) < len(parts) else "", "sentence": text}
        if abs(float(sp.get("speed", 1.0)) - 1.0) > 1e-4:
            row_meta["speed"] = round(float(sp["speed"]), 3)
        if sp["clip"].get("focus") is not None:
            row_meta["focus"] = sp["clip"]["focus"]
        meta.append(row_meta)
    for g in range(0, len(pick), 10):
        rows = sum((["-i", str(out_dir / f"row_{k:02d}.jpg")] for k in range(g, min(g + 10, len(pick)))), [])
        m = len(rows) // 2
        run_cmd(["ffmpeg", "-y", "-v", "error", *rows, *(["-filter_complex", f"vstack={m}"] if m > 1 else []),
                 "-frames:v", "1", str(out_dir / f"sample_{g // 10}.jpg")], check=True)
    _edge_qa_sheet(tl, base, spans, 0.0, min(3.0, total_dur), out_dir / "head_3s.jpg", cover_aspect)
    _edge_qa_sheet(tl, base, spans, max(0.0, total_dur - 3.0), total_dur, out_dir / "tail_3s.jpg", cover_aspect)
    save_json(out_dir / "sample.json", meta)
    return meta


def script_text(tl: dict[str, Any], base: Path) -> str:
    """Narration and original blocks in play order, each block with its transcript lines, for the agent to read through."""
    recap = tl["recap"]
    trans = {k: load_json(base / v).get("segments") or [] for k, v in (recap.get("transcripts") or {}).items()}
    out = []
    for it in recap["items"]:
        tag = "[hook] " if it.get("seg") == "hook" else ""
        if it.get("type") != "orig":
            out.append(f"{it.get('id', '')} {tag}N: {it.get('text', '')}")
            continue
        a, b = float(it["in"]), float(it["out"])
        said = [(f"{s['speaker']}: " if s.get("speaker") else "") + str(s.get("text", "")).strip()
                for s in trans.get(it["source"], []) if float(s["end"]) > a + 0.05 and float(s["start"]) < b - 0.05]
        out.append(f"{it.get('id', '')} {tag}O {it['source']} {a:.1f}-{b:.1f}: " + " / ".join(said))
    return "\n".join(out) + "\n"


def _match_probe_row(rows: Sequence[dict[str, Any]], want: Path, roots: Sequence[Path]) -> dict[str, Any] | None:
    for root in roots:
        for r in rows:
            raw = str(r.get("path") or "")
            if raw:
                p = Path(raw)
                if (p.resolve() if p.is_absolute() else (root / p).resolve()) == want:
                    return r
    by_name = [r for r in rows if r.get("path") and Path(str(r["path"])).name == want.name]
    return by_name[0] if len(by_name) == 1 else None


def _cuts_by_source(tl: dict[str, Any], base: Path, probe: str | None) -> tuple[dict[str, list[float]], list[str], list[str]]:
    if not probe:
        return {}, [], []
    rows, probe_dir = load_json(probe).get("sources") or [], Path(probe).resolve().parent
    roots, used = (base, probe_dir, probe_dir.parent, Path.cwd()), {it.get("source") for it in (tl.get("recap") or {}).get("items") or []}
    cuts, errors, warnings = {}, [], []
    for k in tl.get("sources") or {}:
        row = _match_probe_row(rows, resolve_source(tl, k, base).resolve(), roots)
        cuts[k] = [float(c) for c in row["cuts"]] if row and isinstance(row.get("cuts"), list) else []
        if k in used and row is None:
            warnings.append(f"{k}: no entry in {probe}; cut checks skipped for this source")
        elif k in used and (not isinstance(row.get("cuts"), list)):
            errors.append(f"{k}: {probe} has no 'cuts'; re-run probe.py --scenes")
    return cuts, errors, warnings


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Expand the agent's recap section of timeline.json into clips, narration timing and subtitles.")
    ap.add_argument("command", choices=["voice", "build", "qa", "script"])
    ap.add_argument("timeline")
    ap.add_argument("--probe", help="probe.json from probe.py --scenes (cuts for edge alignment).")
    ap.add_argument("--report", help="Write errors/warnings JSON here.")
    ap.add_argument("--out", default="qa", help="qa: output directory for sample sheets and sample.json.")
    ap.add_argument("--n", type=int, default=40, help="qa: number of narration clauses to sample.")
    args = ap.parse_args(argv)
    tl, base = load_json(args.timeline), Path(args.timeline).resolve().parent
    if not (tl.get("recap") or {}).get("items"):
        sys.stderr.write("timeline.json has no recap.items\n")
        return 2
    if args.command == "script":
        sys.stdout.write(script_text(tl, base))
        return 0
    if args.command == "qa":
        if not tl.get("video"):
            sys.stderr.write("timeline.json has no video; run plan.py build first\n")
            return 2
        meta = qa_samples(tl, base, Path(args.out), max(1, args.n))
        sys.stdout.write(f"{len(meta)} samples -> {args.out}/sample_*.jpg, {args.out}/head_3s.jpg, {args.out}/tail_3s.jpg, {args.out}/sample.json\n")
        return 0
    if args.command == "voice":
        todo = sync_voice(tl)
        save_json(args.timeline, tl)
        sys.stdout.write(f"narration: {len(tl['audio']['narration'])} lines, {todo} need tts.py\n")
        return 0
    cuts, probe_errors, probe_warnings = _cuts_by_source(tl, base, args.probe)
    res = build_plan(tl, base, cuts)
    res["errors"] = [*probe_errors, *res["errors"]]
    res["warnings"] = [*probe_warnings, *res["warnings"]]
    if args.report:
        save_json(args.report, {k: res[k] for k in ("errors", "warnings", "duration_s")})
    for msg in res["errors"]:
        sys.stdout.write(f"ERROR {msg}\n")
    for msg in res["warnings"]:
        sys.stdout.write(f"HINT {msg}\n")
    if res["errors"]:
        sys.stdout.write(f"{len(res['errors'])} errors, timeline not changed\n")
        return 3
    tl["video"], tl["subtitles"] = res["video"], res["subtitles"]
    save_json(args.timeline, tl)
    sys.stdout.write(f"{len(res['video'])} clips, {len(res['subtitles'])} cues, {res['duration_s'] / 60:.1f} min, {len(res['warnings'])} hints\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
