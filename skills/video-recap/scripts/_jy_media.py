"""Private media preparation for desktop JianYing drafts."""
from __future__ import annotations

import array
import copy
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from functools import lru_cache
from pathlib import Path

from _common import parse_fps, resolve_source, timeline_video_spans

_TEMPLATE_DIR = Path(__file__).resolve().parent.parent / "references" / "jianying"
_TEMPLATE_FILES = {
    "project": "empty_jy_project_info.json", "video": "empty_jy_material_video.json",
    "audio": "empty_yj_material_audio.json", "text": "empty_yj_material_text.json",
    "text_style": "empty_jy_text_styles.json", "segment": "empty_jy_segment.json",
    "meta": "empty_draft_meta_info.json", "meta_material": "empty_jy_meta_material_value.json",
}
_DRAFT_PATH_PLACEHOLDER = "##_draftpath_placeholder_0E685133-18CE-45ED-8CB8-2904A212EC80_##"


@lru_cache(maxsize=None)
def _read_template(name: str) -> dict:
    with open(_TEMPLATE_DIR / _TEMPLATE_FILES[name], encoding="utf-8") as fh:
        return json.load(fh)


def template(name: str) -> dict:
    return copy.deepcopy(_read_template(name))


def default_id() -> str:
    return str(uuid.uuid4()).upper()


def _md5(path: Path) -> str:
    d = hashlib.md5(usedforsecurity=False)
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            d.update(chunk)
    return d.hexdigest()


def _render_master(timeline, base_dir, work):
    # The renderer resolves paths relative to its input JSON. Rebase under our temporary parent.
    tl = copy.deepcopy(timeline)
    audio = tl.get("audio") or {}
    refs = {clip[k] for clip in tl["video"] for k in ("source", "audio_source") if clip.get(k)}
    for role in ("bgm", "sfx", "narration"):
        if audio.get(role):  # entries without a file are skipped on the tracks too
            audio[role] = [seg for seg in audio[role] if seg.get("file") or seg.get("source")]
            refs.update(seg.get("file") or seg["source"] for seg in audio[role])
    tl["sources"] = {ref: str(resolve_source(timeline, ref, base_dir).expanduser().resolve()) for ref in refs}
    src, wav = work / "mix.json", work / "master.wav"
    src.write_text(json.dumps(tl, ensure_ascii=False), encoding="utf-8")
    res = subprocess.run([sys.executable, str(Path(__file__).with_name("render.py")), str(src), "--audio-only", "--out", str(wav)],
                         stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, encoding="utf-8", errors="replace")
    if res.returncode:
        why = (res.stderr.strip().splitlines() or ["unknown error"])[-1]
        raise RuntimeError(f"master 混音失败（{why}）。请修正时间线，或用 --audio-mode editable 只导出分轨")
    return wav


def _master_track(content, ctx, wav):
    # Track mute preserves all native gains, keyframes and clip audio for later edits.
    for track in content["tracks"]:
        if track["type"] == "audio":
            track["attribute"] = 2
    mat = template("audio")
    mat.update(id=ctx.new_id(), name=wav.name, path=str(wav), duration=ctx.total_us)
    content["materials"]["audios"].append(mat)
    seg = ctx.base_seg(mat["id"], 0, ctx.total_us, 1.0, [])
    seg["source_timerange"] = dict(seg["target_timerange"])
    content["tracks"].append({"attribute": 0, "flag": 0, "id": ctx.new_id(), "is_default_name": False,
                              "name": "master", "segments": [seg], "type": "audio"})


def _has_alpha(src):
    fmt = subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "v:0",
                                   "-show_entries", "stream=pix_fmt", "-of", "csv=p=0", str(src)],
                                  encoding="utf-8", timeout=30).strip()
    return fmt.startswith(("yuva", "gbrap", "rgba", "bgra", "argb", "abgr", "ya", "ayuv"))


def _store(src, dst, premultiply, clone):
    if premultiply:
        subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-i", str(src), "-map", "0:v:0",
                        "-vf", "format=gbrap,premultiply=inplace=1,format=yuva444p10le",
                        "-c:v", "prores_ks", "-profile:v", "4", "-alpha_bits", "16", str(dst)], check=True)
    elif clone:
        # macOS cp -c uses clonefile where possible and falls back to copying across volumes.
        subprocess.run(["/bin/cp", "-c", str(src), str(dst)], check=True)
    else:
        shutil.copy2(src, dst)


def use_master(timeline, audio_mode):
    if audio_mode not in {"auto", "master", "editable"}:
        raise ValueError(f"Invalid audio mode: {audio_mode}")
    targets = {"target_lufs", "true_peak_dbtp"}.intersection(timeline.get("mix") or {})
    return audio_mode == "master" or (audio_mode == "auto" and bool(targets))


def prepare_media(content, meta, ctx, timeline, base_dir, folder, bundle):
    master = None
    if ctx.master:
        master = _render_master(timeline, base_dir, folder.parent).resolve()
        _master_track(content, ctx, master)
        ctx.notes.append("master 混音已启用，原轨已静音。修改声音时请关闭 master 并恢复所需原轨。")
    clone = not bundle and sys.platform == "darwin"
    if clone:
        ctx.notes.append("macOS 外链可能失效，改用草稿内独立克隆，卷不支持时复制。")
    seen, values, ts = {}, [], int(time.time() * 1000)
    for key in ("videos", "audios"):
        for mat in content["materials"][key]:
            src = Path(mat["path"]).resolve()
            kind, mtype = ("audio", "music") if key == "audios" else (
                ("image", "photo") if mat.get("type") == "photo" else ("video", "video"))
            convert = mat["id"] in ctx.alpha_overlays
            identity = (kind, src, convert)
            if identity in seen:
                mat["path"] = seen[identity]
                continue
            if not src.is_file():
                raise FileNotFoundError(src)
            premultiply = convert and _has_alpha(src)
            if bundle or clone or premultiply or src == master:
                dest = folder / "Resources" / "local" / kind / src.name
                dest.parent.mkdir(parents=True, exist_ok=True)
                idx = 1
                while dest.exists():
                    dest = dest.with_name(f"{src.stem}_{idx}{src.suffix}")
                    idx += 1
                _store(src, dest, premultiply, clone)
                if premultiply:
                    ctx.notes.append(f"已为直通 Alpha 叠层生成预乘副本 {src.name}")
                rel = dest.relative_to(folder).as_posix()
                target, entry = f"{_DRAFT_PATH_PLACEHOLDER}/{rel}", f"./{rel}"
                meta["draft_timeline_materials_size_"] += dest.stat().st_size
            else:
                dest, target, entry = src, str(src), str(src)
            mat["path"] = seen[identity] = target
            mv, dur = template("meta_material"), int(mat.get("duration") or 0)
            mv.update({"duration": dur, "height": int(mat.get("height") or 0), "id": default_id(), "md5": _md5(dest),
                       "metetype": mtype, "type": 0, "width": int(mat.get("width") or 0), "create_time": ts // 1000,
                       "extra_info": dest.name, "file_Path": entry, "import_time": ts // 1000, "import_time_ms": ts,
                       "item_source": 1, "roughcut_time_range": {"duration": dur, "start": 0}, "sub_time_range": {"duration": -1, "start": -1}})
            values.append(mv)
    next(g for g in meta["draft_materials"] if g["type"] == 0)["value"] = values


def _opening_pcm(path, rate):
    data = subprocess.check_output(["ffmpeg", "-v", "error", "-nostdin", "-i", str(path),
                                    "-map", "0:a:0", "-t", "30", "-ar", str(rate), "-ac", "1", "-f", "s16le", "-"])
    pcm = array.array("h", data)
    if sys.byteorder != "little":
        pcm.byteswap()
    return pcm


def _aac_alignment(master, movie, rate):
    # Compare two specific hypotheses at quarter rate. Silence and ambiguous periodic
    # signals cannot justify correcting priming. Never shift a draft on this evidence.
    hz, lag = rate // 4, 2112 // 4
    ref, out = _opening_pcm(master, hz), _opening_pcm(movie, hz)
    scores = []
    for pos in range(0, min(len(ref), len(out) - lag) - hz + 1, hz):
        x = ref[pos:pos + hz]
        energy = sum(v * v for v in x)
        if energy < hz * 100 ** 2:
            continue
        pair = []
        for shift in (0, lag):
            y = out[pos + shift:pos + shift + hz]
            pair.append(sum(a * b for a, b in zip(x, y)) / max(1, energy * sum(v * v for v in y)) ** 0.5)
        scores.append(pair)
    if len(scores) >= 3:
        if all(a > 0.90 for a, b in scores):
            return "ok"
        if all(b > 0.90 and a < 0.80 for a, b in scores):
            return "aac_delay"
    return "inconclusive"


def check_export(timeline, movie, master=None, repair_to=None):
    """Check native frame count and optionally isolate missing Apple AAC priming compensation."""
    streams = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries",
        "stream=codec_type,codec_name,sample_rate,avg_frame_rate,nb_frames,start_time", "-of", "json", str(movie)]))["streams"]
    video = next(s for s in streams if s["codec_type"] == "video")
    if not str(video.get("nb_frames")).isdigit() or video.get("avg_frame_rate") in (None, "0/0"):
        return {"status": "inconclusive"}
    fps = float(parse_fps(timeline["canvas"].get("fps")))
    expected = round(timeline_video_spans(timeline)[1] * fps)
    result = {"status": "ok", "frames": int(video.get("nb_frames", 0)), "expected_frames": expected}
    if result["frames"] != expected or abs(float(parse_fps(video["avg_frame_rate"])) - fps) > 0.001:
        return {**result, "status": "frame_mismatch"}
    if not master:
        return result
    audio = next((s for s in streams if s["codec_type"] == "audio"), {})
    rate = int(audio.get("sample_rate", 0))
    if (len(streams) != 2 or audio.get("codec_name") != "aac" or rate not in (44100, 48000)
            or any(float(s.get("start_time", -1)) != 0 for s in streams)):
        return {**result, "status": "inconclusive"}
    result["status"] = _aac_alignment(master, movie, rate)
    if result["status"] != "aac_delay" or not repair_to:
        return result
    if repair_to.suffix.lower() != ".mp4":
        raise ValueError("--repair-to requires a new .mp4 file")
    with tempfile.TemporaryDirectory(dir=repair_to.parent) as work:
        temp = Path(work) / "aligned.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-itsoffset", str(-2112 / rate),
                        "-i", str(movie), "-i", str(movie), "-map", "1:v:0", "-map", "0:a:0",
                        "-c", "copy", "-avoid_negative_ts", "disabled", "-use_editlist", "1", str(temp)], check=True)
        if check_export(timeline, temp, master)["status"] != "ok":
            return {**result, "status": "repair_failed"}
        os.link(temp, repair_to)  # Atomic publication without replacing any existing file.
    return {**result, "status": "repaired", "output": str(repair_to)}
