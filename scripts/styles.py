"""The 30 styles. Each entry: metadata + documented settings + a builder that returns a finished Job."""
from __future__ import annotations

import math
from pathlib import Path

import captions as cap
import detect
from common import UserError, atempo_chain, balanced_sum, filter_path, run
from engine import DIALOGUE, Job, P, even, smooth

STYLES: dict[int, dict] = {}


def style(sid, name, aspect, lufs=-14.0, **meta):
    def register(builder):
        STYLES[sid] = dict(id=sid, name=name, aspect=aspect, lufs=lufs, builder=builder,
                           params=meta.pop("params", {}), **meta)
        return builder
    return register


# ---------------------------------------------------------------- shared pieces
def source(job: Job, loop: float = 0, still: float = 0) -> tuple[str, str | None]:
    """Add the main input. Returns (video label, audio label)."""
    path = job.spec.get("input")
    pre = ["-stream_loop", "-1", "-t", f"{loop:g}"] if loop else []
    if job.main.get("is_image"):
        job.duration = still or 8.0
        pre = ["-loop", "1", "-framerate", job.fps_s, "-t", f"{job.duration:g}"]
    elif loop:
        job.duration = loop
    idx = job.g.add_input(path, *pre)
    return f"{idx}:v", (f"{idx}:a" if job.main["has_audio"] else None)


def framed(job: Job, vsrc: str, track: bool = False, **kw) -> str:
    """Fit the main source into the canvas, following the face when a crop is needed."""
    fit = job.spec.get("fit") or job.meta.get("fit", "cover")
    xy = job.reframe(job.spec.get("input"), job.main, track=track) if fit == "cover" else None
    return job.prep(vsrc, job.main, xy=xy, **kw)


def basic(job: Job, *filters: str, track: bool = False) -> tuple[str, str | None]:
    v, a = source(job)
    return job.fx(framed(job, v, track=track), *filters), a


def step_zoom(amount: float, times: list[float]) -> str:
    """Alternate between 1 and 1+amount at each time: a punch-in that reads as a cut."""
    if not times or amount <= 0:
        return "1.001"
    count = balanced_sum([f"gte(T,{t:.3f})" for t in times])
    return f"1.001+{amount:g}*mod({count},2)"


def punch_times(job: Job, shot: float, use_speech: bool) -> list[float]:
    """Phrase starts when speech is detectable, filled with a regular rhythm in long gaps."""
    anchors = job.speech_starts() if use_speech else []
    out, last = [], 0.0
    for t in anchors + [job.duration]:
        while t - last > shot * 1.6:
            last += shot
            out.append(round(last, 3))
        if t < job.duration - 0.4 and t - last >= min(0.8, shot):
            out.append(round(t, 3))
            last = t
    return out[:120]


def beat_list(job: Job) -> list[float]:
    given = job.p.get("beats")
    if given:
        beats = sorted(float(t) for t in given)
    else:
        beats = []
        music = job.spec.get("music")
        src = music if music and Path(music).is_file() else (job.main["path"] if job.main["has_audio"] else None)
        if not job.p.get("bpm") and src and not job.dry:
            found = detect.beats(src)
            beats = found["beats"]
            if found["method"] == "grid" and music == src and beats:
                period = 60 / found["bpm"]  # the looped bed keeps its tempo past the file end
                while beats[-1] + period < job.duration and len(beats) < 400:
                    beats.append(round(beats[-1] + period, 3))
            if found["confidence"] < 0.6:
                job.warnings.append(f"beat confidence is low ({found['confidence']}); pass bpm or beats for exact sync")
        if not beats:
            step = 60.0 / float(job.p.get("bpm") or 120)
            if not job.p.get("bpm") and not job.dry:
                job.warnings.append("no beats detected; using a 120 bpm grid")
            beats = [round(i * step, 3) for i in range(1, int(job.duration / step) + 1)]
    return [b for b in beats if b < job.duration][:300]


def pulses(times: list[float], length: float) -> str:
    """1 at each time, falling linearly to 0 after `length` seconds."""
    return balanced_sum([f"between(T,{t:.3f},{t + length:.3f})*(1-(T-{t:.3f})/{length:g})" for t in times])


def gate(times: list[float], length: float, var: str = "t") -> str:
    return f"gt({balanced_sum([f'between({var},{t:.3f},{t + length:.3f})' for t in times])},0)"


def grain(amount: float) -> str:
    return f"noise=c0s={amount:g}:c0f=t+u" if amount > 0 else ""  # luma only: no coloured speckle


# ---------------------------------------------------------------- 1-10
@style(1, "Fast-Paced Retention Shorts", "9:16", afx=["highpass=f=80"], note="punch-ins on phrase starts; "
       "remove dead air first with timeline.py silence", params=dict(
           punch=P(0.12, "punch-in amount", 0, 0.6), shot=P(2.0, "longest hold before the next punch, s", 0.6, 10),
           on_speech=P(True, "place punches on detected phrase starts"), denoise=P(True, "clean the voice")))
def retention(job):
    v, a = basic(job, "eq=contrast=1.06:saturation=1.12", "unsharp=5:5:0.45")
    times = punch_times(job, job.p["shot"], job.p["on_speech"])
    return job.finish(job.zoom(v, step_zoom(job.p["punch"], times), "0.5", "0.42"), a)


@style(2, "Documentary / Vox-Style Explainer", "16:9", -16, afx=["highpass=f=80"],
       note="continuous push-in / pull-out without jumps", params=dict(
           zoom=P(0.08, "zoom travel", 0, 0.3), shot=P(6.0, "seconds per push or pull", 2, 30),
           title=P("", "lower-third title"), subtitle=P("", "lower-third second line")))
def documentary(job):
    v, a = basic(job, "eq=saturation=0.9:contrast=1.06", "vignette=PI/6")
    z = f"1.001+{job.p['zoom']:g}*(1-abs(mod(T,{2 * job.p['shot']:g})/{job.p['shot']:g}-1))"
    v = job.zoom(v, z)
    end = min(job.duration, 5.5)
    job.text(0.6, end, job.p["title"], "name", 0.94, 0.78, 6, 0.05, box=True)
    job.text(0.8, end, job.p["subtitle"], "sub", 0.94, 0.87, 6, 0.036, box=True)
    return job.finish(v, a)


@style(3, "Cinematic Travel / B-Roll Montage", "16:9", crf=17, fade=0.4, note="build the montage with timeline.py first",
       params=dict(look=P("teal_orange", "color look", choices=["teal_orange", "warm", "none"]),
                   strength=P(1.0, "grade strength", 0, 1.5), letterbox=P(2.39, "bar ratio, 0 = off", 0, 3)))
def travel(job):
    s = job.p["strength"]
    grade = {"teal_orange": f"colorbalance=rs={-0.07 * s:g}:bs={0.08 * s:g}:rm={0.03 * s:g}:bm={-0.03 * s:g}"
                            f":rh={0.07 * s:g}:bh={-0.08 * s:g}",
             "warm": f"colorbalance=rm={0.07 * s:g}:bm={-0.07 * s:g}:rh={0.04 * s:g}", "none": ""}[job.p["look"]]
    v, a = basic(job, grade, "curves=all='0/0 0.25/0.22 0.5/0.5 0.75/0.79 1/1'",
                 f"eq=saturation={1 + 0.1 * s:g}", "unsharp=5:5:0.35")
    return job.finish(v, a)


@style(4, "Match-Cut & Speed-Ramp Action", "9:16", note="slow motion lands on the busiest moment; "
       "match cuts are chosen by hand in timeline.py", params=dict(
           slow=P(0.4, "slow-motion speed", 0.2, 1), fast=P(1.5, "speed around it", 1, 4),
           slow_len=P(1.0, "source seconds in slow motion", 0.3, 8), ease=P(0.3, "ramp length, s", 0, 1.5),
           impact=P(None, "source time of the impact (default: detected motion peak)"),
           interpolate=P(False, "optical-flow slow motion (very slow to render, may warp)"),
           speed_ramp=P(None, "explicit [{start,end,speed}] instead of the automatic ramp")))
def speed_ramp(job):
    v, a = source(job)
    d = job.main["duration"]
    ramp = job.p["speed_ramp"]
    if not ramp:
        fast, slow, ease = job.p["fast"], job.p["slow"], job.p["ease"]
        length = min(job.p["slow_len"], d * 0.6)
        if job.p["impact"] is not None:
            impact = float(job.p["impact"])
        else:
            impact = detect.motion_peak(job.main["path"], length) if job.analyzable(job.main) else d / 2
        a0 = min(max(0.0, impact - length / 2), d - length)
        a1 = a0 + length
        ease_in, ease_out = min(ease, a0), min(ease, d - a1)
        ramp = [{"start": 0, "end": a0 - ease_in, "speed": fast}]
        steps = 3
        for i in range(steps):
            w = (i + 1) / (steps + 1)
            ramp.append({"start": a0 - ease_in + i * ease_in / steps, "end": a0 - ease_in + (i + 1) * ease_in / steps,
                         "speed": fast + (slow - fast) * w})
        ramp.append({"start": a0, "end": a1, "speed": slow})
        for i in range(steps):
            w = (i + 1) / (steps + 1)
            ramp.append({"start": a1 + i * ease_out / steps, "end": a1 + (i + 1) * ease_out / steps,
                         "speed": slow + (fast - slow) * w})
        ramp.append({"start": a1 + ease_out, "end": d, "speed": fast})
    ramp = [dict(start=float(s["start"]), end=float(d if s.get("end") is None else s["end"]),
                 speed=float(s.get("speed", 1))) for s in ramp]
    ramp = [s for s in ramp if s["end"] - s["start"] > 0.02]
    if not ramp or any(s["speed"] <= 0 or s["start"] < 0 for s in ramp):
        raise UserError("bad speed_ramp segments")
    n = len(ramp)
    g = job.g
    vparts = g.chain([v], f"split={n}", n) if n > 1 else [v]
    aparts = (g.chain([a], f"asplit={n}", n) if n > 1 else [a]) if a else []
    pads, total, job.time_map = [], 0.0, []
    for i, s in enumerate(ramp):
        length = (s["end"] - s["start"]) / s["speed"]
        extra = f",minterpolate=fps={job.fps_s}:mi_mode=mci" if job.p["interpolate"] and s["speed"] < 0.8 else ""
        pads.append(g.chain([vparts[i]], f"trim={s['start']:.3f}:{s['end']:.3f},setpts=(PTS-STARTPTS)/{s['speed']:.4f}{extra}"))
        if a:
            pads.append(g.chain([aparts[i]], f"atrim={s['start']:.3f}:{s['end']:.3f},asetpts=PTS-STARTPTS,"
                                f"{atempo_chain(s['speed'])},apad,atrim=0:{length:.4f}"))
        job.time_map.append((s["start"], s["end"], total, s["speed"]))
        total += length
    if a:
        v, a = g.chain(pads, f"concat=n={n}:v=1:a=1", 2)
    else:
        v = g.chain(pads, f"concat=n={n}:v=1:a=0")
    job.duration = total
    return job.finish(job.fx(framed(job, v), "eq=contrast=1.1:saturation=1.15", "unsharp=5:5:0.4"), a)


@style(5, "Podcast Clip / Talking-Head Reframe", "9:16", afx=[], highlight=True, preset="clean",
       note="follows the speaker's face; set focus_x to override", params=dict(
           track=P(True, "move the crop when the speaker moves"), denoise=P(True, "clean the voice")))
def podcast(job):
    v, a = basic(job, "eq=contrast=1.04:saturation=1.05", "unsharp=5:5:0.3", track=job.p["track"])
    return job.finish(v, a)


@style(6, "Kinetic Typography & Hormozi Captions", "9:16", preset="hormozi", highlight=True, afx=["highpass=f=80"],
       needs="captions", note="word highlight + pop; pass captions (SRT/JSON) or subtitles_ass", params=dict(
           punch=P(0.06, "zoom step between phrases", 0, 0.3), shot=P(3.0, "longest hold, s", 0.8, 10),
           denoise=P(True, "clean the voice")))
def kinetic(job):
    if not (job.spec.get("captions") or job.spec.get("subtitles_ass") or job.spec.get("captions_external")):
        raise UserError("style 6 requires 'captions' (SRT/VTT/JSON) or 'subtitles_ass'")
    v, a = basic(job, "eq=contrast=1.05:saturation=1.1", track=True)
    return job.finish(job.zoom(v, step_zoom(job.p["punch"], punch_times(job, job.p["shot"], True)), "0.5", "0.42"), a)


@style(7, "Neon Cyberpunk / Glitch Tech", "16:9", note="teal/magenta grade, glow, scanlines, RGB glitch bursts",
       params=dict(shift=P(3, "constant RGB split, px", 0, 20), burst_every=P(2.7, "seconds between bursts", 0.6, 20),
                   burst_len=P(0.16, "burst length, s", 0.05, 0.6), glow=P(0.35, "highlight glow", 0, 1),
                   scanlines=P(0.18, "scanline darkness", 0, 0.5)))
def cyberpunk(job):
    p = job.p
    burst = f"lt(mod(t,{p['burst_every']:g}),{p['burst_len']:g})*gt(t,0.3)"
    v, a = basic(job, "colorbalance=rs=-0.22:gs=0.04:bs=0.28:rm=-0.04:gm=-0.04:bm=0.12:rh=0.08:gh=-0.10:bh=0.14",
                 "eq=saturation=0.7", "curves=r='0/0 0.5/0.42 1/0.98':g='0/0.03 0.5/0.43 1/0.92':b='0/0.14 0.5/0.66 1/1'",
                 "eq=contrast=1.14:saturation=1.35")
    v = job.glow(v, p["glow"], 195, (0.75, 0.35, 1.0))
    s = int(p["shift"])
    v = job.fx(v, f"rgbashift=rh={s}:bh={-s}:edge=smear" if s else "",
               f"rgbashift=rh={s + 22}:bh={-s - 22}:gv=8:edge=smear:enable='{burst}'",
               f"noise=c0s=38:c0f=t+u:enable='{burst}'",
               f"drawgrid=x=0:y=0:w=iw*2:h=4:t=1:color=black@{p['scanlines']:g}" if p["scanlines"] else "")
    return job.finish(v, a)


@style(8, "Analog VHS / Retro 90s Camcorder", "4:3", crf=20, afx=["highpass=f=120", "lowpass=f=7000"],
       note="processed at SD then enlarged, so softness is authentic", params=dict(
           noise=P(11, "tape noise", 0, 40), softness=P(1.0, "blur strength", 0, 3),
           osd=P(True, "PLAY on-screen display"), date=P("", "date stamp text, e.g. 1374/06/21")))
def vhs(job):
    p = job.p
    v, a = source(job)
    sw, sh = even(job.w / 2.25), even(job.h / 2.25)
    xy = job.reframe(job.spec.get("input"), job.main, size=(sw, sh))
    v = job.prep(v, job.main, xy=xy, size=(sw, sh))
    v = job.fx(v, "chromashift=cbh=3:crh=-3:edge=smear",
               f"gblur=sigma={1.8 * p['softness'] + 0.01:g}:planes=6", f"gblur=sigma={0.5 * p['softness'] + 0.01:g}:planes=1",
               "eq=saturation=1.08:contrast=0.93:brightness=0.025:gamma_b=1.06",
               "colorbalance=rs=0.04:bs=0.03:rh=0.03:bh=-0.05",
               f"noise=c0s={p['noise']:g}:c0f=t+u:c1s={p['noise'] / 3:g}:c1f=t:c2s={p['noise'] / 3:g}:c2f=t")
    main_, band = job.g.chain([v], "split", 2)
    band = job.g.chain([band], "crop=iw:8:0:ih-10,noise=c0s=55:c0f=t+u")  # head-switching band
    v = job.g.chain([main_, band], "overlay=x='7+5*sin(t*11)':y=H-9")
    v = job.fx(v, f"scale={job.w}:{job.h}:flags=bilinear", "setsar=1")
    if p["osd"]:
        job.text(0, job.duration, "PLAY  >", "osd", 0.06, 0.07, 7, 0.05)
    job.text(0, job.duration, p["date"], "osd", 0.94, 0.91, 3, 0.042)
    return job.finish(v, a)


@style(9, "Film Grain / Kodak 2383 Moody Grade", "16:9", -16, crf=18, tune="grain", x264="fast",
       note="an approximation of a print look; pass a licensed .cube as 'lut' for the real one", params=dict(
           grain=P(9, "luma grain", 0, 30), halation=P(0.45, "red glow around highlights", 0, 1),
           strength=P(1.0, "grade strength", 0, 1.5), letterbox=P(0.0, "bar ratio, 0 = off", 0, 3)))
def film(job):
    s = job.p["strength"]
    v, a = basic(job, f"colorbalance=rs={-0.05 * s:g}:bs={0.05 * s:g}:rh={0.07 * s:g}:bh={-0.08 * s:g}",
                 "curves=all='0/0.02 0.2/0.165 0.5/0.49 0.8/0.83 1/0.965'", f"eq=saturation={1 - 0.08 * s:g}")
    v = job.glow(v, job.p["halation"], 170, (1.0, 0.28, 0.1))
    v = job.fx(v, "vignette=PI/5", grain(job.p["grain"]))
    return job.finish(v, a)


@style(10, "Split-Screen Comparison / Breakdown", "16:9", needs="secondary_input",
       note="side by side (stacked when portrait), optional labels", params=dict(
           labels=P(None, "two labels, e.g. ['قبل','بعد']"), divider=P(6, "divider width, px", 0, 40),
           audio=P("a", "which soundtrack", choices=["a", "b", "mix"]),
           secondary_focus_x=P(None, "crop position of the second video, 0..1")))
def split(job):
    other_path = job.spec.get("secondary_input")
    other = job.info(other_path, "secondary_input")
    i, j = job.g.add_input(job.spec["input"]), job.g.add_input(other_path)
    portrait = job.h > job.w
    half = (job.w, job.h // 2) if portrait else (job.w // 2, job.h)
    left = job.prep(f"{i}:v", job.main, xy=job.reframe(job.spec["input"], job.main, size=half), size=half)
    focus = job.p["secondary_focus_x"]
    right = job.prep(f"{j}:v", other, size=half,
                     xy=job.reframe(other_path, other, fx=None if focus is None else float(focus), size=half))
    v = job.g.chain([left, right], ("vstack" if portrait else "hstack") + "=inputs=2:shortest=1")
    d = int(job.p["divider"])
    if d:
        v = job.fx(v, f"drawbox=x=0:y=(ih-{d})/2:w=iw:h={d}:color=white:t=fill" if portrait
                   else f"drawbox=x=(iw-{d})/2:y=0:w={d}:h=ih:color=white:t=fill")
    job.duration = min(job.main["duration"], other["duration"])
    tracks = []
    if job.p["audio"] in ("a", "mix") and job.main["has_audio"]:
        tracks.append(f"{i}:a")
    if job.p["audio"] in ("b", "mix") and other["has_audio"]:
        tracks.append(f"{j}:a")
    a = tracks[0] if len(tracks) == 1 else (job.g.chain(tracks, "amix=inputs=2:duration=longest") if tracks else None)
    labels = job.p["labels"] or []
    spots = [(0.5, 0.06), (0.5, 0.56)] if portrait else [(0.25, 0.08), (0.75, 0.08)]
    for text, (x, y) in zip(labels, spots):
        job.text(0, job.duration, text, "label", x, y, 5, 0.05, box=True)
    return job.finish(v, a)


# ---------------------------------------------------------------- 11-20
@style(11, "UI / SaaS Product Launch Showcase", "16:9", crf=17, note="rounded, shadowed window on a gradient; "
       "zooms move to the feature being shown", params=dict(
           scale=P(0.84, "window size", 0.5, 1), radius=P(26, "corner radius, px", 0, 80),
           bg=P("0f172a-1e3a8a", "background gradient, two hex colors"), shadow=P(True, "drop shadow"),
           zooms=P(None, "[{t,duration,x,y,scale}] with x,y in 0..1 of the screen"), title=P("", "headline on top")))
def showcase(job):
    v, a = source(job, still=8)
    sw, sh = job.main["width"], job.main["height"]
    top = 0.09 if job.p["title"] else 0.0
    k = min(job.p["scale"] * job.w / sw, job.p["scale"] * (1 - top) * job.h / sh)
    fw, fh = even(sw * k), even(sh * k)
    screen = job.prep(v, job.main, fit="cover", size=(fw, fh))
    zooms = job.p["zooms"] or []
    if zooms:
        envs = [(smooth(f"(T-{float(z['t']):.3f})/0.7") + "*" +
                 smooth(f"({float(z['t']) + float(z.get('duration', 2.5)):.3f}-T)/0.7"), z) for z in zooms]
        zexpr = "1+" + "+".join(f"{float(z.get('scale', 1.6)) - 1:g}*{e}" for e, z in envs)
        cx = "0.5+" + "+".join(f"({float(z.get('x', 0.5)) - 0.5:g})*{e}" for e, z in envs)
        cy = "0.5+" + "+".join(f"({float(z.get('y', 0.5)) - 0.5:g})*{e}" for e, z in envs)
        screen = job.zoom(screen, zexpr, cx, cy)
    colours = job.p["bg"].split("-")
    if len(colours) != 2:
        raise UserError("bg must look like 0f172a-1e3a8a")
    bg = job.g.chain([], f"gradients=s={job.w}x{job.h}:c0=0x{colours[0]}:c1=0x{colours[1]}:x0=0:y0=0:x1={job.w}:y1={job.h}"
                     f":r={job.fps_s}:d={job.duration + 1:.3f}:speed=0.00001,format=yuv420p")
    r = int(min(job.p["radius"], fw // 3, fh // 3))
    mask = job.tmpdir() / "mask.pgm"
    corner = (f"255*clip({r}+0.5-hypot(max(max({r}-X,X-({fw - 1}-{r})),0),max(max({r}-Y,Y-({fh - 1}-{r})),0)),0,1)"
              if r else "255")
    proc = run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=white:s={fw}x{fh}:d=1", "-vf",
                f"format=gray,geq=lum='{corner}'", "-frames:v", "1", "-update", "1", str(mask)])
    if proc.returncode:
        raise UserError("could not build the window mask: " + proc.stderr[-300:])
    m = job.g.add_input(mask, "-loop", "1", "-framerate", job.fps_s)
    x, y = (job.w - fw) // 2, even((job.h * (1 + top) - fh) / 2)
    win_mask = job.g.chain([f"{m}:v"], "format=gray")
    if job.p["shadow"]:
        win_mask, sh_mask = job.g.chain([win_mask], "split", 2)
        alpha = job.g.chain([sh_mask], f"pad={fw + 120}:{fh + 120}:60:60:black,gblur=sigma=24,lutyuv=y=val*0.55")
        black = job.g.chain([], f"color=black:s={fw + 120}x{fh + 120}:r={job.fps_s},format=yuv420p")
        shadow = job.g.chain([black, alpha], "alphamerge")
        bg = job.g.chain([bg, shadow], f"overlay={x - 60}:{y - 40}:shortest=1")
    window = job.g.chain([screen, win_mask], "alphamerge")
    v = job.g.chain([bg, window], f"overlay={x}:{y}:shortest=1,setsar=1")
    job.text(0.2, job.duration, job.p["title"], "title", 0.5, 0.065, 5, 0.064)
    return job.finish(job.fx(v, "fade=t=in:d=0.4"), a)


@style(12, "Stop-Motion / Frame-Stepped Craft", "1:1", note="low frame rate with hand-made jitter and flicker",
       params=dict(fps=P(12, "frames per second", 6, 18), jitter=P(3, "position jitter, px", 0, 12),
                   flicker=P(0.02, "brightness flicker", 0, 0.08)))
def stop_motion(job):
    p = job.p
    j = int(p["jitter"])
    v, a = basic(job)
    if j:
        v = job.fx(v, f"scale={job.w + 4 * j}:{job.h + 4 * j}",
                   f"crop={job.w}:{job.h}:x='{2 * j}+(random(1)-0.5)*{2 * j}':y='{2 * j}+(random(2)-0.5)*{2 * j}'")
    v = job.fx(v, f"eq=brightness='(random(3)-0.5)*{2 * p['flicker']:g}':eval=frame" if p["flicker"] else "",
               "eq=saturation=1.18:contrast=1.06", "unsharp=5:5:0.6", "setsar=1")
    return job.finish(v, a)


@style(13, "ASMR / Tactile Macro Sensory", "9:16", -16, crf=17, afx=["highpass=f=30"],
       note="no noise reduction or compression, so texture survives", params=dict(
           zoom=P(0.06, "slow push-in", 0, 0.3), sharpen=P(0.8, "texture detail", 0, 2),
           warmth=P(0.03, "warm tint", -0.1, 0.1)))
def asmr(job):
    w = job.p["warmth"]
    v, a = basic(job, f"colorbalance=rm={w:g}:bm={-w:g}", f"unsharp=5:5:{job.p['sharpen']:g}", "eq=contrast=1.05")
    return job.finish(job.zoom(v, f"1.001+{job.p['zoom']:g}*T/{max(1, job.duration):.3f}"), a)


@style(14, "Investigative True-Crime / Noir", "16:9", -16, tune="grain", x264="fast", afx=["highpass=f=80"],
       params=dict(desat=P(0.85, "how monochrome", 0, 1), grain=P(8, "luma grain", 0, 30),
                   contrast=P(1.12, "contrast", 1, 1.5), letterbox=P(2.39, "bar ratio, 0 = off", 0, 3),
                   title=P("", "case title card at the start")))
def noir(job):
    v, a = basic(job, f"hue=s={1 - job.p['desat']:g}", f"eq=contrast={job.p['contrast']:g}",
                 "curves=all='0/0.015 0.15/0.09 0.5/0.47 0.85/0.88 1/0.97'", "vignette=PI/4", grain(job.p["grain"]))
    job.text(0.5, min(4, job.duration), job.p["title"], "title", 0.5, 0.5, 5, 0.075)
    return job.finish(v, a)


@style(15, "Sports Hype / Beat-Synced Montage", "9:16", -13, music_mode="lead", afx=["bass=g=3:f=110"],
       note="music leads; zoom hits on detected beats", params=dict(
           pulse=P(0.1, "zoom hit size", 0, 0.3), flash=P(True, "light flash on every 4th beat"),
           bpm=P(None, "force a tempo"), beats=P(None, "explicit beat times")))
def sports(job):
    v, a = basic(job, "eq=contrast=1.16:saturation=1.22", "cas=0.55")
    beats = beat_list(job)
    if job.p["flash"] and beats[::4]:
        v = job.fx(v, f"eq=brightness=0.13:enable='{gate(beats[::4], 0.07)}'")
    return job.finish(job.zoom(v, f"1.001+{job.p['pulse']:g}*min(1,{pulses(beats, 0.22)})"), a)


@style(16, "Cooking / Recipe Overhead Flow", "9:16", afx=["highpass=f=80"], note="appetising grade, timed step cards",
       params=dict(warmth=P(0.05, "warm tint", -0.1, 0.15), saturation=P(1.18, "saturation", 0.8, 1.6),
                   timelapse=P(1.0, "speed-up factor", 1, 8),
                   steps=P(None, "[{t,text,duration}] step cards, times on the source")))
def cooking(job):
    p = job.p
    v, a = source(job)
    speed = p["timelapse"]
    if speed > 1:
        job.time_map = [(0, job.main["duration"], 0, speed)]
        job.duration = job.main["duration"] / speed
        v = job.fx(v, f"setpts=(PTS-STARTPTS)/{speed:g}")
        if a:
            a = None if speed > 2.5 else job.g.chain([a], atempo_chain(speed))
    w = p["warmth"]
    v = job.fx(framed(job, v), f"colorbalance=rm={w:g}:bm={-w:g}:rh={w / 2:g}",
               f"eq=saturation={p['saturation']:g}:contrast=1.04", "unsharp=5:5:0.5")
    for n, step in enumerate(p["steps"] or [], 1):
        start = job.map_time(float(step["t"])) or 0
        number = str(n).translate(str.maketrans("0123456789", cap.FA_DIGITS)) if cap.is_rtl(step["text"]) else str(n)
        job.text(start, min(job.duration, start + float(step.get("duration", 3))), f"{number}. {step['text']}",
                 "label", 0.5, 0.74 if job.h > job.w else 0.86, 5, 0.056, box=True)
    return job.finish(v, a)


@style(17, "Architectural / Interior Walkthrough", "16:9", crf=17, note="two-pass stabilization",
       params=dict(stabilize=P(True, "remove hand shake (needs vidstab or falls back to deshake)"),
                   smoothing=P(20, "stabilization window, frames", 5, 60),
                   lens_k1=P(0.0, "lens correction; about -0.15 for action cameras", -0.4, 0.2)))
def architecture(job):
    v, a = source(job)
    if job.p["stabilize"] and not job.main.get("is_image"):
        if "vidstabdetect" in run(["ffmpeg", "-hide_banner", "-filters"]).stdout:
            trf = job.tmpdir() / "motion.trf"
            if job.analyzable(job.main):
                proc = run(["ffmpeg", "-v", "error", "-i", job.main["path"], "-an", "-vf",
                            f"vidstabdetect=shakiness=6:accuracy=12:result={filter_path(trf.as_posix())}", "-f", "null", "-"])
                if proc.returncode:
                    raise UserError("stabilization analysis failed: " + proc.stderr[-300:])
            v = job.fx(v, f"vidstabtransform=input={filter_path(trf.as_posix())}:smoothing={int(job.p['smoothing'])}"
                          ":optzoom=1:interpol=bicubic")
        else:
            v = job.fx(v, "deshake")
            job.warnings.append("vidstab not available; used the weaker deshake filter")
    k1 = job.p["lens_k1"]
    v = job.fx(framed(job, v), f"lenscorrection=k1={k1:g}:k2=0:i=bilinear" if k1 else "",
               "curves=all='0/0.01 0.25/0.27 0.75/0.77 1/0.99'", "eq=contrast=1.05:saturation=1.04", "unsharp=5:5:0.4")
    return job.finish(v, a)


@style(18, "Educational Whiteboard / Sketch Reveal", "16:9", -16, fit="contain", afx=["highpass=f=80"],
       note="starts as a pencil sketch and wipes into the real picture", params=dict(
           sketch=P(1.8, "seconds shown as a sketch", 0, 8), wipe=P(1.0, "wipe length, s", 0.2, 3),
           heading=P("", "heading written on top")))
def whiteboard(job):
    v, a = source(job, still=8)
    v = job.prep(v, job.main, color="white")
    wipe = min(job.p["wipe"], job.duration / 3)
    hold = min(job.p["sketch"], max(0.0, job.duration - wipe - 0.3))
    colour = job.fx(v, "eq=brightness=0.04:saturation=0.95", "unsharp=5:5:0.4", "format=yuv420p")
    if hold > 0:
        colour, pencil = job.g.chain([colour], "split", 2)
        # colour-dodge pencil drawing: the picture divided by its own blurred negative
        base, inv = job.g.chain([pencil], f"trim=0:{hold + wipe:.3f},setpts=PTS-STARTPTS,format=gray,split", 2)
        inv = job.g.chain([inv], f"negate,gblur=sigma={max(6, job.w / 130):.1f}")
        pencil = job.g.chain([base, inv], "blend=all_mode=dodge:shortest=1,curves=all='0/0 0.55/0.22 0.85/0.66 1/1',"
                             "unsharp=5:5:1.0,format=yuv420p,settb=AVTB")
        rest = job.g.chain([colour], f"trim=start={hold:.3f},setpts=PTS-STARTPTS,settb=AVTB")
        v = job.g.chain([pencil, rest], f"xfade=transition=wiperight:duration={wipe:.3f}:offset={hold:.3f}")
    else:
        v = colour
    job.text(0.2, job.duration, job.p["heading"], "name", 0.5, 0.085, 5, 0.064, box=True)
    return job.finish(v, a)


@style(19, "Meme / Irony Whip-Pan Edit", "9:16", crf=19, note="whip + blur + zoom hit at phrase starts",
       params=dict(blur=P(60, "horizontal blur, px", 0, 200), zoom=P(0.25, "zoom hit", 0, 0.6),
                   hit=P(0.28, "length of each whip, s", 0.1, 0.8),
                   whips=P(None, "times in seconds (default: phrase starts)")))
def meme(job):
    p = job.p
    v, a = basic(job, "eq=contrast=1.14:saturation=1.1")
    whips = [float(t) for t in p["whips"]] if p["whips"] else (job.speech_starts()[1:] or
                                                             [i * 3.0 for i in range(1, int(job.duration / 3) + 1)])
    whips = [t for t in whips if t < job.duration][:80]
    if whips:
        n, z = p["hit"], p["zoom"]
        env = balanced_sum([f"between(T,{t - n / 2:.3f},{t + n / 2:.3f})*sin(PI*(T-{t - n / 2:.3f})/{n:g})" for t in whips])
        swing = balanced_sum([f"between(T,{t - n / 2:.3f},{t + n / 2:.3f})*sin(2*PI*(T-{t - n / 2:.3f})/{n:g})"
                              + ("" if i % 2 == 0 else "*(-1)") for i, t in enumerate(whips)])
        v = job.zoom(v, f"1.001+{z:g}*({env})", f"0.5+{z / 2.4:g}*({swing})")
        if p["blur"]:
            v = job.fx(v, f"avgblur=sizeX={int(p['blur'])}:sizeY=1:"
                          f"enable='{gate([t - n * 0.3 for t in whips], n * 0.6)}'")
    return job.finish(v, a)


@style(20, "Luxury Brand Commercial (Minimalist)", "16:9", -16, crf=16, x264="slow", fade=0.8,
       params=dict(zoom=P(0.05, "slow push-in", 0, 0.2), desat=P(0.15, "desaturation", 0, 1),
                   letterbox=P(2.39, "bar ratio, 0 = off", 0, 3), title=P("", "brand line"),
                   title_at=P(1.2, "when the line appears, s", 0, 600)))
def luxury(job):
    v, a = basic(job, f"eq=contrast=1.07:saturation={1 - job.p['desat']:g}",
                 "curves=all='0/0.01 0.25/0.22 0.75/0.78 1/0.98'", "colorbalance=rh=0.02:bh=-0.02", "unsharp=3:3:0.4")
    v = job.zoom(v, f"1.001+{job.p['zoom']:g}*T/{max(1, job.duration):.3f}")
    job.text(min(job.p["title_at"], job.duration * 0.6), job.duration, job.p["title"], "title", 0.5, 0.79, 5, 0.055)
    return job.finish(v, a)


# ---------------------------------------------------------------- 21-30
@style(21, "Gaming Clutch / FOV Shake Edit", "16:9", crf=17, note="shake fires on loud moments",
       params=dict(amplitude=P(0.03, "shake distance", 0, 0.08), length=P(0.5, "seconds per shake", 0.1, 2),
                   rgb=P(True, "RGB split while shaking"), saturation=P(1.25, "saturation", 0.8, 1.8),
                   windows=P(None, "[[start,end]] (default: detected loud peaks)")))
def gaming(job):
    p = job.p
    v, a = basic(job, f"eq=saturation={p['saturation']:g}:contrast=1.08", "unsharp=5:5:0.5")
    if p["windows"]:
        windows = [(float(x), float(y)) for x, y in p["windows"]]
    else:
        peaks = detect.loud_peaks(job.main["path"]) if job.main["has_audio"] and job.analyzable(job.main) else []
        if not peaks:
            peaks = [float(t) for t in range(2, int(job.duration), 4)]
            job.warnings.append("no loud peaks found; shaking every 4 s (pass windows for exact moments)")
        windows = [(max(0, t - 0.05), t - 0.05 + p["length"]) for t in peaks]
    windows = [w for w in windows if w[0] < job.duration]
    if windows:
        env = balanced_sum([f"between(T,{x:.3f},{y:.3f})*(1-(T-{x:.3f})/{max(0.05, y - x):.3f})" for x, y in windows])
        amp = p["amplitude"]
        v = job.zoom(v, f"1.001+{2.4 * amp:g}*({env})", f"0.5+{amp:g}*({env})*sin(T*53)", f"0.5+{amp:g}*({env})*cos(T*41)")
        if p["rgb"]:
            on = "+".join(f"between(t,{x:.3f},{x + (y - x) * 0.6:.3f})" for x, y in windows[:60])
            v = job.fx(v, f"rgbashift=rh=8:bh=-8:edge=smear:enable='gt({on},0)'")
    return job.finish(v, a)


@style(22, "Newsroom / Ticker Data Broadcast", "16:9", -16, afx=["highpass=f=80"], note="headline, badge and crawl "
       "are Persian-safe", params=dict(headline=P("", "main headline"), ticker=P("", "crawling line"),
                                       badge=P("LIVE", "badge text, e.g. زنده; empty = none"),
                                       accent=P("e11d48", "accent color hex")))
def newsroom(job):
    p = job.p
    v, a = basic(job, "eq=contrast=1.04")
    tall = job.h > job.w
    top = 0.66 if tall else 0.79
    height = 0.11 if tall else 0.16
    v = job.fx(v, f"drawbox=x=0:y=ih*{top}:w=iw:h=ih*{height}:color=0x0b132b@0.93:t=fill",
               f"drawbox=x=0:y=ih*{top}:w=iw:h=ih*0.007:color=0x{p['accent']}:t=fill",
               f"drawbox=x=0:y=ih*{top + height * 0.6}:w=iw:h=ih*0.002:color=white@0.25:t=fill")
    if not (p["headline"] or p["ticker"]) and not job.spec.get("subtitles_ass"):
        job.warnings.append("style 22 has an empty bar: set params headline / ticker")
    rtl = cap.is_rtl(p["headline"] or p["ticker"])
    job.text(0.2, job.duration, p["headline"], "title", 0.97 if rtl else 0.03, top + height * 0.33, 6 if rtl else 4,
             0.046)
    job.text(0, job.duration, p["ticker"], "sub", 0.5, top + height * 0.81, 5, 0.035, extra="crawl")
    job.text(0, job.duration, p["badge"], "badge", 0.05 if rtl else 0.95, 0.08, 7 if rtl else 9, 0.038, box=True)
    job.caption_margin = 1 - top + 0.02
    return job.finish(v, a)


@style(23, "Street Interview / Man-on-the-Street", "9:16", preset="clean", highlight=True,
       afx=["highpass=f=120", "lowpass=f=12000"], note="name straps and captions; crop follows the face",
       params=dict(track=P(True, "follow the face"), denoise=P(True, "reduce street noise"),
                   lower_thirds=P(None, "[{t,name,role,duration}]")))
def street(job):
    v, a = basic(job, "eq=contrast=1.05:saturation=1.07", "unsharp=5:5:0.3", track=job.p["track"])
    for item in job.p["lower_thirds"] or []:
        start = float(item.get("t", 0.5))
        end = min(job.duration, start + float(item.get("duration", 3.5)))
        rtl = cap.is_rtl(item.get("name", ""))
        x, al = (0.93, 6) if rtl else (0.07, 4)
        job.text(start, end, item.get("name", ""), "name", x, 0.62, al, 0.06, box=True)
        job.text(start, end, item.get("role", ""), "sub", x, 0.675, al, 0.04, box=True)
    return job.finish(v, a)


@style(24, "Before-After Transformation Reveal", "4:5", needs="secondary_input", note="input = before, secondary = after",
       params=dict(transition=P("slideright", "reveal type", choices=["slideright", "slideleft", "wiperight", "wipeleft",
                                "fade", "circleopen", "fadewhite"]),
                   duration=P(0.8, "transition length, s", 0.1, 3), offset=P(None, "when it starts (default: end of before)"),
                   labels=P(["قبل", "بعد"], "labels for the two parts; [] = none")))
def reveal(job):
    other_path = job.spec.get("secondary_input")
    other = job.info(other_path, "secondary_input")
    i, j = job.g.add_input(job.spec["input"]), job.g.add_input(other_path)
    d1, d2 = job.main["duration"], other["duration"]
    td = min(job.p["duration"], d1 / 2, d2 / 2)
    offset = d1 - td if job.p["offset"] is None else float(job.p["offset"])
    if offset > d1 - td + 1e-6:
        job.warnings.append(f"offset {offset:g}s is past the end of 'before'; using {d1 - td:.2f}s")
    offset = max(0.0, min(offset, d1 - td))
    a_ = job.prep(f"{i}:v", job.main, xy=job.reframe(job.spec["input"], job.main))
    b_ = job.prep(f"{j}:v", other, xy=job.reframe(other_path, other))
    a_ = job.fx(a_, "format=yuv420p", "settb=AVTB")
    b_ = job.fx(b_, "format=yuv420p", "settb=AVTB")
    v = job.g.chain([a_, b_], f"xfade=transition={job.p['transition']}:duration={td:.3f}:offset={offset:.3f}")
    job.duration = offset + d2
    a = None
    if job.main["has_audio"] or other["has_audio"]:
        def track(idx, info, length):
            if info["has_audio"]:
                return job.g.chain([f"{idx}:a"], f"aresample=48000,aformat=channel_layouts=stereo,apad,atrim=0:{length:.3f}")
            return job.g.chain([], f"anullsrc=r=48000:cl=stereo,atrim=0:{length:.3f}")
        a = job.g.chain([track(i, job.main, offset + td), track(j, other, d2)], f"acrossfade=d={td:.3f}")
    labels = job.p["labels"] or []
    if len(labels) == 2:
        job.text(0, offset, labels[0], "label", 0.5, 0.08, 5, 0.06, box=True)
        job.text(offset + td, job.duration, labels[1], "cta", 0.5, 0.08, 5, 0.06, box=True)
    return job.finish(v, a)


@style(25, "Lo-Fi Study / Cozy Ambient Loop", "16:9", -18, crf=19, afx=["lowpass=f=5000"],
       note="seamless loop: the end is cross-faded into the start before repeating", params=dict(
           loop=P(None, "total length, s (default: clip length)"), seam=P(1.0, "cross-fade at the loop point, s", 0, 4),
           grain=P(5, "luma grain", 0, 25)))
def lofi(job):
    loop = float(job.p["loop"] or 0)
    d = job.main["duration"]
    path = job.spec["input"]
    seam = min(job.p["seam"], d / 4)
    if loop > d and seam > 0 and not job.main.get("is_image") and job.analyzable(job.main):
        unit = job.tmpdir() / "unit.mp4"
        # two separate inputs: ffmpeg's acrossfade stalls when both sides come from one split stream
        graph = (f"[0:v]fps={job.fps_s},setpts=PTS-STARTPTS,settb=AVTB[m];"
                 f"[1:v]fps={job.fps_s},setpts=PTS-STARTPTS,settb=AVTB[h];"
                 f"[m][h]xfade=transition=fade:duration={seam:.3f}:offset={d - 2 * seam:.3f}[v]")
        maps = ["-map", "[v]"]
        if job.main["has_audio"]:
            graph += f";[0:a][1:a]acrossfade=d={seam:.3f}[au]"
            maps += ["-map", "[au]"]
        proc = run(["ffmpeg", "-v", "error", "-y", "-ss", f"{seam:.3f}", "-i", path, "-t", f"{seam:.3f}", "-i", path,
                    "-filter_complex", graph, *maps, "-c:v", "libx264", "-crf", "12", "-preset", "veryfast",
                    "-c:a", "aac", "-b:a", "256k", str(unit)])
        if proc.returncode:
            raise UserError("could not build the seamless loop: " + proc.stderr[-300:])
        idx = job.g.add_input(unit, "-stream_loop", "-1", "-t", f"{loop:g}")
        v, a = f"{idx}:v", (f"{idx}:a" if job.main["has_audio"] else None)
        job.duration = loop
    else:
        v, a = source(job, loop=loop)
    v = job.fx(framed(job, v), "eq=saturation=0.8:gamma_r=1.05:brightness=-0.02:contrast=0.96",
               "colorbalance=rs=0.04:bs=0.05:rh=0.05:bh=-0.04", "vignette=PI/5", grain(job.p["grain"]))
    return job.finish(v, a)


@style(26, "Music Video Strobe & Shutter Sync", "16:9", music_mode="lead", note="flashes are capped at 3 per second "
       "(photosensitivity); warn viewers before publishing", params=dict(
           intensity=P(0.22, "flash brightness", 0, 0.45), hue_step=P(25, "hue change per flash, degrees", 0, 180),
           rgb=P(True, "RGB split on flashes"), bpm=P(None, "force a tempo"), beats=P(None, "explicit beat times")))
def strobe(job):
    p = job.p
    v, a = basic(job, "eq=contrast=1.12:saturation=1.15")
    picked, last = [], -1.0
    for b in beat_list(job):
        if b - last >= 0.34:
            picked.append(b)
            last = b
    if picked:
        if p["hue_step"]:
            count = balanced_sum([f"gte(t,{b:.3f})" for b in picked])
            v = job.fx(v, f"hue=h='{p['hue_step']:g}*mod({count},4)'")
        if p["intensity"]:
            v = job.fx(v, f"eq=brightness={p['intensity']:g}:enable='{gate(picked, 0.06)}'")
        if p["rgb"]:
            v = job.fx(v, f"rgbashift=rh=12:bh=-12:edge=smear:enable='{gate(picked, 0.12)}'")
    return job.finish(v, a)


@style(27, "Founder Story / Raw UGC Ad", "9:16", crf=20, preset="hormozi", highlight=True, afx=[],
       note="natural look, gentle punch-ins, end card", params=dict(
           punch=P(0.07, "zoom step between phrases", 0, 0.3), shot=P(3.5, "longest hold, s", 0.8, 12),
           denoise=P(True, "clean the voice"), cta=P("", "call-to-action over the last seconds"),
           cta_len=P(2.5, "end-card length, s", 1, 6)))
def ugc(job):
    v, a = basic(job, "eq=contrast=1.03:saturation=1.05:gamma=1.02", "unsharp=3:3:0.3", track=True)
    v = job.zoom(v, step_zoom(job.p["punch"], punch_times(job, job.p["shot"], True)), "0.5", "0.42")
    start = max(0, job.duration - job.p["cta_len"])
    job.text(start, job.duration, job.p["cta"], "cta", 0.5, 0.2, 5, 0.075, box=True)
    return job.finish(v, a)


@style(28, "Map & Timeline Animated History", "16:9", note="eased camera path over a still map with pins that stay "
       "attached; drawn routes need a motion-graphics tool", params=dict(
           keyframes=P(None, "[{t,x,y,zoom}] camera path, x,y in 0..1 of the framed map"),
           pan=P("ltr", "default path direction", choices=["ltr", "rtl"]),
           markers=P(None, "[{x,y,label,t}] pins on the map"), duration=P(10.0, "length for a still image, s", 1, 600)))
def history(job):
    p = job.p
    v, a = source(job, still=p["duration"])
    keys = p["keyframes"] or [{"t": 0, "x": 0.34, "y": 0.5, "zoom": 1.45}, {"t": job.duration, "x": 0.66, "y": 0.5, "zoom": 1.45}]
    if p["pan"] == "rtl" and not p["keyframes"]:
        keys[0]["x"], keys[1]["x"] = keys[1]["x"], keys[0]["x"]
    keys = sorted(keys, key=lambda k: float(k["t"]))
    deepest = max(float(k.get("zoom", 1.3)) for k in keys)
    over = min(2.0, max(1.0, deepest))  # work oversized so zooming stays sharp
    big = (even(job.w * over), even(job.h * over))
    v = job.prep(v, job.main, size=big)
    pins = []
    for m in p["markers"] or []:
        start = float(m.get("t", 0))
        pins.append(dict(start=start, end=job.duration, text="pin", shape="dot", role="cta", x=float(m["x"]),
                         y=float(m["y"]), align=5, size=0.018, box=False))
        if m.get("label"):
            pins.append(dict(start=start, end=job.duration, text=m["label"], role="label", x=float(m["x"]),
                             y=float(m["y"]) - 0.055, align=2, size=0.038, box=True))
    if pins:
        path = job.tmpdir() / "pins.ass"
        path.write_text(cap.overlay_ass(big[0], big[1], pins), encoding="utf-8-sig")
        v = job.fx(v, f"subtitles=filename={filter_path(path.as_posix())}:fontsdir={filter_path(cap.FONTS_DIR.as_posix())}")

    def path_expr(name, default):
        expr = f"{float(keys[0].get(name, default)):g}"
        for k0, k1 in zip(keys, keys[1:]):
            step = float(k1.get(name, default)) - float(k0.get(name, default))
            if step:
                span = max(0.05, float(k1["t"]) - float(k0["t"]))
                expr += f"+({step:g})*" + smooth(f"(T-{float(k0['t']):.3f})/{span:.3f}")
        return expr

    v = job.zoom(v, path_expr("zoom", 1.3), path_expr("x", 0.5), path_expr("y", 0.5))
    v = job.fx(v, f"scale={job.w}:{job.h}:flags=lanczos", "eq=saturation=0.92:contrast=1.05", "vignette=PI/6", "setsar=1")
    return job.finish(v, a)


@style(29, "3D Camera / Parallax Photo Depth", "9:16", note="input = photo; depth_input = grayscale depth map "
       "(white = near). Without one a ground-plane guess is used, which is only an approximation", params=dict(
           motion=P("circle", "camera move", choices=["circle", "horizontal", "dolly"]),
           strength=P(0.18, "depth effect", 0, 0.5), duration=P(6.0, "length, s", 1, 60),
           period=P(6.0, "seconds per cycle", 2, 30), depth_blur=P(4.0, "smooth depth edges", 0, 20)))
def parallax(job):
    p = job.p
    total = p["duration"]
    loop = ["-loop", "1", "-framerate", job.fps_s, "-t", f"{total:g}"]
    if not job.main.get("is_image"):
        raise UserError("style 29 needs a still photo as input")
    i = job.g.add_input(job.spec["input"], *loop)
    bw, bh = even(job.w * 1.08), even(job.h * 1.08)  # margin hides edge smear
    xy = job.reframe(job.spec["input"], job.main, size=(bw, bh))
    photo = job.fx(job.prep(f"{i}:v", job.main, fit="cover", xy=xy, size=(bw, bh)), "format=gbrp")
    depth_path = job.spec.get("depth_input")
    qw, qh = bw // 4, bh // 4
    if depth_path:
        depth_info = job.info(depth_path, "depth_input")
        if abs(depth_info["width"] / depth_info["height"] - job.main["width"] / job.main["height"]) > 0.03:
            job.warnings.append("depth map and photo have different shapes; they may not line up")
        j = job.g.add_input(depth_path, *loop)
        depth = job.prep(f"{j}:v", depth_info, fit="cover", size=(bw, bh), xy=xy)
    else:
        job.warnings.append("no depth_input: using a ground-plane guess (near at the bottom); results are approximate")
        depth = job.g.chain([], f"gradients=s={bw}x{bh}:c0=black:c1=white:x0=0:y0={bh // 4}:x1=0:y1={bh}"
                            f":r={job.fps_s}:d={total:g}:speed=0.00001")
    depth = job.fx(depth, "format=gray", f"scale={qw}:{qh}", f"gblur=sigma={p['depth_blur'] / 4 + 0.01:g}", "format=gbrp")
    k, per = p["strength"], p["period"]
    wave_x, wave_y = f"sin(2*PI*T/{per:g})", f"0.5*cos(2*PI*T/{per:g})"
    if p["motion"] == "horizontal":
        wave_y = "0"
    ex, ey = f"(r(X,Y)-128)*{k:g}*{wave_x}", f"(r(X,Y)-128)*{k:g}*{wave_y}"
    if p["motion"] == "dolly":
        ex = f"(r(X,Y)-128)*{k * 2:g}*(0.5-X/W)*(1-cos(2*PI*T/{per:g}))"
        ey = f"(r(X,Y)-128)*{k * 2:g}*(0.5-Y/H)*(1-cos(2*PI*T/{per:g}))"
    one, two = job.g.chain([depth], "split", 2)
    geq = lambda e: f"geq=r='128+{e}':g='128+{e}':b='128+{e}',scale={bw}:{bh},setsar=1,format=gbrp"
    xmap, ymap = job.g.chain([one], geq(ex)), job.g.chain([two], geq(ey))
    v = job.g.chain([photo, xmap, ymap], f"displace=edge=smear,crop={job.w}:{job.h},format=yuv420p")
    job.duration = total
    return job.finish(v, None)


@style(30, "Multi-Cam Director's Cut Master", "16:9", -16, crf=17, needs="secondary_input or secondary_inputs",
       afx=["highpass=f=80"], note="syncs cameras by their sound and cuts to whoever is speaking", params=dict(
           switching=P("speaker", "how to choose the camera", choices=["speaker", "interval"]),
           sync=P("auto", "align cameras by audio", choices=["auto", "none"]),
           min_shot=P(2.0, "shortest shot, s", 0.5, 20), shot=P(4.0, "shot length for interval mode, s", 0.5, 60),
           switches=P(None, "explicit [{t,cam}] list"), camera_offsets=P(None, "seconds to skip in each camera"),
           master_audio=P("mix", "'mix', 'cam0' or a path to a synced audio file")))
def multicam(job):
    p = job.p
    extra = job.spec.get("secondary_inputs") or ([job.spec["secondary_input"]] if job.spec.get("secondary_input") else [])
    if not extra:
        raise UserError("style 30 requires 'secondary_input' or 'secondary_inputs'")
    paths = [job.spec["input"], *extra]
    infos = [job.main] + [job.info(x, "secondary_input") for x in extra]
    hearing = all(i["has_audio"] and job.analyzable(i) for i in infos)
    offs = [float(x) for x in (p["camera_offsets"] or [])]
    if not offs and p["sync"] == "auto" and hearing:
        offs, scores = detect.sync_offsets(paths)
        job.warnings.append(f"cameras synced by audio: offsets {offs}s, match {scores}")
        if min(scores) < 0.25:
            job.warnings.append("audio sync match is weak; verify lip sync or set camera_offsets")
    offs += [0.0] * (len(paths) - len(offs))
    total = min(i["duration"] - o for i, o in zip(infos, offs))
    if total <= 0:
        raise UserError("camera offsets leave no overlapping footage")
    job.duration = total
    layers, indexes = [], []
    for path, info, off in zip(paths, infos, offs):
        idx = job.g.add_input(path)
        indexes.append(idx)
        trimmed = job.g.chain([f"{idx}:v"], f"trim=start={off:.3f}:duration={total:.3f},setpts=PTS-STARTPTS")
        layers.append(job.prep(trimmed, info, xy=job.reframe(path, info)))
    switches = p["switches"]
    if not switches and p["switching"] == "speaker" and hearing:
        switches = detect.speaker_switches(paths, offs, total, p["min_shot"])
        if len(switches) < 2:
            job.warnings.append("no speaker changes detected; using interval switching")
            switches = None
    if not switches:
        switches = [{"t": n * p["shot"], "cam": n % len(paths)} for n in range(int(total / p["shot"]) + 1)]
    switches = sorted(switches, key=lambda s: float(s["t"]))
    spans: dict[int, list[str]] = {}
    for n, sw in enumerate(switches):
        cam = int(sw["cam"])
        if not 0 <= cam < len(paths):
            raise UserError(f"switch refers to camera {cam}; only 0..{len(paths) - 1} exist")
        end = float(switches[n + 1]["t"]) if n + 1 < len(switches) else total + 1
        spans.setdefault(cam, []).append(f"gte(t,{float(sw['t']):.3f})*lt(t,{end:.3f})")
    v = layers[0]
    for cam in range(1, len(paths)):
        v = job.g.chain([v, layers[cam]], f"overlay=enable='gt({balanced_sum(spans.get(cam, []))},0)':shortest=1")
    master = p["master_audio"]

    def cam_audio(n):
        return job.g.chain([f"{indexes[n]}:a"], f"atrim=start={offs[n]:.3f}:duration={total:.3f},asetpts=PTS-STARTPTS,"
                           "aresample=48000,aformat=channel_layouts=stereo")

    a = None
    if master == "cam0":
        a = cam_audio(0) if job.main["has_audio"] else None
    elif master == "mix":
        tracks = [cam_audio(n) for n, i in enumerate(infos) if i["has_audio"]]
        if tracks:
            a = tracks[0] if len(tracks) == 1 else job.g.chain(tracks, f"amix=inputs={len(tracks)}:duration=longest")
    else:
        job.info(master, "master_audio")
        a = f"{job.g.add_input(master)}:a"
    return job.finish(v, a)
