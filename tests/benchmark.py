"""Same edit (3 cuts + preset 5) with a baseline skill folder and with this one; first run and repeat run."""
import argparse
import json
import os
import platform
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def timed(cmds, cwd) -> float:
    start = time.time()
    for cmd in cmds:
        proc = subprocess.run([sys.executable, *map(str, cmd)], cwd=cwd, capture_output=True, text=True)
        if proc.returncode not in (0, 2):
            raise SystemExit(proc.stderr[-800:])
    return round(time.time() - start, 2)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path)
    p.add_argument("--baseline", type=Path, required=True, help="folder of the previous skill version")
    p.add_argument("--out", type=Path)
    a = p.parse_args()
    work = Path(tempfile.mkdtemp(prefix="vep-bench-"))
    clips = [{"src": str(a.source.resolve()), "start": s, "end": e} for s, e in ((0.5, 3.5), (4, 7), (8, 11))]
    (work / "tl.json").write_text(json.dumps({"clips": clips}))
    old, new = a.baseline / "scripts", ROOT / "scripts"
    baseline = [[old / "timeline.py", "render", "--timeline", "tl.json", "--output", "cut.mp4", "--overwrite"],
                [old / "render_style.py", "--style", 5, "--input", "cut.mp4", "--output", "old.mp4", "--overwrite"]]
    current = [[new / "vep.py", "render", "tl.json", "--preset", 5, "--out", "new.mp4", "--overwrite"]]
    result = {"machine": f"{platform.system()} {platform.machine()}, {os.cpu_count()} CPU", "clip_seconds": 9,
              "baseline": {"first": timed(baseline, work), "repeat": timed(baseline, work)},
              "current": {"first": timed(current, work), "repeat": timed(current, work)}}
    manifest = json.loads((work / "new.manifest.json").read_text())
    result["current"]["peak_rss_mb"] = manifest["metrics"]["peak_rss_mb"]
    result["current"]["repeat_cache_hits"] = manifest["metrics"]["cache_hits"]
    result["current"]["qa"] = manifest["qa"]["status"]
    result["repeat_time_saved_pct"] = round(100 * (1 - result["current"]["repeat"] / result["baseline"]["repeat"]), 1)
    result["first_run_change_pct"] = round(100 * (result["current"]["first"] / result["baseline"]["first"] - 1), 1)
    print(json.dumps(result, indent=1))
    if a.out:
        a.out.write_text(json.dumps(result, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
