#!/usr/bin/env python3
"""Deterministic edit planner: analysis + intent -> non-destructive timeline.json."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from analyze import analyze
from common import UserError, cli, read_json, guard_output, write_atomic

ENGINE_ROOT = Path(__file__).resolve().parent.parent
INTENSITY = {"clean": dict(pause=0.8, zoom=1.0), "dynamic": dict(pause=0.45, zoom=1.08),
             "high": dict(pause=0.3, zoom=1.15)}
CONTENT = ["podcast", "interview", "educational", "technology", "product-demo", "documentary", "gaming", "vlog",
           "advertising", "music-video", "character-explainer"]
DEFAULT_PRESET = {"podcast": 5, "interview": 23, "educational": 18, "technology": 11, "product-demo": 11,
                  "documentary": 2, "gaming": 21, "vlog": 35, "advertising": 27, "music-video": 26,
                  "character-explainer": 43}


def subtract(spans: list[list[float]], holes: list[list[float]]) -> list[list[float]]:
    for x, y in holes:
        spans = [part for a, b in spans for part in ([a, min(b, x)], [max(a, y), b]) if part[1] - part[0] > 0.05]
    return spans


def plan(data: dict, content="podcast", intensity="dynamic", platform="instagram_reels", duration=None,
         keep=(), remove=(), hook=None, decisions=None, remove_fillers=False, preset=None, captions=None,
         caption_style=None, brand=None) -> dict:
    if intensity not in INTENSITY:
        raise UserError("intensity must be clean, dynamic or high")
    if content not in CONTENT:
        raise UserError(f"content type must be one of {', '.join(CONTENT)}")
    platforms = read_json(ENGINE_ROOT / "presets" / "platform.json")
    if platform not in platforms:
        raise UserError(f"platform must be one of {', '.join(k for k in platforms if k[0] != '_')}")
    level, total_src, src = INTENSITY[intensity], data["source"]["duration"], data["source"]["path"]
    decisions, notes = decisions or {}, []
    units = data["units"]
    keep_only = set(decisions.get("keep_only") or [])
    drop = set(decisions.get("drop") or [])
    if keep_only:
        units = [u for u in units if u["id"] in keep_only]
    units = [u for u in units if u["id"] not in drop]
    voiced = (data.get("speech") or {}).get("spans") or []
    ranges = []  # [start, end, score, unit id, locked]
    for u in units:
        inside = [[max(a, u["start"]), min(b, u["end"])] for a, b in voiced if b > u["start"] and a < u["end"]]
        parts = inside or [[u["start"], u["end"]]]
        merged: list = []
        for a, b in parts:  # cut pauses longer than the intensity allows, keep shorter ones
            if merged and a - merged[-1][1] < level["pause"]:
                merged[-1][1] = b
            else:
                merged.append([a, b])
        score = 1.0 + 1.5 * len(u["hooks"]) + sum(u["start"] <= t <= u["end"] for t in data.get("emphasis", []))
        score += 2.0 * (u["id"] == data["units"][0]["id"]) + 1.0 * (u["id"] == data["units"][-1]["id"])
        ranges += [[a, b, score, u["id"], False] for a, b in merged]
    holes = [list(map(float, r)) for r in remove]
    if remove_fillers:
        holes += [[f["start"], f["end"]] for f in data.get("fillers", []) if f["removable"]]
        if holes and (data.get("transcript") or {}).get("source", "").startswith("local"):
            notes.append("filler removal used estimated word times; listen to those cuts")
    out = []
    for r in ranges:
        out += [[a, b, r[2], r[3], r[4]] for a, b in subtract([[r[0], r[1]]], holes)]
    for a, b in keep:  # locked ranges survive everything
        a, b = float(a), float(b)
        out = [r for r in out if not (r[0] < b and r[1] > a)]
        out.append([a, b, 100.0, None, True])
    pad = 0.08
    out = sorted([[max(0, a - pad), min(total_src, b + pad), s, i, lock] for a, b, s, i, lock in out])
    fused: list = []
    for r in out:
        if fused and r[0] <= fused[-1][1] + 0.02:
            fused[-1][1] = max(fused[-1][1], r[1])
            fused[-1][2] = max(fused[-1][2], r[2])
            fused[-1][4] = fused[-1][4] or r[4]
        else:
            fused.append(list(r))
    if not fused:
        raise UserError("nothing left to edit after the requested removals")
    dropped, speed = [], 1.0
    length = lambda: sum(b - a for a, b, *_ in fused)
    if duration:
        duration = float(duration)
        if length() > duration * 1.06:  # best use of the target time: knapsack over 0.1 s steps
            free = [r for r in fused if not r[4]]
            room = int((duration * 1.06 - sum(r[1] - r[0] for r in fused if r[4])) * 10)
            best: list = [(0.0, ())] * (max(0, room) + 1)
            for i, r in enumerate(free):
                size = max(1, int((r[1] - r[0]) * 10 + 0.999))
                for cap_ in range(room, size - 1, -1):
                    value = best[cap_ - size][0] + (r[1] - r[0]) * r[2]
                    if value > best[cap_][0]:
                        best[cap_] = (value, best[cap_ - size][1] + (i,))
            chosen = set(best[-1][1])
            dropped = [[round(r[0], 2), round(r[1], 2)] for i, r in enumerate(free) if i not in chosen]
            fused = [r for r in fused if r[4] or any(r is free[i] for i in chosen)]
            if not fused:
                raise UserError("the target duration is shorter than any usable range")
        if length() > duration:
            speed = min(1.08, length() / duration)
            if length() / speed > duration + 0.05:
                last = fused[-1]
                last[1] -= (length() / speed - duration) * speed
                notes.append("trimmed the end to hit the exact duration; check the last words")
        elif length() < duration - 0.5:
            notes.append(f"only {length():.1f}s of usable material for a {duration:g}s target")
        if dropped:
            notes.append(f"dropped {len(dropped)} low-priority range(s) to fit; confirm no needed context was lost")
    clips = []
    for n, (a, b, _, unit, lock) in enumerate(fused):
        clip = {"src": src, "start": round(a, 3), "end": round(b, 3)}
        if speed > 1.001:
            clip["speed"] = round(speed, 4)
        if level["zoom"] > 1 and n % 2:
            clip["zoom"] = level["zoom"]
        if unit is not None:
            clip["unit"] = unit
        if lock:
            clip["locked"] = True
        clips.append(clip)
    hook_id = decisions.get("hook")
    if hook_id is not None and not hook:
        unit = next((u for u in data["units"] if u["id"] == hook_id), None)
        hook = [unit["start"], unit["end"]] if unit else None
    if hook:
        clips.insert(0, {"src": src, "start": round(float(hook[0]), 3), "end": round(float(hook[1]), 3), "teaser": True})
        notes.append("a teaser was moved to the front because a hook was requested; verify it does not mislead")
    target = platforms[platform]
    brand = brand or {}
    timeline = {"aspect": target["aspect"], "clips": clips, "audio": {"loudness_i": target["lufs"]},
                "plan": {"content": content, "intensity": intensity, "platform": platform,
                         "preset": preset or DEFAULT_PRESET[content], "caption_style": caption_style,
                         "brand": brand, "duration": round(sum((c["end"] - c["start"]) / c.get("speed", 1)
                                                              for c in clips), 2),
                         "dropped": dropped, "notes": notes}}
    if captions:
        timeline["captions"] = {src: str(captions)}
    return timeline


def parse_ranges(items) -> list[list[float]]:
    out = []
    for item in items or []:
        try:
            a, b = item.split("-")
            out.append([float(a), float(b)])
        except ValueError:
            raise UserError(f"range must look like 3.5-9, got {item!r}")
    return out


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source")
    p.add_argument("--out", type=Path, default=Path("timeline.json"))
    p.add_argument("--transcript")
    p.add_argument("--transcribe", action="store_true")
    p.add_argument("--language", default="fa")
    p.add_argument("--content", default="podcast", choices=CONTENT)
    p.add_argument("--intensity", default="dynamic", choices=INTENSITY)
    p.add_argument("--platform", default="instagram_reels")
    p.add_argument("--duration", type=float)
    p.add_argument("--keep", action="append", help="a-b seconds, always included")
    p.add_argument("--remove", action="append", help="a-b seconds, always removed")
    p.add_argument("--hook", help="a-b seconds to repeat as an opening teaser")
    p.add_argument("--decisions", type=Path, help="JSON reply to the analysis brief")
    p.add_argument("--remove-fillers", action="store_true")
    p.add_argument("--preset", type=int)
    p.add_argument("--caption-style", type=int)
    p.add_argument("--brand", type=Path, help="brand kit JSON")
    p.add_argument("--overwrite", action="store_true", help="deprecated compatibility flag; existing outputs are never replaced")
    a = p.parse_args()
    protected = [v for v in (a.source, a.transcript, a.decisions, a.brand) if v]
    guard_output(a.out, protected, a.overwrite)
    data = analyze(a.source, transcript=a.transcript, transcribe=a.transcribe, language=a.language)
    captions = a.transcript
    if not captions and data.get("transcript"):
        captions = a.out.with_suffix(".transcript.json")
        if captions.exists() and not a.overwrite:
            raise UserError(f"{captions} exists; pass it with --transcript, or add --overwrite after approval")
        write_atomic(captions, json.dumps({"segments": data["transcript"]["segments"]}, ensure_ascii=False), protected + [a.out], a.overwrite)
    timeline = plan(data, a.content, a.intensity, a.platform, a.duration, parse_ranges(a.keep), parse_ranges(a.remove),
                    parse_ranges([a.hook])[0] if a.hook else None, read_json(a.decisions) if a.decisions else None,
                    a.remove_fillers, a.preset, captions, a.caption_style, read_json(a.brand) if a.brand else None)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(a.out, json.dumps(timeline, indent=1, ensure_ascii=False), protected, a.overwrite)
    info = timeline["plan"]
    print(f"Wrote {a.out}: {len(timeline['clips'])} clips, {info['duration']}s, preset {info['preset']}")
    print("\n".join(info["notes"]))
    return 0


if __name__ == "__main__":
    cli(main)
