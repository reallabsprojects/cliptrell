#!/usr/bin/env python3
"""Analyze a source once: media facts, speech, cuts, motion, beats, faces, transcript, hooks (cached)."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import time
from pathlib import Path

import captions as cap
import detect
from common import UserError, cli, guard_output, inspect_output, probe, write_atomic
from models import sha256

VERSION = 3  # bump when detectors change so old caches are ignored
FILLERS = {"um", "uh", "uhm", "erm", "hmm", "اِ", "ام", "امم", "آم", "اه", "اممم"}
SOFT_FILLERS = {"خب", "یعنی", "چیز", "دیگه", "like", "basically"}  # often meaningful: flag, never cut
HOOKS = {"question": r"[?؟]|\b(why|how|what if)\b|(^| )(چرا|چطور|آیا|چجوری)( |$)",
         "number": r"[0-9۰-۹]{1,}", "payoff": r"\b(result|finally|secret|mistake)\b|نتیجه|بالاخره|راز|اشتباه"}


def peak_rss_mb() -> float | None:
    try:
        import resource
        use = max(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                  resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss)
        return round(use / 1024, 1)  # Linux reports KiB
    except ImportError:
        return None


def clean_word(w: str) -> str:
    return re.sub(r"[^\w\u0600-\u06ff\u064b-\u0655]", "", w).lower()


def story_units(segments: list[dict], spans: list[list[float]], cuts: list[float], duration: float) -> list[dict]:
    if segments:
        base = []
        for s in segments:
            words = cap.words_of(s)
            if words:
                base.append((words[0]["s"], words[-1]["e"], " ".join(w["w"] for w in words)))
    elif spans:
        base = [(a, b, "") for a, b in spans]
    else:
        marks = [0.0, *cuts, duration]
        base = [(a, b, "") for a, b in zip(marks, marks[1:]) if b - a > 0.2]
    units = []
    for n, (a, b, text) in enumerate(base):
        units.append({"id": n, "start": round(a, 3), "end": round(b, 3), "text": text,
                      "hooks": [k for k, rx in HOOKS.items() if text and re.search(rx, text, re.I)]})
    return units


def analyze(source: str, cache: Path = Path(".vep-cache"), transcript: str | None = None, transcribe: bool = False,
            language: str = "fa", model: str = "small", fresh: bool = False) -> dict:
    started = time.time()
    info = probe(source)
    digest = sha256(Path(source))
    extra = sha256(Path(transcript))[:8] if transcript else (f"asr-{model}-{language}" if transcribe else "none")
    protected = [source] + ([transcript] if transcript else [])
    extra = hashlib.sha256(extra.encode("utf-8")).hexdigest()[:16]
    target = cache / f"{digest[:16]}-v{VERSION}-{extra}" / "analysis.json"
    if cache.is_symlink() or target.parent.is_symlink():
        raise UserError("analysis cache directory is a symbolic link")
    inspect_output(target, protected)
    if target.is_file() and not fresh:
        data = json.loads(target.read_text("utf-8"))
        if data.get("source", {}).get("sha256") != digest:
            raise UserError("analysis cache source digest does not match")
        data["metrics"] = {"cache": "hit", "seconds": round(time.time() - started, 2), "peak_rss_mb": peak_rss_mb()}
        data["source"]["path"] = str(source)
        return data
    if info["duration"] > 3 * 3600:
        raise UserError("source longer than 3 hours; split it first")
    data = {"schema": 2, "source": {**{k: info.get(k) for k in
            ("path", "duration", "width", "height", "fps", "vfr", "hdr", "rotation", "has_audio", "channels")},
            "sha256": digest}, "speech": None, "cuts": [], "dissolves": [], "motion_peak": None, "beats": None,
            "loud_peaks": [], "faces": None, "transcript": None, "fillers": [], "unavailable": []}
    spans: list = []
    if info["has_audio"]:
        spans, meta = detect.speech_spans(source, min_silence=0.3, pad=0.05)
        data["speech"] = {"spans": spans, **meta}
        data["loud_peaks"] = detect.loud_peaks(source)
        beat = detect.beats(source)
        if beat["method"] == "grid" and beat["confidence"] >= 0.75:
            data["beats"] = beat
        else:
            data["unavailable"].append("beats: no steady tempo found (cut on speech or visual rhythm instead)")
    else:
        data["unavailable"].append("audio: none, so no speech, beats or loudness")
    if info["has_video"] and not info.get("is_image"):
        found = detect.cuts(source)
        data.update(cuts=found["cuts"], dissolves=found["dissolves"], motion_peak=round(detect.motion_peak(source), 2))
    faces = detect.faces(source)
    if faces is None:
        data["unavailable"].append("faces: pip install 'opencv-python-headless<5'")
    else:
        data["faces"] = [[round(v, 3) for v in f] for f in faces]
    segments = []
    if transcript:
        segments = cap.load_segments(Path(transcript))
        data["transcript"] = {"source": "supplied", "segments": segments}
    elif transcribe and info["has_audio"]:
        from transcribe import transcribe as run_asr
        segments = run_asr(Path(source), language, model)
        data["transcript"] = {"source": "local model (review needed)", "segments": segments}
    else:
        data["unavailable"].append("transcript: supply SRT/VTT/JSON or run with --transcribe")
    for s in segments:
        for w in cap.words_of(s):
            token = clean_word(w["w"])
            if token in FILLERS or token in SOFT_FILLERS:
                data["fillers"].append({"word": w["w"], "start": round(w["s"], 2), "end": round(w["e"], 2),
                                        "removable": token in FILLERS})
    data["units"] = story_units(segments, spans, data["cuts"], info["duration"])
    data["emphasis"] = [t for t in data["loud_peaks"] if any(a <= t <= b for a, b in spans)]
    data["unavailable"].append("speaker identity and emotion: not estimated")
    # Fresh means recompute; do not clobber an existing cache or a concurrent writer.
    if not target.exists():
        write_atomic(target, json.dumps(data, ensure_ascii=False), protected, False)
    data["metrics"] = {"cache": "miss", "seconds": round(time.time() - started, 2), "peak_rss_mb": peak_rss_mb()}
    return data


def brief(data: dict) -> dict:
    """Compact view for one planning pass by the host model (keeps token use low)."""
    units = [{"id": u["id"], "t": round(u["start"], 1), "d": round(u["end"] - u["start"], 1),
              **({"text": u["text"][:140]} if u["text"] else {}), **({"hooks": u["hooks"]} if u["hooks"] else {})}
             for u in data["units"]]
    return {"duration": data["source"]["duration"], "units": units[:400], "cuts": data["cuts"][:100],
            "reply_with": {"drop": "[unit ids]", "keep_only": "[unit ids] (optional)", "hook": "unit id (optional)"},
            "rules": "Keep meaning and needed context. Do not reorder unless a hook is requested."}


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source")
    p.add_argument("--cache", type=Path, default=Path(".vep-cache"))
    p.add_argument("--transcript")
    p.add_argument("--transcribe", action="store_true")
    p.add_argument("--language", default="fa")
    p.add_argument("--model", default="small")
    p.add_argument("--fresh", action="store_true")
    p.add_argument("--out", type=Path, help="also write the full analysis here")
    a = p.parse_args()
    if a.out:
        guard_output(a.out, [a.source] + ([a.transcript] if a.transcript else []), False)
    data = analyze(a.source, a.cache, a.transcript, a.transcribe, a.language, a.model, a.fresh)
    if a.out:
        write_atomic(a.out, json.dumps(data, indent=1, ensure_ascii=False), [a.source] + ([a.transcript] if a.transcript else []), False)
    print(json.dumps({"brief": brief(data), "unavailable": data["unavailable"], "metrics": data["metrics"]},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    cli(main)
