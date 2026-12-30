"""Render a short proxy demo of every preset and caption style from the real test clips.

Run tests/real_clips.py first. Resumable: existing demos are kept. Caption text in the demos is sample text
(to show Persian and bilingual layout), not a transcript of the audio.
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import captionfx
import captions as cap
import engine
from common import probe
from render_style import STYLES, build

SAMPLE = [{"start": 0.2, "end": 2.4, "text": "امروز می خوام درباره ی ۲۵ ابزار تازه حرف بزنم", "speaker": "A",
           "translations": {"en": "Today I want to talk about 25 new tools"}},
          {"start": 2.5, "end": 4.9, "text": "پروژه ی Real Labs خیلی خوب کار می کنه!", "speaker": "B",
           "translations": {"en": "The Real Labs project works really well!"}}]
T = {"title": "یک نگاه تازه", "steps": [{"t": 0.3, "text": "مرحله‌ی اول"}, {"t": 2.5, "text": "مرحله‌ی دوم"}]}
PARAMS = {2: {"title": "گزارش کوتاه", "subtitle": "Real Labs"}, 10: {"labels": ["قبل", "بعد"]},
          11: {"title": "داشبورد رندر", "zooms": [{"t": 1.5, "duration": 2, "x": 0.3, "y": 0.3}]},
          14: {"title": "پرونده‌ی ۷"}, 16: {"steps": T["steps"]}, 18: {"heading": "درس اول"},
          20: {"title": T["title"]}, 22: {"headline": "خبر فوری", "ticker": "متن نوار خبری فارسی", "badge": "زنده"},
          23: {"lower_thirds": [{"t": 0.5, "name": "مهمان برنامه", "role": "طراح"}]}, 25: {"loop": 8},
          27: {"cta": "همین حالا امتحان کن"}, 28: {"duration": 5, "markers": [{"x": 0.35, "y": 0.4, "label": "شهر الف", "t": 0.8},
          {"x": 0.65, "y": 0.62, "label": "شهر ب", "t": 2.2}]}, 29: {"duration": 4}, 33: {"result": "3-4.2"},
          34: {"acts": ["سؤال", "مشکل", "راه‌حل"]}, 35: {"handle": "@reallabs"},
          38: {"sources": [{"t": 0.5, "title": "سخنرانی ۱۹۶۱", "source": "JFK Library", "date": "1961"}]},
          39: {"switches": [{"t": 0, "cam": 0}, {"t": 2.5, "cam": 1}], "names": ["دوربین اصلی", "دوربین دوم"]},
          41: {"headline": "آینده"}, 42: {"note": "لحظه‌ی کلیدی"}, 43: {"callouts": [{"t": 0.4, "x": 0.5, "y": 0.45, "text": "سوژه"}]},
          44: {"title": "مسیر کار", "steps": ["ضبط", "تدوین", "انتشار"]}, 45: {"headline": "داستان ما"},
          46: {"headline": "پشت صحنه", "tag": "قسمت اول"}, 47: {"x": 0.3, "y": 0.3},
          48: {"tiles": [{"title": "استایل", "value": "۵۰"}, {"title": "زیرنویس", "value": "۲۰"}]},
          49: {"nodes": [{"x": 0.2, "y": 0.25, "label": "ایده"}, {"x": 0.75, "y": 0.3, "label": "طراحی"},
                         {"x": 0.55, "y": 0.75, "label": "ساخت"}]}, 50: {"title": "پخش زنده"}}


def ff(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True)


def prepare(work: Path, out: Path) -> dict:
    m = {"talk": work / "talk.mp4", "cars": work / "cars.mp4", "screen": work / "screen.mp4"}
    missing = [str(p) for p in m.values() if not p.is_file()]
    if missing:
        raise SystemExit("run tests/real_clips.py first; missing: " + ", ".join(missing))
    src = out / "_src"
    src.mkdir(parents=True, exist_ok=True)
    m.update(short=src / "talk5.mp4", second=src / "cars5.mp4", ui=src / "ui5.mp4", still=src / "still.jpg",
             map=src / "map.png", music=src / "beat.wav", camA=src / "camA.mp4", camB=src / "camB.mp4", srt=src / "s.json")
    ff("-ss", 3, "-t", 5, "-i", m["talk"], "-c:v", "libx264", "-crf", 20, "-c:a", "aac", m["short"])
    ff("-t", 5, "-i", m["cars"], "-c:v", "libx264", "-crf", 20, m["second"])
    ff("-ss", 1, "-t", 5, "-i", m["screen"], "-c:v", "libx264", "-crf", 20, m["ui"])
    ff("-ss", 0.5, "-i", m["short"], "-frames:v", 1, "-update", 1, m["still"])
    ff("-f", "lavfi", "-i", "color=c=0xe8e0c8:s=1600x900", "-vf",  # generated schematic map, not real geography
       "drawbox=x=0:y=420:w=1600:h=46:color=0x6aa9d8:t=fill,drawbox=x=520:y=0:w=14:h=900:color=0xb08a5a:t=fill,"
       "drawbox=x=0:y=200:w=1600:h=10:color=0xb08a5a:t=fill,drawbox=x=1050:y=0:w=10:h=900:color=0xb08a5a:t=fill,"
       "drawbox=x=120:y=560:w=330:h=250:color=0x9cc77a:t=fill,drawbox=x=1150:y=90:w=300:h=220:color=0x9cc77a:t=fill",
       "-frames:v", 1, "-update", 1, m["map"])
    ff("-f", "lavfi", "-i", "sine=f=60:d=8,volume='if(lt(mod(t,0.5),0.1),1,0.03)':eval=frame", m["music"])
    ff("-i", m["short"], "-c", "copy", m["camA"])
    ff("-i", m["second"], "-i", m["short"], "-map", "0:v", "-map", "1:a", "-shortest", "-c:v", "copy", m["camB"])
    m["srt"].write_text(json.dumps({"segments": SAMPLE}, ensure_ascii=False), "utf-8")
    return m


def spec_for(sid: int, m: dict) -> dict:
    main = {4: m["second"], 11: m["ui"], 21: m["second"], 28: m["map"], 29: m["still"], 39: m["camA"], 42: m["second"],
            47: m["ui"]}.get(sid, m["short"])
    spec = {"input": str(main), "params": dict(PARAMS.get(sid, {})), "proxy": 0.4, "crf": 27}
    if sid in (10, 24, 30, 36, 37, 47):
        spec["secondary_input"] = str(m["second"])
    if sid == 39:
        spec["secondary_input"] = str(m["camB"])
    if sid in (15, 26):
        spec["music"] = str(m["music"])
    if sid == 6:
        spec["captions"] = str(m["srt"])
    return spec


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--work", type=Path, default=Path("real-test"))
    p.add_argument("--out", type=Path, default=Path("demos"))
    p.add_argument("--only", help="preset range like 1-20, or 'captions', or 'sheets'")
    a = p.parse_args()
    out = a.out.resolve()
    m = prepare(a.work.resolve(), out)
    log = out / "report.json"
    report = json.loads(log.read_text("utf-8")) if log.is_file() else {}
    ids = list(STYLES)
    if a.only and a.only[0].isdigit():
        lo, _, hi = a.only.partition("-")
        ids = list(range(int(lo), int(hi or lo) + 1))
    elif a.only:
        ids = []
    for sid in ids:
        target = out / "presets" / f"preset_{sid:02}.mp4"
        if target.is_file():
            continue
        try:
            job = build(sid, {**spec_for(sid, m), "output": str(target)})
            engine.render(job, target, True)
            report[f"preset_{sid:02}"] = {"name": STYLES[sid]["name"], "status": "rendered", "warnings": job.warnings}
        except Exception as exc:  # report and continue with the rest
            report[f"preset_{sid:02}"] = {"name": STYLES[sid]["name"], "status": "FAILED", "error": str(exc)[-300:]}
            print("FAILED", sid, str(exc)[-300:], flush=True)
        log.write_text(json.dumps(report, ensure_ascii=False, indent=1), "utf-8")
    if a.only in (None, "captions"):
        base = out / "_src" / "base.mp4"
        if not base.is_file():
            engine.render(build(3, {"input": str(m["short"]), "output": str(base), "aspect": "9:16", "proxy": 0.4,
                                    "params": {"letterbox": 0, "look": "none"}}), base, True)
        for sid in captionfx.STYLES:
            target = out / "captions" / f"caption_{sid:02}.mp4"
            if not target.is_file():
                result = captionfx.apply(str(base), cap.load_segments(m["srt"]), sid, target, crf=27, sidecars=False)
                report[f"caption_{sid:02}"] = {"name": result["style"], "status": "rendered", "warnings": result["notes"]}
                log.write_text(json.dumps(report, ensure_ascii=False, indent=1), "utf-8")
    if a.only in (None, "sheets"):
        font = ROOT / "assets" / "fonts" / "Vazirmatn-Black.ttf"
        for folder, cols in (("presets", 10), ("captions", 10)):
            files = sorted((out / folder).glob("*.mp4"))
            for n, f in enumerate(files):
                at = min(3.2, probe(f)["duration"] * 0.6)
                ff("-ss", f"{at:.2f}", "-i", f, "-frames:v", 1, "-vf",
                   "scale=200:356:force_original_aspect_ratio=decrease,pad=204:360:(ow-iw)/2:(oh-ih)/2:0x777777,"
                   f"drawtext=fontfile={font}:text={f.stem.split('_')[1]}:fontsize=22:fontcolor=white:box=1:boxcolor=black:x=4:y=4",
                   "-update", 1, out / "_src" / f"sheet_{n:03}.png")
            rows = (len(files) + cols - 1) // cols
            ff("-i", out / "_src" / "sheet_%03d.png", "-vf", f"tile={cols}x{rows}", "-frames:v", 1, "-q:v", 4, "-update", 1,
               out / f"contact_{folder}.jpg")
            for tmp in (out / "_src").glob("sheet_*.png"):
                tmp.unlink()
    failed = [k for k, v in report.items() if v["status"] == "FAILED"]
    print(f"demos: {len(report) - len(failed)} rendered, {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
