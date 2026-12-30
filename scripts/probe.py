#!/usr/bin/env python3
"""Pre-flight report for raw footage: geometry, frame rate, audio, risks."""
from __future__ import annotations

import argparse
import json

from common import cli, probe


def warnings_for(info: dict) -> list[str]:
    out = []
    if not info["has_video"]:
        return ["no video stream"]
    if not info["has_audio"] and not info["is_image"]:
        out.append("no audio stream")
    if info["vfr"]:
        out.append("variable frame rate (typical of phones/screen recorders); renderers force CFR")
    if info["hdr"]:
        out.append("HDR footage (PQ/HLG): colors may look washed in SDR output; tone-map or export SDR first")
    if abs(info["sar"] - 1) > 0.001:
        out.append(f"non-square pixels (SAR {info['sar']:.3f}); renderers correct this")
    if info["nb_frames"] and info["fps"] and info["duration"]:
        missing = info["duration"] * info["fps"] - info["nb_frames"]
        if missing > max(3, 0.02 * info["nb_frames"]):
            out.append(f"about {missing:.0f} frames appear to be missing/dropped")
    if min(info["width"], info["height"]) < 720:
        out.append("low resolution; upscaling to 1080p will look soft")
    if info["channels"] > 2:
        out.append(f"{info['channels']} audio channels; output is downmixed to stereo")
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", nargs="+")
    args = parser.parse_args()
    report = []
    for path in args.inputs:
        info = probe(path)
        info["warnings"] = warnings_for(info)
        report.append(info)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    cli(main)
