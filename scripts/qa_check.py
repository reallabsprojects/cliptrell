#!/usr/bin/env python3
"""QA gate: decode errors, geometry, duration, loudness/true peak, black frames, contact sheet.

Exit code 0 = pass, 2 = issues to report, 1 = could not run.
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from common import ASPECTS, UserError, cli, measure_loudness, probe, run, render_atomic


def make_sheet(video: Path, sheet: Path, duration: float, cols: int = 4, rows: int = 3) -> None:
    """Frames spread evenly over the whole video."""
    cells = cols * rows
    rate = cells / max(duration, 0.1)
    sheet.parent.mkdir(parents=True, exist_ok=True)
    render_atomic(["ffmpeg", "-v", "error", "-y", "-i", str(video), "-vf",
                f"fps={rate:.6f}:round=up,scale=360:-2,tile={cols}x{rows}:padding=4:color=0x222222",
                "-frames:v", "1", "-update", "1", str(sheet)], sheet, False, [video])


def flash_rate(path: Path) -> int:
    """Most large brightness flashes (rise and fall) inside any one second (WCAG limit: 3)."""
    log = run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-an", "-vf",
               "scale=64:36,signalstats,metadata=print:key=lavfi.signalstats.YAVG", "-f", "null", "-"]).stderr
    pairs = re.findall(r"pts_time:([\d.]+)[^\n]*\n[^\n]*YAVG=([\d.]+)", log)
    edges, last, direction = [], None, 0
    for t, y in pairs:
        y = float(y)
        if last is not None and abs(y - last) > 20:
            sign = 1 if y > last else -1
            if sign != direction:
                edges.append(float(t))
                direction = sign
        last = y
    worst = 0
    for i, t in enumerate(edges):
        worst = max(worst, sum(1 for u in edges[i:] if u - t < 1.0))
    return worst // 2


def cuts_inside_speech(timeline: dict) -> list[str]:
    """Clip in/out points that fall in the middle of a spoken span of their source."""
    import detect
    found, spans = [], {}
    for n, clip in enumerate(timeline.get("clips", []), 1):
        src = clip["src"]
        if src not in spans:
            spans[src] = detect.speech_spans(src, min_silence=0.15, pad=0.0)[0] if probe(src)["has_audio"] else []
        total = probe(src)["duration"]
        for edge, t in (("start", float(clip.get("start", 0))), ("end", float(clip.get("end") or total))):
            if 0.05 < t < total - 0.05 and any(a + 0.06 < t < b - 0.06 for a, b in spans[src]):
                found.append(f"clip {n} {edge} at {t:.2f}s cuts into speech")
    return found


def check(path: Path, aspect=None, loudness=-14.0, duration=None, tolerance=0.5) -> dict:
    info = probe(path)
    issues: list[str] = []
    errors = run(["ffmpeg", "-v", "error", "-i", str(path), "-f", "null", "-"]).stderr.strip()
    if errors:
        issues.append("decode errors: " + errors.splitlines()[0])
    if not info["has_video"]:
        issues.append("no video stream")
    else:
        if aspect:
            aw, ah = ASPECTS[aspect]
            if abs(info["width"] / info["height"] - aw / ah) > 0.01:
                issues.append(f"wrong aspect: {info['width']}x{info['height']}, expected {aspect}")
        if abs(info["sar"] - 1) > 0.001:
            issues.append("non-square pixels")
        if info["pix_fmt"] != "yuv420p":
            issues.append(f"pix_fmt {info['pix_fmt']} may not play everywhere")
        black = re.findall(r"black_start:([\d.]+) black_end:([\d.]+)", run(
            ["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-an", "-vf",
             "blackdetect=d=0.7:pix_th=0.08", "-f", "null", "-"]).stderr)
        issues += [f"black section {a}s to {b}s" for a, b in black[:5]]
    if duration and abs(info["duration"] - duration) > tolerance:
        issues.append(f"duration {info['duration']:.2f}s, expected {duration:g}s")
    report = {k: info.get(k) for k in ("path", "duration", "width", "height", "fps", "has_audio", "channels")}
    if info["has_audio"]:
        streams = json.loads(run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,duration", "-of",
                                  "json", str(path)]).stdout).get("streams", [])
        lengths = {s["codec_type"]: float(s["duration"]) for s in streams if s.get("duration")}
        if {"video", "audio"} <= set(lengths) and abs(lengths["video"] - lengths["audio"]) > 0.15:
            issues.append(f"audio is {lengths['audio']:.2f}s but video is {lengths['video']:.2f}s")
        data = measure_loudness(path)
        if data is None or data["input_i"] < -69:
            issues.append("audio stream is silent")
        else:
            report["loudness_lufs"], report["true_peak_dbtp"] = data["input_i"], data["input_tp"]
            if abs(data["input_i"] - loudness) > 1.5:
                issues.append(f"loudness {data['input_i']} LUFS, target {loudness:g}")
            if data["input_tp"] > -0.5:
                issues.append(f"true peak {data['input_tp']} dBTP risks clipping")
    else:
        issues.append("no audio stream")
    if info["has_video"]:
        report["flashes_per_second_max"] = flash_rate(path)
        if report["flashes_per_second_max"] > 3:
            issues.append(f"{report['flashes_per_second_max']} flashes within one second (photosensitivity limit is 3)")
    report["issues"] = issues
    report["status"] = "issues" if issues else "pass"
    return report


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--input", type=Path, required=True)
    p.add_argument("--sheet", type=Path)
    p.add_argument("--aspect", choices=ASPECTS)
    p.add_argument("--loudness", type=float, default=-14.0, help="target LUFS (the style's value)")
    p.add_argument("--duration", type=float)
    p.add_argument("--tolerance", type=float, default=0.5)
    p.add_argument("--timeline", type=Path, help="also check that no cut falls inside speech")
    a = p.parse_args()
    report = check(a.input, a.aspect, a.loudness, a.duration, a.tolerance)
    if a.timeline:
        found = cuts_inside_speech(json.loads(a.timeline.read_text("utf-8")))
        report["issues"] += found[:10]
        report["status"] = "issues" if report["issues"] else "pass"
    if a.sheet and report.get("width"):
        make_sheet(a.input, a.sheet, report["duration"])
        report["contact_sheet"] = str(a.sheet)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report["status"] == "pass" else 2


if __name__ == "__main__":
    cli(main)
