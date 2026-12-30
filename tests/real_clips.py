"""Run the whole pipeline on three rights-cleared real clips. Needs network once (GitHub) and, for the UI
recording, Xvfb + Tk on Linux (or pass your own screen recording with --screen).

Attribution: talking head and cars from intel-iot-devkit/sample-videos (CC BY 4.0); speech from
openai/whisper tests/jfk.flac (US government recording).
"""
import argparse
import json
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VEP = [sys.executable, str(ROOT / "scripts" / "vep.py")]
INTEL = "https://raw.githubusercontent.com/intel-iot-devkit/sample-videos/master/"
FILES = {"head-pose-face-detection-female.mp4": INTEL + "head-pose-face-detection-female.mp4",
         "car-detection.mp4": INTEL + "car-detection.mp4",
         "jfk.flac": "https://raw.githubusercontent.com/openai/whisper/main/tests/jfk.flac"}
UI = '''import tkinter as tk
r=tk.Tk(); r.geometry("1280x720+0+0"); r.overrideredirect(True)
c=tk.Canvas(r,width=1280,height=720,bg="#0f172a",highlightthickness=0); c.pack()
c.create_text(60,60,text="Render queue",anchor="w",fill="white",font=("DejaVu Sans",26,"bold"))
bars=[]
for i,col in enumerate(["#38bdf8","#34d399","#f59e0b","#f472b6"]):
    y=130+i*130; c.create_rectangle(60,y,1220,y+100,fill="#1e293b",width=0)
    c.create_text(90,y+30,text=f"clip_{i+1}.mp4",anchor="w",fill="white",font=("DejaVu Sans",16))
    bars.append((c.create_rectangle(90,y+62,91,y+76,fill=col,width=0),y,0.6+i*0.2))
def step(n=0):
    for b,y,rate in bars: c.coords(b,90,y+62,91+1100*max(0,min(1,(n/30-0.4)*rate*0.3)),y+76)
    r.after(33,step,n+1)
step(); r.mainloop()'''


def ff(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True)


def vep(*args, cwd):
    proc = subprocess.run([*VEP, *map(str, args)], cwd=cwd, capture_output=True, text=True)
    if proc.returncode not in (0, 2):
        raise SystemExit(proc.stderr[-800:])
    return proc.stdout


def record_screen(out: Path, work: Path) -> None:
    import time
    (work / "ui.py").write_text(UI)
    server = subprocess.Popen(["Xvfb", ":93", "-screen", "0", "1280x720x24"], stderr=subprocess.DEVNULL)
    try:
        time.sleep(1)
        app = subprocess.Popen(["/usr/bin/python3", str(work / "ui.py")], env={"DISPLAY": ":93"})
        time.sleep(1.5)
        ff("-f", "x11grab", "-framerate", 30, "-video_size", "1280x720", "-draw_mouse", 0, "-i", ":93", "-t", 8,
           "-pix_fmt", "yuv420p", out)
        app.kill()
    finally:
        server.kill()


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--work", type=Path, default=Path("real-test"))
    p.add_argument("--screen", type=Path, help="your own screen recording instead of the generated UI")
    p.add_argument("--model", default="base", help="local speech model if installed")
    a = p.parse_args()
    work = a.work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    for name, url in FILES.items():
        if not (work / name).exists():
            urllib.request.urlretrieve(url, work / name)
    talk, cars, screen = work / "talk.mp4", work / "cars.mp4", work / "screen.mp4"
    ff("-ss", 16, "-t", 12, "-i", work / "head-pose-face-detection-female.mp4", "-stream_loop", 1, "-i",
       work / "jfk.flac", "-map", "0:v", "-map", "1:a", "-shortest", "-vf", "scale=960:540", "-c:a", "aac", talk)
    ff("-t", 8, "-i", work / "car-detection.mp4", "-vf", "scale=960:540", "-an", cars)
    if a.screen:
        screen = a.screen.resolve()
    elif not screen.exists():
        record_screen(screen, work)
    captions = work / "talk.json"
    try:
        vep("transcribe", talk, "--language", "en", "--model", a.model, "--out", captions, "--overwrite", cwd=work)
    except SystemExit:
        captions.write_text(json.dumps({"segments": [{"start": 0.3, "end": 3.0, "text": "And so my fellow Americans"},
                                                     {"start": 5.3, "end": 10.5, "text": "ask what you can do"}]}))
        print("no speech model: using a short hand-written caption file")
    jobs = {"talking-head": (talk, ["--content", "interview", "--preset", 5, "--caption-style", 3, "--transcript", captions]),
            "product-ui": (screen, ["--content", "product-demo", "--platform", "youtube", "--preset", 11]),
            "fast-motion": (cars, ["--content", "gaming", "--platform", "youtube", "--preset", 4])}
    report = {}
    for name, (source, options) in jobs.items():
        vep("plan", source, *options, "--out", work / f"{name}.timeline.json", "--overwrite", cwd=work)
        out = work / f"{name}.mp4"
        data = json.loads(vep("render", work / f"{name}.timeline.json", "--out", out, "--overwrite", "--json", cwd=work))
        report[name] = {"qa": data["qa"]["status"], "issues": data["qa"]["issues"], "seconds": data["qa"]["duration"],
                        "size": f"{data['qa']['width']}x{data['qa']['height']}", "lufs": data["qa"].get("loudness_lufs"),
                        "render_s": data["metrics"]["seconds"], "sources_unchanged": data["sources_unchanged"],
                        "notes": data["notes"][:3]}
        print(name, json.dumps(report[name], ensure_ascii=False), flush=True)
    (work / "report.json").write_text(json.dumps(report, indent=1, ensure_ascii=False), "utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
