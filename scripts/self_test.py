#!/usr/bin/env python3
"""Verify the install on synthetic media: detector accuracy, Persian captions, styles, timeline."""
from __future__ import annotations

import argparse
import json
import math
import random
import shutil
import struct
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

import captions as cap
import detect
from common import ASPECTS, FONTS_DIR, UserError, cli, filter_path, need_tools, probe, run

HERE = Path(__file__).resolve().parent
SPEECH = [(0.6, 1.8), (2.7, 4.4), (5.2, 6.1), (7.0, 8.9)]


def make(out: Path, *args: str) -> None:
    proc = run(["ffmpeg", "-v", "error", "-y", *args, str(out)])
    if proc.returncode:
        raise UserError(f"cannot create test media {out.name}: {proc.stderr}")


def write_wav(path: Path, samples: list[float], rate: int) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"".join(struct.pack("<h", max(-32767, min(32767, int(s)))) for s in samples))


def fixtures(d: Path) -> None:
    rng, rate = random.Random(7), 16000
    voice = [rng.gauss(0, 40) for _ in range(rate * 10)]
    for a, b in SPEECH:
        for i in range(int(a * rate), int(b * rate)):
            t = i / rate
            tone = sum(math.sin(2 * math.pi * f * t) for f in (140, 280, 560, 1100)) / 4
            voice[i] += 9000 * tone * (0.65 + 0.35 * math.sin(2 * math.pi * 4 * t))
    write_wav(d / "speech.wav", voice, rate)
    write_wav(d / "speech_low.wav", [v * 0.07 for v in voice], rate)
    cam_b = [rng.gauss(0, 60) for _ in range(int(1.7 * rate))] + [v * 0.5 + rng.gauss(0, 60) for v in voice]
    write_wav(d / "cam_b.wav", cam_b, rate)
    clicks = [rng.gauss(0, 100) for _ in range(rate * 12)]
    for k in range(23):
        start = int((0.3 + k * 0.5) * rate)
        for i in range(int(0.09 * rate)):
            clicks[start + i] += 12000 * math.sin(2 * math.pi * 70 * i / rate) * math.exp(-40 * i / rate)
    write_wav(d / "beat.wav", clicks, rate)

    make(d / "a.mp4", "-f", "lavfi", "-i", "testsrc2=s=1280x720:r=30:d=4", "-i", str(d / "speech.wav"),
         "-t", "4", "-pix_fmt", "yuv420p", "-c:a", "aac")
    # different size, frame rate and no audio on purpose
    make(d / "b.mp4", "-f", "lavfi", "-i", "smptebars=s=720x1280:r=25:d=3", "-pix_fmt", "yuv420p")
    make(d / "photo.png", "-f", "lavfi", "-i", "testsrc2=s=1200x1600", "-frames:v", "1")
    make(d / "depth.png", "-f", "lavfi", "-i", "gradients=s=1200x1600:c0=black:c1=white:x0=0:y0=0:x1=1200:y1=1600",
         "-frames:v", "1")
    size = "s=640x360:r=30"
    make(d / "cuts.mp4", "-f", "lavfi", "-i", f"testsrc2={size}:d=2", "-f", "lavfi", "-i", f"smptebars={size}:d=2",
         "-f", "lavfi", "-i", f"mandelbrot={size}", "-f", "lavfi", "-i", f"rgbtestsrc={size}:d=3", "-filter_complex",
         "[0]format=yuv420p,setsar=1,settb=AVTB[a];[1]format=yuv420p,setsar=1,settb=AVTB[b];"
         "[2]trim=0:3,setpts=PTS-STARTPTS,format=yuv420p,setsar=1,settb=AVTB,fps=30[c];"
         "[3]format=yuv420p,setsar=1,settb=AVTB[e];"
         "[a][b]concat=n=2:v=1:a=0,fps=30,settb=AVTB[ab];[ab][c]concat=n=2:v=1:a=0,fps=30,settb=AVTB[abc];"
         "[abc][e]xfade=transition=fade:duration=1:offset=6,eq=brightness=0.5:enable='between(t,8,8.05)'[v]",
         "-map", "[v]")
    (d / "fa.srt").write_text("1\n00:00:00,200 --> 00:00:01,800\nسلام! این یک تست زیرنویس فارسی است\n\n"
                              "2\n00:00:02,000 --> 00:00:03,800\nClaude Code نسخه ی ۲ می شود?\n", encoding="utf-8")


def near(found: list[float], truth: list[float], tol: float) -> bool:
    return len(found) == len(truth) and all(abs(f - t) <= tol for f, t in zip(found, truth))


def highlight_keeps_order(d: Path) -> bool:
    """Colouring one word must not move or reshape any glyph."""
    width, height = 720, 140

    def mask(text: str) -> bytes:
        ass = d / "h.ass"
        ass.write_text(cap.header(width, height, [cap.style_line("C", "Vazirmatn Black", 40, 0, 4, 1, 5, 10, 10, 0)])
                       + cap.event(0, 1, "C", text) + "\n", encoding="utf-8-sig")
        proc = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color=c=0x202020:s={width}x{height}:d=1",
                               "-vf", f"subtitles=filename={filter_path(ass.as_posix())}:fontsdir="
                               f"{filter_path(FONTS_DIR.as_posix())}", "-frames:v", "1", "-pix_fmt", "rgb24",
                               "-f", "rawvideo", "-"], capture_output=True)
        raw = proc.stdout  # brightest channel, so white and highlight yellow count the same
        return bytes(1 if max(raw[i:i + 3]) > 128 else 0 for i in range(0, len(raw), 3))

    for sentence in ("امروز می‌خوام یه چیز بگم", "پروژه‌ی Real Labs رو ببینید", "Claude Code خیلی خوبه!"):
        words = sentence.split()
        layout, rtl = [list(range(len(words)))], cap.is_rtl(sentence)
        base = mask(cap.compose(words, layout, None, rtl))
        for i in range(len(words)):
            other = mask(cap.compose(words, layout, i, rtl))
            if sum(x != y for x, y in zip(base, other)) > 0.15 * sum(base):
                return False
    return True


def accuracy(d: Path) -> list[str]:
    results = []

    def check(name: str, ok: bool, detail=""):
        results.append("" if ok else name)
        print(f"{'PASS' if ok else 'FAIL'} {name} {detail}", flush=True)

    for file in ("speech.wav", "speech_low.wav"):
        spans, _ = detect.speech_spans(d / file, pad=0.0)
        flat = [x for s in spans for x in s]
        check(f"speech detection ({file})", near(flat, [x for s in SPEECH for x in s], 0.1), str(spans))
    found = detect.cuts(d / "cuts.mp4")
    check("hard cuts, flash ignored", near(found["cuts"], [2, 4], 0.07), str(found["cuts"]))
    check("dissolve detection", near(found["dissolves"], [6.5], 0.25), str(found["dissolves"]))
    beat = detect.beats(d / "beat.wav")
    truth = [0.3 + k * 0.5 for k in range(23)]
    hit = sum(any(abs(b - t) <= 0.05 for b in beat["beats"]) for t in truth) / len(truth)
    check("beat detection", hit >= 0.95 and abs((beat["bpm"] or 0) - 120) < 1, f"bpm={beat['bpm']} recall={hit:.2f}")
    offs, _ = detect.sync_offsets([d / "speech.wav", d / "cam_b.wav"])
    check("camera sync", abs(offs[1] - offs[0] - 1.7) <= 0.02, str(offs))
    check("Persian normalization",
          cap.normalize("می روم و کتاب ها, خوبه?") == "می\u200cروم و کتاب\u200cها، خوبه؟")
    check("mixed-language direction", cap.is_rtl("Claude Code خیلی خوب کار می‌کنه") and not cap.is_rtl("I love سلام so much"))
    check("highlight keeps word order", highlight_keeps_order(d))
    text, _ = cap.build_ass(cap.load_segments(d / "fa.srt"), (1080, 1920), "hormozi", True)
    (d / "captions.ass").write_text(text, encoding="utf-8-sig")
    report = cap.check(d / "captions.ass")
    check("captions fit the frame", not [i for i in report["issues"] if "wider" in i or "overlap" in i], str(report["issues"]))
    return [r for r in results if r]


def script(name: str, *args: str, cwd: Path) -> None:
    proc = subprocess.run([sys.executable, str(HERE / name), *args], cwd=cwd, capture_output=True,
                          text=True, encoding="utf-8", errors="replace")
    if proc.returncode:
        raise UserError((proc.stderr or proc.stdout).strip()[-700:])


def verify(path: Path, size, duration) -> None:
    info = probe(path)
    if size and (info["width"], info["height"]) != size:
        raise UserError(f"size {info['width']}x{info['height']} != {size}")
    streams = json.loads(run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,duration", "-of", "json",
                              str(path)]).stdout)["streams"]
    lengths = [float(s["duration"]) for s in streams if s.get("duration")]
    if len(lengths) > 1 and max(lengths) - min(lengths) > 0.2:
        raise UserError(f"sound and picture lengths differ: {lengths}")
    if duration and abs(info["duration"] - duration) > 0.25:
        raise UserError(f"duration {info['duration']:.2f} != {duration:.2f}")


def spec_for(sid: int, kind: dict) -> dict:
    spec = {"input": "a.mp4", "output": f"style{sid:02}.mp4", "params": {}}
    needs = kind.get("needs", "")
    if needs.startswith("secondary_input"):
        spec["secondary_input"] = "b.mp4"
    if sid == 29:
        spec.update(input="photo.png", depth_input="depth.png", params={"duration": 4})
    if sid == 28:
        spec.update(input="photo.png", params={"duration": 4, "markers": [{"x": 0.5, "y": 0.5, "label": "تهران", "t": 1}]})
    if sid == 6:
        spec["captions"] = "fa.srt"
    if sid in (15, 26):
        spec["music"] = "beat.wav"
    extra = {2: {"title": "تیتر آزمایشی"}, 10: {"labels": ["قبل", "بعد"]},
             11: {"title": "نمونه", "zooms": [{"t": 1, "duration": 1.5, "x": 0.3, "y": 0.3}]},
             16: {"steps": [{"t": 0.5, "text": "مرحله‌ی اول"}]}, 22: {"headline": "خبر", "ticker": "متن نوار خبری"},
             23: {"lower_thirds": [{"t": 0.5, "name": "نام", "role": "سمت"}]}, 25: {"loop": 6}, 27: {"cta": "دنبال کنید"},
             33: {"result": "1-2"}, 34: {"acts": ["آغاز", "گره", "پایان"]}, 35: {"handle": "@test"},
             38: {"sources": [{"t": 0.5, "title": "گزارش", "source": "منبع آزمایشی", "date": "1405"}]},
             39: {"switches": [{"t": 0, "cam": 0}, {"t": 1.5, "cam": 1}], "names": ["الف", "ب"]},
             41: {"headline": "عمق"}, 43: {"callouts": [{"t": 0.5, "x": 0.4, "y": 0.5, "text": "نقطه"}]},
             44: {"steps": ["یک", "دو", "سه"], "title": "مسیر"}, 45: {"headline": "کاغذ"}, 46: {"headline": "کلاژ", "tag": "۱"},
             48: {"tiles": [{"title": "عنوان", "value": "۳"}]}, 49: {"nodes": [{"x": 0.3, "y": 0.3, "label": "الف"},
             {"x": 0.7, "y": 0.7, "label": "ب"}]}, 50: {"title": "زنده"}}
    spec["params"].update(extra.get(sid, {}))
    return spec


def main() -> int:
    from render_style import STYLES
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--styles", help="only render these, e.g. 1-10 or 2,6,29")
    p.add_argument("--quick", action="store_true", help="accuracy checks and styles 1, 6, 22")
    p.add_argument("--accuracy", action="store_true", help="accuracy checks only")
    p.add_argument("--timeline", action="store_true", help="accuracy checks and the timeline only")
    p.add_argument("--keep", type=Path, help="keep outputs in this folder")
    p.add_argument("--full", action="store_true", help="render at full size (slow); default is a half-size proxy")
    a = p.parse_args()
    need_tools()
    ids = [] if a.accuracy or a.timeline else [1, 6, 22] if a.quick else list(STYLES)
    if a.styles:
        ids = []
        for part in a.styles.split(","):
            lo, _, hi = part.partition("-")
            ids += range(int(lo), int(hi or lo) + 1)
    d = a.keep or Path(tempfile.mkdtemp(prefix="vep-test-"))
    d.mkdir(parents=True, exist_ok=True)
    fixtures(d)
    failures: list = [] if a.styles else accuracy(d)
    expected = {4: None, 10: 3, 24: 6.2, 25: 6, 30: 3, 33: 5, 36: None, 37: None, 39: 3, 40: None, 42: None, 47: None}
    scale = 1.0 if a.full else 0.5
    for sid in ids:
        spec = spec_for(sid, STYLES[sid])
        if scale != 1:
            spec["proxy"] = scale
        (d / "spec.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
        try:
            script("render_style.py", "--spec", "spec.json", "--style", str(sid), "--overwrite", cwd=d)
            size = tuple(int(round(v * scale / 2)) * 2 for v in ASPECTS[STYLES[sid]["aspect"]])
            verify(d / spec["output"], size, expected.get(sid, 4))
            print(f"PASS style {sid:2} {STYLES[sid]['name']}", flush=True)
        except UserError as exc:
            failures.append(sid)
            print(f"FAIL style {sid:2}: {exc}", flush=True)
    if a.timeline or not (a.quick or a.styles or a.accuracy):
        try:
            script("timeline.py", "silence", "--input", "a.mp4", "--out", "tl.json", "--punch", "1.1", "--overwrite", cwd=d)
            tl = json.loads((d / "tl.json").read_text(encoding="utf-8"))
            tl.update(transition={"type": "fade", "duration": 0.2}, aspect="9:16", fit="blur", music="beat.wav",
                      captions="fa.srt")
            tl["clips"].append({"src": "b.mp4", "start": 0, "end": 2, "speed": 2})
            (d / "tl.json").write_text(json.dumps(tl), encoding="utf-8")
            script("timeline.py", "render", "--timeline", "tl.json", "--output", "cut.mp4", "--overwrite", cwd=d)
            verify(d / "cut.mp4", (1080, 1920), None)
            print("PASS timeline (silence cut, transitions, speed, music, captions)")
        except UserError as exc:
            failures.append("timeline")
            print(f"FAIL timeline: {exc}")
    print(f"\n{'ALL PASSED' if not failures else 'FAILED: ' + str(failures)}" + (f"  (outputs in {d})" if a.keep else ""))
    if not a.keep:
        shutil.rmtree(d, ignore_errors=True)
    return 1 if failures else 0


if __name__ == "__main__":
    cli(main)
