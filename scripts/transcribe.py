#!/usr/bin/env python3
"""Speech -> timed JSON + SRT for proofreading, offline.

Backends: sherpa-onnx + a verified local Whisper model (word times are estimated from the audio), or
faster-whisper if installed (word times and confidence from the model). Persian always needs proofreading.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
from pathlib import Path

import captions as cap
import detect
import models
from common import UserError, cli, guard_output, write_atomic

PERSIAN_PROMPT = "سلام، این یک گفت‌وگوی فارسی محاوره‌ای است. می‌خوام، می‌کنم، رو، اینه، خودمون."


def options(language: str, names: str) -> dict:
    """Arguments for faster-whisper's transcribe."""
    prompt = PERSIAN_PROMPT if language == "fa" else ""
    if names:
        prompt = f"{prompt} {names}".strip()
    return dict(language=language, beam_size=5, word_timestamps=True, vad_filter=True,
                vad_parameters=dict(min_silence_duration_ms=400), condition_on_previous_text=False,
                initial_prompt=prompt or None, hotwords=names or None)


def chunks_for_asr(spans: list[list[float]], limit: float = 18.0) -> list[list[list[float]]]:
    out: list[list[list[float]]] = []
    for a, b in spans:
        while b - a > limit:
            out.append([[a, a + limit]])
            a += limit
        if out and b - out[-1][0][0] <= limit and a - out[-1][-1][1] < 0.6:
            out[-1].append([a, b])
        else:
            out.append([[a, b]])
    return out


def sherpa(path: Path, language: str, size: str) -> list[dict]:
    try:
        import numpy as np
        import sherpa_onnx
    except ImportError as exc:
        raise UserError(f"needs: pip install sherpa-onnx numpy ({exc.name} missing)")
    root = models.need(f"whisper-{size}")
    rec = sherpa_onnx.OfflineRecognizer.from_whisper(
        encoder=str(root / f"{size}-encoder.int8.onnx"), decoder=str(root / f"{size}-decoder.int8.onnx"),
        tokens=str(root / f"{size}-tokens.txt"), language=language, num_threads=min(2, os.cpu_count() or 1))
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le",
                          "-"], capture_output=True).stdout
    audio = np.frombuffer(raw, np.float32)
    spans, _ = detect.speech_spans(path, min_silence=0.25, pad=0.05)
    out = []
    for group in chunks_for_asr(spans):
        a, b = group[0][0], group[-1][1]
        stream = rec.create_stream()
        stream.set_option("max_tokens_per_second", "20")
        stream.accept_waveform(16000, audio[int(a * 16000):int(b * 16000)])
        rec.decode_stream(stream)
        text = stream.result.text.strip()
        if text:
            words = detect.align_words(path, text.split(), group)
            out.append({"start": words[0]["start"], "end": words[-1]["end"], "text": text, "words": words,
                        "timing": "estimated", "confidence": None})
    return out


def faster(path: Path, language: str, size: str, names: str) -> list[dict]:
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        raise UserError("no verified transcription backend. Use an already-local faster-whisper model or ask the user for a reviewed SRT/VTT; archive-based Sherpa installation is disabled pending verification.")
    try:
        model = WhisperModel(size, device="auto", compute_type="int8", local_files_only=True)
    except Exception as exc:  # missing local model or hardware problem
        raise UserError(f"could not load local model {size}: {exc}. Supply a local model or obtain explicit download approval separately.")
    segments, _ = model.transcribe(str(path), **options(language, names))
    return [{"start": s.start, "end": s.end, "text": s.text.strip(), "timing": "model",
             "words": [{"word": w.word.strip(), "start": w.start, "end": w.end, "p": round(w.probability, 2)}
                       for w in s.words or []]} for s in segments]


def transcribe(path: Path, language: str = "fa", size: str = "", names: str = "", backend: str = "auto") -> list[dict]:
    size = size or "small"
    local = size in ("base", "small") and models.path(f"whisper-{size}")
    if backend == "sherpa" or (backend == "auto" and local):
        return sherpa(path, language, size)
    return faster(path, language, size, names)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("input", type=Path)
    p.add_argument("--out", type=Path, default=Path("transcript.json"))
    p.add_argument("--language", default="fa")
    p.add_argument("--model", default="small", help="base or small (local), or any faster-whisper size")
    p.add_argument("--backend", choices=["auto", "sherpa", "faster-whisper"], default="auto")
    p.add_argument("--names", default="", help="names and terms to expect (faster-whisper only)")
    p.add_argument("--overwrite", action="store_true", help="deprecated compatibility flag; existing outputs are never replaced")
    a = p.parse_args()
    if not a.input.is_file():
        raise UserError(f"not found: {a.input}")
    srt = a.out.with_suffix(".proofread.srt")
    for path in (a.out, srt):
        guard_output(path, [a.input], a.overwrite)
    data = transcribe(a.input, a.language, a.model, a.names, a.backend)
    if not data:
        raise UserError("no speech recognised; check the audio")
    a.out.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(a.out, json.dumps({"segments": data}, indent=2, ensure_ascii=False), [a.input], a.overwrite)
    write_atomic(srt, cap.to_srt(data), [a.input, a.out], a.overwrite, "utf-8-sig")
    print(f"Wrote {a.out} and {srt} ({len(data)} segments).")
    if data[0].get("timing") == "estimated":
        print("Word times are estimated from audio energy, and this backend gives no confidence scores.")
    unsure = [f"{w['start']:.1f}s {w['word']}" for s in data for w in s["words"] if (w.get("p") or 1) < 0.5]
    if unsure:
        print(f"Low-confidence words ({len(unsure)}), check these first: " + " | ".join(unsure[:30]))
    print(f"After proofreading: captions.py merge {a.out} {srt} --out corrected.json")
    return 0


if __name__ == "__main__":
    cli(main)
