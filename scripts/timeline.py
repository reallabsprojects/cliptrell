#!/usr/bin/env python3
"""Cut-list editing: silence removal, trim/join, speed, punch-in, transitions, music, captions that follow the cuts."""
from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

import captions as cap
from common import UserError, atempo_chain, cli, probe, read_json, show, write_atomic, guard_output
from detect import speech_spans
from engine import Job, command, even, remap, render, unknown

XFADES = {"fade", "dissolve", "fadeblack", "fadewhite", "wipeleft", "wiperight", "slideleft",
          "slideright", "smoothleft", "smoothright", "circleopen", "zoomin"}
TOP_KEYS = {"aspect", "fit", "fps", "clips", "transition", "music", "music_mode", "captions", "subtitles_ass",
            "caption_preset", "caption_highlight", "caption_position", "fonts_dir", "audio", "lut", "fade",
            "letterbox", "reframe", "preview_seconds", "_comment", "plan", "sfx", "grade", "motion", "sound", "proxy",
            "encoder", "crf", "captions_external"}
CLIP_KEYS = {"src", "start", "end", "speed", "zoom", "focus_x", "fit", "_comment", "cut", "unit", "locked", "teaser"}


def speech_clips(path: str, min_silence=0.45, pad=0.1, threshold=None) -> tuple[list[dict], float, dict]:
    spans, meta = speech_spans(path, min_silence, pad, threshold)
    if not spans:
        raise UserError("no speech found; pass --threshold (for example -50) to set the level by hand")
    return [{"src": path, "start": a, "end": b} for a, b in spans], probe(path)["duration"], meta


def build(tl: dict, dry: bool = False) -> Job:
    unknown(tl, TOP_KEYS, "timeline setting")
    clips = tl.get("clips") or []
    if not clips:
        raise UserError("timeline has no clips")
    if len(clips) > 200:
        raise UserError("more than 200 clips; render the timeline in parts")
    for clip in clips:
        unknown(clip, CLIP_KEYS, "clip setting")
    spec = {k: v for k, v in tl.items() if k not in ("clips", "transition", "captions")}
    spec["input"] = clips[0]["src"]
    spec.setdefault("aspect", "source")
    meta = dict(id=0, name="Timeline", aspect="source", lufs=-14.0, params={}, crf=17)
    job = Job(spec, meta, dry)
    try:
        return assemble(job, tl, clips)
    except BaseException:
        if job.tmp:
            shutil.rmtree(job.tmp, ignore_errors=True)
        raise


def split_edit(job: Job, clips, infos, spans, durs) -> list[str]:
    """Audio for J cuts (next sound first) and L cuts (previous sound stays): boundaries move, sync does not."""
    offsets = [0.0]
    for i, clip in enumerate(clips[1:], 1):
        cut = clip.get("cut") or {}
        kind, size = str(cut.get("type", "")).upper(), float(cut.get("offset", 0.4)) if cut else 0.0
        if cut and kind not in ("J", "L"):
            raise UserError("cut.type must be J or L")
        if cut and (spans[i][2] != 1 or spans[i - 1][2] != 1):
            raise UserError("J/L cuts need speed 1 on both sides")
        move = -size if kind == "J" else size if kind == "L" else 0.0
        if move:  # stay inside the source files and inside half of each neighbour
            room = min(durs[i - 1], durs[i]) / 2
            move = max(-room, min(room, move))
            if move < 0:
                move = -min(-move, spans[i][0])
            else:
                move = min(move, infos[clips[i - 1]["src"]]["duration"] - spans[i - 1][1],
                           infos[clip["src"]]["duration"] - spans[i][0])
            if abs(move) < size - 0.01:
                job.warnings.append(f"clip {i + 1}: {kind} cut shortened to {abs(move):.2f}s (not enough source)")
        offsets.append(move)
    offsets.append(0.0)
    out = []
    for i, clip in enumerate(clips):
        start, end, speed = spans[i]
        a, b = start + offsets[i], end + offsets[i + 1]
        length = max(0.05, durs[i] - offsets[i] + offsets[i + 1])
        info = infos[clip["src"]]
        if not info["has_audio"]:
            out.append(job.g.chain([], f"anullsrc=r=48000:cl=stereo,atrim=0:{length:.5f}"))
            continue
        idx = job.g.add_input(clip["src"], "-ss", f"{max(0, a):.3f}", "-t", f"{b - a:.3f}")
        out.append(job.g.chain([f"{idx}:a"], f"asetpts=PTS-STARTPTS,{atempo_chain(speed)},aresample=48000,"
                               f"aformat=channel_layouts=stereo,apad,atrim=0:{length:.5f},afade=t=in:d=0.012,"
                               f"afade=t=out:st={max(0, length - 0.012):.5f}:d=0.012"))
    return out


def assemble(job: Job, tl: dict, clips: list[dict]) -> Job:
    job.open_main()
    infos = {c["src"]: job.info(c["src"], "clip") for c in clips}
    g = job.g
    videos, audios, durs, spans = [], [], [], []
    any_audio = any(i["has_audio"] for i in infos.values())
    split_cuts = any(c.get("cut") for c in clips[1:])
    for n, clip in enumerate(clips):
        info = infos[clip["src"]]
        start = float(clip.get("start", 0))
        end = min(float(clip.get("end") or info["duration"]), info["duration"])
        speed = float(clip.get("speed", 1))
        if start < 0 or end <= start or speed <= 0:
            raise UserError(f"bad clip #{n + 1}: {clip}")
        dur = (end - start) / speed
        dur = max(1, round(dur * job.fps)) / job.fps  # whole frames, so audio and video never drift
        idx = g.add_input(clip["src"], "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}")
        src = g.chain([f"{idx}:v"], f"setpts=(PTS-STARTPTS)/{speed:g}")
        fit = clip.get("fit") or tl.get("fit", "cover")
        xy = job.reframe(clip["src"], info, fx=clip.get("focus_x"), window=(start, end)) if fit == "cover" else None
        v = job.prep(src, info, fit=fit, xy=xy)
        z = float(clip.get("zoom", 1))
        if z > 1:
            v = g.chain([v], f"scale={even(job.w * z)}:{even(job.h * z)}:flags=lanczos,"
                             f"crop={job.w}:{job.h}:x='(iw-ow)*0.5':y='(ih-oh)*0.42',setsar=1")
        videos.append(g.chain([v], f"format=yuv420p,tpad=stop_mode=clone:stop_duration=1,trim=0:{dur:.5f},settb=AVTB"))
        durs.append(dur)
        spans.append((start, end, speed))
        if any_audio and not split_cuts:
            fmt = "aresample=48000,aformat=channel_layouts=stereo"
            if info["has_audio"]:
                audios.append(g.chain([f"{idx}:a"], f"asetpts=PTS-STARTPTS,{atempo_chain(speed)},{fmt},apad,"
                                      f"atrim=0:{dur:.5f},afade=t=in:d=0.012,afade=t=out:st={max(0, dur - 0.012):.5f}:d=0.012"))
            else:
                audios.append(g.chain([], f"anullsrc=r=48000:cl=stereo,atrim=0:{dur:.5f}"))

    tr = tl.get("transition") or {}
    kind = tr.get("type", "none")
    if split_cuts:
        if kind != "none":
            raise UserError("J/L cuts need hard picture cuts; remove the transition")
        audios = split_edit(job, clips, infos, spans, durs) if any_audio else []
    v, a = videos[0], audios[0] if audios else None
    starts, total = [0.0], durs[0]
    if kind == "none" or len(videos) == 1:
        if len(videos) > 1:
            if split_cuts:  # sound and picture boundaries differ: join separately
                v = g.chain(videos, f"concat=n={len(videos)}:v=1:a=0")
                a = g.chain(audios, f"concat=n={len(audios)}:v=0:a=1") if audios else None
            else:
                pads = [x for i in range(len(videos)) for x in ([videos[i], audios[i]] if audios else [videos[i]])]
                joined = g.chain(pads, f"concat=n={len(videos)}:v=1:a={1 if audios else 0}", 2 if audios else 1)
                v, a = joined if audios else (joined, None)
            for d in durs[1:]:
                starts.append(total)
                total += d
    else:
        if kind not in XFADES:
            raise UserError(f"unknown transition {kind}; use none or one of {', '.join(sorted(XFADES))}")
        td = min(float(tr.get("duration", 0.4)), min(durs) / 2)
        for i in range(1, len(videos)):
            v = g.chain([v, videos[i]], f"xfade=transition={kind}:duration={td:.4f}:offset={total - td:.4f}")
            if audios:
                a = g.chain([a, audios[i]], f"acrossfade=d={td:.4f}")
            starts.append(total - td)
            total += durs[i] - td
    job.duration = total

    captions = tl.get("captions")
    if captions:
        table = captions if isinstance(captions, dict) else {clips[0]["src"]: captions}
        if not isinstance(captions, dict) and len(infos) > 1:
            job.warnings.append(f"captions were applied to {clips[0]['src']} only; use {{source: file}} for more sources")
        merged = []
        for src, file in table.items():
            if job.dry and not Path(file).is_file():
                job.warnings.append(f"captions {file} not found; skipped in this dry run")
                continue
            def mapper(t, src=src):
                for clip, (a0, b0, speed), out in zip(clips, spans, starts):
                    if clip["src"] == src and a0 - 0.02 <= t <= b0 + 0.02:
                        return out + (min(max(t, a0), b0) - a0) / speed
                return None
            merged += remap(cap.load_segments(Path(file)), mapper)
        job.captions_default = sorted(merged, key=lambda s: s["start"])
        if merged:
            job.spec["captions"] = next(iter(table.values()))
    return job.finish(v, a)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("silence", help="write a jump-cut timeline from the speech parts")
    s.add_argument("--input", required=True)
    s.add_argument("--out", type=Path, default=Path("timeline.json"))
    s.add_argument("--threshold", type=float, help="dBFS; default adapts to the recording")
    s.add_argument("--min", type=float, default=0.45, help="shortest pause to cut, s")
    s.add_argument("--pad", type=float, default=0.1, help="air kept around speech, s")
    s.add_argument("--punch", type=float, default=1.0, help="zoom every other clip, e.g. 1.12")
    s.add_argument("--overwrite", action="store_true", help="deprecated compatibility flag; existing outputs are never replaced")
    r = sub.add_parser("render")
    r.add_argument("--timeline", type=Path, required=True)
    r.add_argument("--output", type=Path, required=True)
    r.add_argument("--dry-run", "--plan-only", action="store_true", dest="dry_run")
    r.add_argument("--overwrite", action="store_true", help="deprecated compatibility flag; existing outputs are never replaced")
    a = p.parse_args()
    if a.cmd == "silence":
        clips, total, meta = speech_clips(a.input, a.min, a.pad, a.threshold)
        if a.punch > 1:
            for clip in clips[1::2]:
                clip["zoom"] = a.punch
        if a.out.exists() and not a.overwrite:
            raise UserError(f"{a.out} exists; add --overwrite after approval")
        a.out.parent.mkdir(parents=True, exist_ok=True)
        write_atomic(a.out, json.dumps({"aspect": "source", "clips": clips}, indent=2, ensure_ascii=False), [a.input], a.overwrite)
        kept = sum(c["end"] - c["start"] for c in clips)
        print(f"Wrote {a.out}: {len(clips)} clips, keeps {kept:.1f}s of {total:.1f}s (removes {total - kept:.1f}s)")
        print("Detection:", json.dumps(meta))
        return 0
    job = build(read_json(a.timeline), a.dry_run)
    if a.dry_run:
        print("Command:", show(command(job, a.output)))
        print(f"Expected duration: {job.duration:.2f}s")
        if job.tmp:
            shutil.rmtree(job.tmp, ignore_errors=True)
        return 0
    guard_output(a.output, [a.timeline], a.overwrite)
    result = render(job, a.output, a.overwrite)
    print(json.dumps(dict(result=result, warnings=job.warnings), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    cli(main)
