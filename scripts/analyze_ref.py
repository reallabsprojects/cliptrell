#!/usr/bin/env python3
"""Reverse-engineer local reference videos (and/or notes) into an edit_spec.json blueprint."""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import detect
from common import ASPECTS, UserError, cli, measure_loudness, probe, run, write_atomic, guard_output
from qa_check import make_sheet


def analyze(path: Path) -> dict:
    info = probe(path)
    dur = info["duration"]
    found = detect.cuts(path)
    changes = sorted(found["cuts"] + found["dissolves"])
    stats = run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-an", "-vf",
                 "fps=2,scale=160:-2,signalstats,metadata=print", "-f", "null", "-"]).stderr

    def mean(key):
        vals = [float(x) for x in re.findall(rf"signalstats\.{key}=([\d.]+)", stats)]
        return round(sum(vals) / len(vals), 1) if vals else None

    data = {
        "source_file": str(path), "duration_sec": dur, "width": info["width"], "height": info["height"],
        "fps": round(info["fps"], 3), "cut_times": found["cuts"], "dissolve_times": found["dissolves"],
        "avg_shot_sec": round(dur / (len(changes) + 1), 2),
        "cuts_per_min": round(len(changes) * 60 / dur, 1) if dur else 0,
        "first_cut_sec": changes[0] if changes else None, "cuts_in_first_3s": sum(t <= 3 for t in changes),
        "brightness_0_255": mean("YAVG"), "saturation_0_255": mean("SATAVG"),
        "loudness_lufs": None, "pause_share": None, "tempo_bpm": None, "cuts_on_beat_share": None,
    }
    if info["has_audio"]:
        loud = measure_loudness(path)
        if loud and loud["input_i"] > -65:
            data["loudness_lufs"] = loud["input_i"]
            spans, _ = detect.speech_spans(path, min_silence=0.3, pad=0.05)
            data["pause_share"] = round(max(0.0, 1 - sum(b - a for a, b in spans) / dur), 2)
            beat = detect.beats(path)
            if beat["method"] == "grid":
                data["tempo_bpm"] = beat["bpm"]
                if found["cuts"]:
                    on = sum(any(abs(c - b) <= 0.09 for b in beat["beats"]) for c in found["cuts"])
                    data["cuts_on_beat_share"] = round(on / len(found["cuts"]), 2)
    return data


def suggest(ref: dict) -> list[dict]:
    """Rule-of-thumb candidates. A starting point to confirm against the contact sheet, not a classifier."""
    portrait = ref["height"] > ref["width"]
    shot, pauses = ref["avg_shot_sec"], ref["pause_share"]
    talking = pauses is not None and 0.05 <= pauses <= 0.45 and ref["tempo_bpm"] is None
    out = []
    add = lambda sid, why: out.append({"style_id": sid, "why": why})
    if (ref["cuts_on_beat_share"] or 0) >= 0.6:
        add(15 if portrait else 3, "most cuts land on the music's beat")
    if portrait and talking and shot <= 3:
        add(1, "vertical, speech with pauses, fast changes")
        add(6, "same, if the reference shows large word captions")
    if portrait and talking and shot > 3:
        add(5, "vertical talking head with long shots")
        add(27, "same, if it reads as a creator ad")
    if not portrait and talking and shot >= 3:
        add(2, "landscape narration with unhurried shots")
    if not portrait and not talking:
        add(3 if shot < 6 else 20, "landscape, music-led")
    if (ref["saturation_0_255"] or 99) < 15:
        add(14, "almost monochrome")
    return out[:3]


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--ref", type=Path, nargs="+", default=[], help="local reference video(s)")
    p.add_argument("--notes", default="", help="what the user described")
    p.add_argument("--out", type=Path, default=Path("edit_spec.json"))
    p.add_argument("--style", type=int, help="default: first suggestion, else 1")
    p.add_argument("--input", default="raw/clip.mp4")
    p.add_argument("--output", default="out/rendered.mp4")
    p.add_argument("--sheets", type=Path, help="folder for contact sheets of the references")
    p.add_argument("--overwrite", action="store_true", help="deprecated compatibility flag; existing outputs are never replaced")
    a = p.parse_args()
    if not a.ref and not a.notes:
        raise UserError("give --ref files and/or --notes")
    guard_output(a.out, [*a.ref, a.input], a.overwrite)
    refs = []
    for n, path in enumerate(a.ref):
        data = analyze(path)
        if a.sheets:
            sheet = a.sheets / f"ref{n + 1}_{path.stem}.jpg"
            make_sheet(path, sheet, data["duration_sec"])
            data["contact_sheet"] = str(sheet)
        refs.append(data)
    ideas = suggest(refs[0]) if refs else []
    spec = {"style_id": a.style or (ideas[0]["style_id"] if ideas else 1), "input": a.input, "output": a.output,
            "timing": {}, "audio": {},
            "reference_blueprint": {
                "notes": a.notes, "references": refs, "style_candidates": ideas,
                # Not measurable by FFmpeg: fill these in after looking at the contact sheets.
                "observe": {"hook": None, "transitions": None, "typography_placement": None,
                            "color_mood": None, "sfx_music_cues": None}}}
    if refs:
        med = lambda xs: sorted(xs)[len(xs) // 2]
        ratio = refs[0]["width"] / refs[0]["height"]
        spec["aspect"] = min(ASPECTS, key=lambda k: abs(ASPECTS[k][0] / ASPECTS[k][1] - ratio))
        spec["timing"]["avg_shot_sec"] = max(0.6, min(10.0, med([r["avg_shot_sec"] for r in refs])))
        levels = [r["loudness_lufs"] for r in refs if r["loudness_lufs"] is not None]
        if levels:
            spec["audio"]["loudness_i"] = max(-18.0, min(-9.0, med(levels)))
    a.out.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(a.out, json.dumps(spec, indent=2, ensure_ascii=False), [*a.ref, a.input], a.overwrite)
    print(json.dumps(spec, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    cli(main)
