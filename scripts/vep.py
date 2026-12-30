#!/usr/bin/env python3
"""video-edit-pro 2: one command line for the whole pipeline (python vep.py <command> --help)."""
from __future__ import annotations

import argparse
import importlib
import json
import shutil
import sys
from pathlib import Path

from common import UserError, cli, probe, read_json, run

FORWARD = {"analyze": "analyze", "plan": "planner", "captions": "captionfx", "qa": "qa_check", "models": "models",
           "transcribe": "transcribe", "style": "render_style", "timeline": "timeline", "social": "social",
           "trend": "trend", "reference": "analyze_ref", "srt": "captions"}
OWN = ["inspect", "preview", "render", "variants", "compare", "export-timeline", "stems", "list-presets", "doctor"]


def doctor() -> dict:
    from engine import pick_encoder
    import models
    need_tools = shutil.which("ffmpeg") and shutil.which("ffprobe")
    filters = run(["ffmpeg", "-hide_banner", "-filters"]).stdout if need_tools else ""
    packages = {}
    for name, module in [("face following", "cv2"), ("models runtime", "onnxruntime"), ("local speech", "sherpa_onnx"),
                         ("faster-whisper", "faster_whisper"), ("OTIO export", "opentimelineio")]:
        try:
            importlib.import_module(module)
            packages[name] = "ok"
        except ImportError:
            packages[name] = f"missing ({module})"
    version = run(["ffmpeg", "-version"]).stdout.split("\n")[0] if need_tools else None
    required = ["subtitles", "perspective", "loudnorm", "displace", "xfade", "maskedmerge", "alphamerge", "alimiter"]
    missing = [f for f in required if f" {f} " not in filters]
    return {"ok": bool(need_tools) and not missing, "python": sys.version.split()[0], "ffmpeg": version,
            "missing_required_filters": missing,
            "optional_filters": {f: f" {f} " in filters for f in ("vidstabdetect", "zscale", "tonemap")},
            "packages": packages, "models": {n: bool(models.path(n)) for n in models.MODELS},
            "hardware_encoder": pick_encoder("auto") if need_tools else None}


def presets_table() -> list[dict]:
    meta = read_json(Path(__file__).resolve().parent.parent / "presets" / "editing.json")["presets"]
    return meta


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] in FORWARD:
        module = importlib.import_module(FORWARD[sys.argv[1]])
        sys.argv = [f"vep.py {sys.argv[1]}", *sys.argv[2:]]
        return module.main()
    p = argparse.ArgumentParser(description=__doc__, epilog="also: " + ", ".join(FORWARD))
    p.add_argument("command", choices=OWN)
    p.add_argument("target", nargs="*", help="files or a timeline.json")
    p.add_argument("--out", type=Path)
    p.add_argument("--preset", type=int)
    p.add_argument("--caption-style", type=int)
    p.add_argument("--lang", choices=["auto", "fa", "en", "bilingual"], default="auto")
    p.add_argument("--brand", type=Path)
    p.add_argument("--hooks", type=Path)
    p.add_argument("--set", action="append", default=[])
    p.add_argument("--grade")
    p.add_argument("--motion")
    p.add_argument("--sound")
    p.add_argument("--intensity", choices=["clean", "dynamic", "high"])
    p.add_argument("--proxy", type=float, help="preview scale (preview default 0.33)")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.add_argument("--overwrite", action="store_true", help="deprecated compatibility flag; existing outputs are never replaced")
    a = p.parse_args()
    show = lambda data: print(json.dumps(data, ensure_ascii=False, indent=None if a.json else 1))
    if a.command == "doctor":
        report = doctor()
        show(report)
        return 0 if report["ok"] else 2
    if a.command == "list-presets":
        import captionfx
        if a.json:
            show({"editing": presets_table(), "captions": {n: s[0] for n, s in captionfx.STYLES.items()}})
        else:
            for m in presets_table():
                extra = ""
                if m["requires"]:
                    extra = f"  [uses {m['requires']}" + (f"; without it: {m['fallback']}]" if m["fallback"] else "]")
                print(f"{m['id']:2} {m['aspect']:5} {m['name']}{extra}")
            print("\nCaption styles:\n" + "\n".join(f"{n:2} {s[0]}" for n, s in captionfx.STYLES.items()))
        return 0
    if not a.target:
        raise UserError(f"{a.command} needs a file")
    if a.command == "inspect":
        from probe import warnings_for
        show([{**probe(t), "warnings": warnings_for(probe(t))} for t in a.target])
        return 0
    if a.command == "compare":
        from experiment import compare
        show(compare(Path(a.target[0])))
        return 0
    import project
    source = Path(a.target[0])
    if a.command == "export-timeline":
        print(project.export_otio(source, a.out or source.with_suffix(".otio"), a.overwrite))
        return 0
    if a.command == "stems":
        show(project.stems(source, a.out or Path("stems"), a.overwrite))
        return 0
    from render_style import parse_set
    options = dict(preset=a.preset, caption_style=a.caption_style, lang=a.lang,
                   brand=read_json(a.brand) if a.brand else None, params=parse_set(a.set), overwrite=a.overwrite,
                   protected_files=[p for p in (a.brand, a.hooks) if p],
                   profiles=dict(grade=a.grade, motion=a.motion, sound=a.sound, intensity=a.intensity))
    if a.command == "variants":
        if not a.hooks:
            raise UserError("variants needs --hooks hooks.json")
        show(project.variants(source, read_json(a.hooks), a.out or Path("variants"), **options))
        return 0
    proxy = a.proxy or (0.33 if a.command == "preview" else None)
    out = a.out or Path("out") / f"{source.stem}{'_preview' if a.command == 'preview' else ''}.mp4"
    manifest = project.render_project(source, out, proxy=proxy, **options)
    keys = ("output", "stages", "notes", "metrics")
    show(manifest if a.json else {**{k: manifest[k] for k in keys}, "qa": manifest["qa"]["status"],
                                  "qa_issues": manifest["qa"]["issues"]})
    return 0


if __name__ == "__main__":
    cli(main)
