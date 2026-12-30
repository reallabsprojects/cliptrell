"""Presets 31-50, composed from the shared primitives. Missing footage or models give a labelled fallback."""
from __future__ import annotations

from pathlib import Path

import captions as cap
import detect
import models
from captionfx import WHITE, YELLOW, drawing, rounded, subject_top
from common import FONTS_DIR, FULL_MASK, UserError, atempo_chain, balanced_sum, filter_path, probe
from engine import Job, P, even, smooth
from styles import STYLES, basic, framed, grain, gate, multicam, punch_times, source, style


def parse_range(value, name: str) -> list[float] | None:
    if value in (None, ""):
        return None
    try:
        a, b = value.split("-") if isinstance(value, str) else value
        a, b = float(a), float(b)
    except (ValueError, TypeError):
        raise UserError(f"{name} must be 'start-end' or [start, end]")
    if b <= a:
        raise UserError(f"{name}: end must be after start")
    return [a, b]


def framing(job: Job, v: str, shots: list[tuple]) -> str:
    """Piecewise-constant framing: [(time, zoom, centre_x, centre_y)]."""
    def steps(i):
        expr = [f"{shots[0][i]:g}"]
        for prev, cur in zip(shots, shots[1:]):
            if cur[i] != prev[i]:
                expr.append(f"({cur[i] - prev[i]:g})*gte(T,{cur[0]:.3f})")
        return balanced_sum(expr)
    return job.zoom(v, steps(1), steps(2), steps(3))


def burn(job: Job, v: str, events: list[str], name: str = "layer") -> str:
    """Burn vector drawings and text (canvas coordinates) onto a stream."""
    if not events:
        return v
    path = job.tmpdir() / f"{name}{job.g.n}.ass"
    size = int(min(job.w, job.h) * 0.045)
    styles = [cap.style_line("Cap", "Vazirmatn", size, -1, 2, 1, 5, 0, 0, 0),
              cap.style_line("Draw", "Vazirmatn", size, 0, 0, 1, 7, 0, 0, 0)]
    path.write_text(cap.header(job.w, job.h, styles) + "\n".join(events) + "\n", encoding="utf-8-sig")
    return job.fx(v, f"subtitles=filename={filter_path(path.as_posix())}:fontsdir={filter_path(FONTS_DIR.as_posix())}")


def txt(job: Job, a, b, x, y, text, size=0.045, colour=WHITE, align=5, extra="", layer=3) -> str:
    """Text event; x, y and size are canvas fractions."""
    px = int(min(job.w, job.h) * size)
    return cap.event(a, b, "Cap", f"{{\\an{align}\\pos({int(job.w * x)},{int(job.h * y)})\\fs{px}\\1c{colour}&"
                     f"\\fad(120,100){extra}}}{cap.mark(cap.normalize(str(text)))}", layer)


def box(job: Job, a, b, x0, y0, x1, y1, fill="&H00301810", alpha="30", radius=18, extra="", layer=1) -> str:
    path = rounded(job.w * x0, job.h * y0, job.w * x1, job.h * y1, radius * job.w / 1080)
    return drawing(a, b, path, f"\\1c{fill}&\\1a&H{alpha}&\\bord0\\shad0\\fad(150,100){extra}", layer)


def matte_of(job: Job, xy, size=None) -> str | None:
    """Subject mask aligned with the framed video, or None (with the reason in warnings)."""
    if job.dry or not job.analyzable(job.main):
        return None
    try:
        out = job.tmpdir() / "matte.mp4"
        if models.matte_video(job.main["path"], out) < 0.2:
            raise UserError("no clear subject found")
    except UserError as exc:
        job.warnings.append(f"fallback (no subject mask): {exc}")
        return None
    job.matte_path = out
    i = job.g.add_input(out)
    return job.fx(job.prep(f"{i}:v", probe(out), fit="cover", xy=xy, size=size), FULL_MASK)


def cover(job: Job):
    v, a = source(job)
    xy = job.reframe(job.spec.get("input"), job.main)
    return job.prep(v, job.main, xy=xy), a, xy


def rounded_tile(job: Job, label: str, w: int, h: int, radius: int) -> str:
    path = job.tmpdir() / f"tile{job.g.n}.ass"
    path.write_text(cap.header(w, h, [cap.style_line("Draw", "Vazirmatn", 20, 0, 0, 1, 7, 0, 0, 0)])
                    + drawing(0, job.duration + 2, rounded(0, 0, w, h, radius), "\\1c&H00FFFFFF&\\bord0\\shad0") + "\n",
                    encoding="utf-8-sig")
    mask = job.g.chain([], f"color=c=black:s={w}x{h}:r={job.fps_s}:d={job.duration + 1:.3f},"
                       f"subtitles=filename={filter_path(path.as_posix())},{FULL_MASK}")
    return job.g.chain([label, mask], "alphamerge")


def canvas(job: Job, colour: str, texture: float = 0) -> str:
    noise = f",noise=alls={texture:g}:allf=u,gblur=sigma=0.7" if texture else ""
    return job.g.chain([], f"color=c=0x{colour}:s={job.w}x{job.h}:r={job.fps_s}:d={job.duration:.3f}{noise},format=yuv420p")


def pieces(job: Job, v: str, a: str | None, parts: list[tuple]) -> tuple[str, str | None]:
    """Cut and re-join source ranges [(start, end, speed)] with sound; sets the caption time map."""
    n = len(parts)
    g = job.g
    vs = g.chain([v], f"split={n}", n) if n > 1 else [v]
    au = (g.chain([a], f"asplit={n}", n) if n > 1 else [a]) if a else []
    pads, total, job.time_map = [], 0.0, []
    for i, (s, e, speed) in enumerate(parts):
        length = (e - s) / speed
        pads.append(g.chain([vs[i]], f"trim={s:.3f}:{e:.3f},setpts=(PTS-STARTPTS)/{speed:g},fps={job.fps_s},"
                            f"tpad=stop_mode=clone:stop_duration=0.2,trim=0:{length:.4f}"))
        if a:
            tempo = atempo_chain(speed) + "," if speed != 1 else ""
            pads.append(g.chain([au[i]], f"atrim={s:.3f}:{e:.3f},asetpts=PTS-STARTPTS,{tempo}apad,atrim=0:{length:.4f},"
                                f"afade=t=in:d=0.01,afade=t=out:st={max(0, length - 0.01):.4f}:d=0.01"))
        job.time_map.append((s, e, total, speed))
        total += length
    job.duration = total
    if a:
        out = g.chain(pads, f"concat=n={n}:v=1:a=1", 2)
        return out[0], out[1]
    return g.chain(pads, f"concat=n={n}:v=1:a=0"), None


# ---------------------------------------------------------------- 31-35
@style(31, "Dopamine Cut", "9:16", afx=["highpass=f=80"], note="framing changes on every beat of speech",
       params=dict(cut_every=P(1.2, "seconds between framing changes", 0.5, 5), zoom=P(0.22, "tight framing", 0, 0.5)))
def dopamine(job):
    v, a = basic(job, "eq=contrast=1.08:saturation=1.18", track=True)
    z = 1.001 + job.p["zoom"]
    looks = [(1.001, .5, .45), (z, .5, .40), (1 + job.p["zoom"] * .8, .42, .45), (z, .58, .42)]
    times = [0.0] + punch_times(job, job.p["cut_every"], True)
    v = framing(job, v, [(t, *looks[i % 4]) for i, t in enumerate(times)])
    pops = times[2::5]
    if pops:
        v = job.fx(v, f"eq=saturation=1.5:enable='{gate(pops, 0.25)}'")
    return job.finish(v, a)


@style(32, "Pattern Interrupt", "9:16", note="timed layout changes: full, tight, framed card",
       params=dict(cut_every=P(3.0, "seconds per layout", 1, 10), zoom=P(0.2, "tight framing", 0, 0.5)))
def pattern(job):
    v, a = basic(job, "eq=contrast=1.05", track=True)
    n, step = int(job.duration / job.p["cut_every"]) + 1, job.p["cut_every"]
    v = framing(job, v, [(i * step, 1 + job.p["zoom"] if i % 3 == 1 else 1.001, .5, .42 if i % 3 == 1 else .5)
                         for i in range(n)])
    cards = [i * step for i in range(n) if i % 3 == 2]
    if cards:
        base, small = job.g.chain([v], "split", 2)
        bg, fg = job.g.chain([base], "split", 2)
        bg = job.fx(bg, f"boxblur={job.w // 40}:2", "eq=brightness=-0.12")
        tw, th = even(job.w * .82), even(job.h * .76)
        tile = rounded_tile(job, job.fx(small, f"scale={tw}:{th}"), tw, th, job.w // 20)
        card = job.g.chain([bg, tile], f"overlay={(job.w - tw) // 2}:{(job.h - th) // 2}:shortest=1,format=yuv420p")
        v = job.g.chain([fg, card], f"overlay=enable='{gate(cards, step)}'")
    return job.finish(v, a)


@style(33, "Result First", "9:16", needs="result range", note="opens on the payoff, then plays from the start; "
       "without a range nothing is reordered", params=dict(
           result=P(None, "'start-end' seconds of the payoff"), label=P("نتیجه", "teaser label"),
           headline=P("", "card used when there is no result range")))
def result_first(job):
    v, a = source(job)
    rng = parse_range(job.p["result"], "result")
    d = job.main["duration"]
    if rng:
        v, a = pieces(job, v, a, [(rng[0], min(rng[1], d), 1.0), (0.0, d, 1.0)])
        teaser = min(rng[1], d) - rng[0]
        job.text(0, teaser, job.p["label"], "cta", 0.5, 0.12, 5, 0.07, box=True)
    else:
        job.warnings.append("fallback: no result range given, so the order is unchanged (only a headline card)")
        job.text(0.2, min(2.5, job.duration), job.p["headline"], "label", 0.5, 0.14, 5, 0.06, box=True)
    return job.finish(job.fx(framed(job, v), "eq=contrast=1.06:saturation=1.1"), a)


@style(34, "Microdrama", "9:16", afx=["highpass=f=80"], note="three acts: hook, tension, resolution",
       params=dict(zoom=P(0.12, "push", 0, 0.3), acts=P(None, "three short act titles")))
def microdrama(job):
    v, a = basic(job)
    one, two = job.duration / 3, job.duration * 2 / 3
    v = job.fx(v, f"eq=contrast=1.18:saturation=1.15:enable='lt(t,{one:.3f})'",
               f"colorbalance=rs=-0.1:bs=0.14:rm=-0.04:bm=0.06:enable='between(t,{one:.3f},{two:.3f})'",
               f"colorbalance=rm=0.08:bm=-0.07:rh=0.04:enable='gte(t,{two:.3f})'")
    z = job.p["zoom"]
    v = job.zoom(v, f"1.001+{z:g}*lt(T,{one:.3f})+{z:g}*between(T,{one:.3f},{two:.3f})*(T-{one:.3f})/{one:.3f}", "0.5", "0.42")
    for i, title in enumerate((job.p["acts"] or [])[:3]):
        job.text(i * one + 0.15, i * one + min(2.0, one), title, "label", 0.5, 0.13, 5, 0.055, box=True)
    return job.finish(job.fx(v, "vignette=PI/5"), a)


@style(35, "Authentic UGC", "9:16", afx=["highpass=f=80"], note="natural rhythm, restrained graphics",
       params=dict(sway=P(0.006, "hand-held sway", 0, 0.02), handle=P("", "account handle shown small")))
def authentic(job):
    v, a = basic(job, "eq=saturation=1.03:gamma=1.02", track=True)
    s = job.p["sway"]
    if s:
        v = job.zoom(v, f"1.001+{3 * s:g}", f"0.5+{s:g}*sin(T*2.3)+{s / 2:g}*sin(T*5.1)", f"0.5+{s:g}*sin(T*3.1)")
    job.text(0, job.duration, job.p["handle"], "osd", 0.07, 0.06, 7, 0.038)
    return job.finish(v, a)


# ---------------------------------------------------------------- 36-40
@style(36, "Surreal Transition", "9:16", needs="secondary_input", note="an iris opens from the subject's face into "
       "the next scene", params=dict(length=P(0.9, "transition length, s", 0.3, 2), at=P(None, "when it starts, s")))
def surreal(job):
    v, a = source(job)
    faces = detect.faces(job.main["path"]) if job.analyzable(job.main) else None
    cx, cy = (int(job.w * 0.5), int(job.h * 0.4))
    other_path = job.spec.get("secondary_input")
    first = job.fx(framed(job, v), "format=gbrp", "settb=AVTB")
    if other_path:
        other = job.info(other_path, "secondary_input")
        j = job.g.add_input(other_path)
        second = job.fx(job.prep(f"{j}:v", other), "format=gbrp", "settb=AVTB")
        length = min(job.p["length"], job.main["duration"] / 2, other["duration"] / 2)
        offset = float(job.p["at"]) if job.p["at"] is not None else job.main["duration"] - length
        offset = max(0.0, min(offset, job.main["duration"] - length))
        job.duration = offset + other["duration"]
    else:
        job.warnings.append("fallback: no second scene, so the clip is only revealed from a blurred copy of itself")
        first, second = job.g.chain([first], "split", 2)
        first = job.fx(first, "gblur=sigma=22", "lutrgb=r=val*0.5:g=val*0.5:b=val*0.5")
        length, offset = job.p["length"], 0.0
    if faces:
        near = min(faces, key=lambda f: abs(f[0] - offset))
        cx, cy = int(near[1] * job.w), int(near[2] * job.h)
    radius = int((job.w ** 2 + job.h ** 2) ** 0.5)
    expr = f"if(lt(hypot(X-{cx},Y-{cy}),(1-P)*(1-P)*{radius}),B,A)"
    out = job.g.chain([first, second], f"xfade=transition=custom:duration={length:.3f}:offset={offset:.3f}:expr='{expr}'")
    if a and other_path:
        def track(label, has, dur):
            if has:
                return job.g.chain([label], f"aresample=48000,aformat=channel_layouts=stereo,apad,atrim=0:{dur:.3f}")
            return job.g.chain([], f"anullsrc=r=48000:cl=stereo,atrim=0:{dur:.3f}")
        a = job.g.chain([track(a, True, offset + length), track(f"{j}:a", other["has_audio"], other["duration"])],
                        f"acrossfade=d={length:.3f}")
    return job.finish(job.fx(out, "format=yuv420p"), a)


@style(37, "Cinematic J/L Cuts", "16:9", needs="secondary_input", fade=0.3, note="dialogue leads (J) or trails (L) "
       "the picture cut", params=dict(cut=P("J", "J = next sound first, L = previous sound stays", choices=["J", "L"]),
                                      offset=P(0.6, "sound lead or lag, s", 0.1, 2), letterbox=P(2.39, "bars", 0, 3)))
def jl_cut(job):
    v, a = source(job)
    other_path = job.spec.get("secondary_input")
    grade = "colorbalance=rs=-0.04:bs=0.05:rh=0.05:bh=-0.05,eq=contrast=1.06:saturation=0.95"
    if not other_path:
        job.warnings.append("fallback: one clip only, so there is no J/L cut (grade and bars only)")
        return job.finish(job.fx(framed(job, v), grade), a)
    other = job.info(other_path, "secondary_input")
    j = job.g.add_input(other_path)
    d1, d2 = job.main["duration"], other["duration"]
    off = min(job.p["offset"], d1 / 3, d2 / 3)
    lead = off if job.p["cut"] == "J" else 0.0
    lag = off if job.p["cut"] == "L" else 0.0
    first = job.fx(framed(job, v), f"trim=0:{d1 - lag:.3f}", "setpts=PTS-STARTPTS", "settb=AVTB")
    second = job.fx(job.prep(f"{j}:v", other), f"trim=start={lead:.3f}", "setpts=PTS-STARTPTS", "settb=AVTB")
    out = job.g.chain([first, second], "concat=n=2:v=1:a=0")

    def track(label, has, start, end):
        length = end - start
        if has:
            return job.g.chain([label], f"atrim={start:.3f}:{end:.3f},asetpts=PTS-STARTPTS,aresample=48000,"
                               f"aformat=channel_layouts=stereo,apad,atrim=0:{length:.3f},afade=t=in:d=0.02,"
                               f"afade=t=out:st={max(0, length - 0.02):.3f}:d=0.02")
        return job.g.chain([], f"anullsrc=r=48000:cl=stereo,atrim=0:{length:.3f}")

    sound = None
    if job.main["has_audio"] or other["has_audio"]:
        sound = job.g.chain([track(a, job.main["has_audio"], 0, d1 - lead),
                             track(f"{j}:a", other["has_audio"], lag, d2)], "concat=n=2:v=0:a=1")
    job.duration = d1 + d2 - off
    return job.finish(job.fx(out, grade), sound)


@style(38, "Documentary Evidence", "16:9", -16, afx=["highpass=f=80"], note="attributed source cards; only "
       "sources you supply are shown", params=dict(sources=P(None, "[{t,duration,title,source,date}]")))
def evidence(job):
    v, a = basic(job, "eq=saturation=0.88:contrast=1.08", "vignette=PI/6")
    cards = job.p["sources"] or []
    if not cards:
        job.warnings.append("fallback: no sources supplied, so no card is drawn (sources are never invented)")
    events = []
    for c in cards:
        if not (c.get("title") and c.get("source")):
            raise UserError("every source card needs a title and a source")
        t = float(c.get("t", 0.5))
        end = min(job.duration, t + float(c.get("duration", 4)))
        events += [box(job, t, end, .04, .70, .60, .90, "&H00F2F6F8", "08"),
                   box(job, t, end, .04, .70, .048, .90, "&H000000E0", "00", 4, layer=2),
                   txt(job, t, end, .07, .76, c["title"], .042, "&H00101010", 4, "\\bord0\\shad0"),
                   txt(job, t, end, .07, .85, f"{c['source']}  •  {c.get('date', '')}".strip(" •"), .030,
                       "&H00555555", 4, "\\bord0\\shad0")]
    return job.finish(burn(job, v, events), a)


@style(39, "Active Speaker Multicam", "16:9", -16, needs="secondary_input or secondary_inputs", afx=["highpass=f=80"],
       note="real camera files only; cuts to whoever is speaking, with name tags", params=dict(
           switching=P("speaker", "camera choice", choices=["speaker", "interval"]),
           sync=P("auto", "align by sound", choices=["auto", "none"]), min_shot=P(1.8, "shortest shot, s", 0.5, 20),
           shot=P(4.0, "interval length, s", 0.5, 60), switches=P(None, "explicit [{t,cam}]"),
           camera_offsets=P(None, "seconds to skip per camera"), master_audio=P("mix", "'mix', 'cam0' or a file"),
           names=P(None, "one name per camera")))
def active_multicam(job):
    if not (job.spec.get("secondary_input") or job.spec.get("secondary_inputs")):
        raise UserError("style 39 needs real extra camera files; a crop of one camera is not multicam")
    names = job.p["names"] or []
    if names and job.p["switches"]:
        for sw in job.p["switches"]:
            cam = int(sw["cam"])
            if cam < len(names):
                job.text(float(sw["t"]), float(sw["t"]) + 2.5, names[cam], "name", 0.05, 0.86, 4, 0.045, box=True)
    elif names:
        job.warnings.append("name tags are drawn only with explicit switches (speaker order is not guessed)")
    return multicam(job)


@style(40, "Invisible Edit", "16:9", -16, afx=["highpass=f=80"], note="continuity-first: only long pauses go, "
       "hidden by very short dissolves", params=dict(max_pause=P(0.7, "pauses longer than this are cut, s", 0.3, 3),
                                                   blend=P(0.1, "dissolve length, s", 0.04, 0.4)))
def invisible(job):
    path = job.spec.get("input")
    spans = []
    if job.main["has_audio"] and job.analyzable(job.main):
        spans, _ = detect.speech_spans(path, min_silence=job.p["max_pause"], pad=0.15)
    if len(spans) < 2:
        job.warnings.append("no long pauses found; nothing was cut")
        v, a = source(job)
        return job.finish(framed(job, v), a)
    # one input per kept piece: ffmpeg's xfade can stall and drop frames on branches split from one stream
    g, td = job.g, job.p["blend"]
    xy = job.reframe(path, job.main)
    vp, ap = [], []
    for s, e in spans:
        i = g.add_input(path, "-ss", f"{s:.3f}", "-t", f"{e - s:.3f}")
        piece = g.chain([f"{i}:v"], "setpts=PTS-STARTPTS")
        vp.append(job.fx(job.prep(piece, job.main, xy=xy), "format=yuv420p", "settb=AVTB"))
        ap.append(g.chain([f"{i}:a"], f"asetpts=PTS-STARTPTS,aresample=48000,aformat=channel_layouts=stereo,"
                                      f"apad,atrim=0:{e - s:.4f}"))
    out, snd, total = vp[0], ap[0], spans[0][1] - spans[0][0]
    job.time_map = [(spans[0][0], spans[0][1], 0.0, 1.0)]
    for n in range(1, len(spans)):
        s, e = spans[n]
        out = g.chain([out, vp[n]], f"xfade=transition=fade:duration={td:.3f}:offset={total - td:.3f}")
        snd = g.chain([snd, ap[n]], f"acrossfade=d={td:.3f}")
        job.time_map.append((s, e, total - td, 1.0))
        total += e - s - td
    job.duration = total
    return job.finish(out, snd)


# ---------------------------------------------------------------- 41-45
@style(41, "Spatial Depth", "9:16", note="subject and background move as separate layers (needs the matte model)",
       params=dict(zoom=P(0.1, "layer separation", 0, 0.25), headline=P("", "title placed behind the subject")))
def spatial(job):
    v, a, xy = cover(job)
    mask = matte_of(job, xy)
    z = job.p["zoom"]
    push = f"1.001+{z:g}*T/{max(1, job.duration):.3f}"
    if mask is None:
        back, front = job.g.chain([v], "split", 2)
        back = job.fx(back, f"boxblur={job.w // 36}:2", "eq=brightness=-0.15")
        tw, th = even(job.w * .86), even(job.h * .78)
        front = rounded_tile(job, job.fx(front, f"scale={tw}:{th}"), tw, th, job.w // 18)
        v = job.g.chain([back, front], f"overlay={(job.w - tw) // 2}:{(job.h - th) // 2}:shortest=1,format=yuv420p")
        job.text(0.3, job.duration, job.p["headline"], "title", 0.5, 0.07, 5, 0.06)
        return job.finish(v, a)
    back, front = job.g.chain([v], "split", 2)
    back = job.zoom(job.fx(back, "gblur=sigma=14", "eq=brightness=-0.1:saturation=0.8"), f"1.001+{2 * z:g}-{2 * z:g}*T/{max(1, job.duration):.3f}")
    if job.p["headline"]:  # place it where the subject's head will cover its lower part
        x, y_ = xy
        framing_chain = (f"fps={job.fps_s},scale=iw*sar:ih,setsar=1,scale={job.w}:{job.h}:force_original_aspect_ratio="
                         f"increase:force_divisible_by=2,crop={job.w}:{job.h}:x='{x}':y='{y_}'")
        tops = [subject_top(job.matte_path, job.duration * k, job.h, 0.25, 0.75, pre=framing_chain)
                for k in (0.1, 0.3, 0.5, 0.7, 0.9)]
        tops = [t for t in tops if t is not None]
        head = min(tops) if tops else None  # above the highest the subject gets, so the title is never fully hidden
        size_px = 0.17 * min(job.w, job.h)  # centre just above the head so the lower third hides behind it
        y = min(0.6, max(0.12, ((head - 0.18 * size_px) / job.h) if head is not None else 0.2))
        back = burn(job, back, [txt(job, 0, job.duration, .5, y, job.p["headline"], .17, YELLOW, extra="\\bord6")])
    front = job.zoom(front, push, "0.5", "0.6")
    mask = job.zoom(job.fx(mask, "format=yuv420p"), push, "0.5", "0.6")
    front = job.g.chain([front, job.fx(mask, FULL_MASK)], "alphamerge")
    return job.finish(job.g.chain([back, front], "overlay=shortest=1,format=yuv420p"), a)


@style(42, "Tactical Slow Motion", "16:9", note="freeze with a marker on the action, then slow motion",
       params=dict(impact=P(None, "source time, s (default: motion peak)"), freeze=P(0.7, "freeze length, s", 0, 2),
                   slow=P(0.4, "slow speed", 0.2, 1), slow_len=P(1.2, "source seconds slowed", 0.3, 6),
                   x=P(0.5, "marker x", 0, 1), y=P(0.5, "marker y", 0, 1), note=P("", "label beside the marker")))
def tactical(job):
    v, a = source(job)
    d = job.main["duration"]
    p = job.p
    hit = float(p["impact"]) if p["impact"] is not None else (
        detect.motion_peak(job.main["path"]) if job.analyzable(job.main) else d / 2)
    hit = min(max(0.2, hit), d - 0.3)
    end = min(d, hit + p["slow_len"])
    v = framed(job, v)
    parts = [(0.0, hit, 1.0), (hit, end, p["slow"])] + ([(end, d, 1.0)] if d - end > 0.1 else [])
    v, a = pieces(job, v, a, parts)
    hold = p["freeze"]
    if hold > 0:
        head, tail = job.g.chain([v], "split", 2)
        head = job.fx(head, f"trim=0:{hit:.3f}", "setpts=PTS-STARTPTS", f"tpad=stop_mode=clone:stop_duration={hold:g}")
        tail = job.fx(tail, f"trim=start={hit:.3f}", "setpts=PTS-STARTPTS")
        v = job.g.chain([head, tail], "concat=n=2:v=1:a=0")
        if a:
            one, two = job.g.chain([a], "asplit", 2)
            one = job.g.chain([one], f"atrim=0:{hit:.3f},asetpts=PTS-STARTPTS,aformat=channel_layouts=stereo,aresample=48000,apad=pad_dur={hold:g}")
            two = job.g.chain([two], f"atrim=start={hit:.3f},asetpts=PTS-STARTPTS,aformat=channel_layouts=stereo,aresample=48000")
            a = job.g.chain([one, two], "concat=n=2:v=0:a=1")
        job.time_map = [(s0, s1, out + (hold if out >= hit - 1e-6 else 0), sp) for s0, s1, out, sp in job.time_map]
        job.duration += hold
        cx, cy, r = int(job.w * p["x"]), int(job.h * p["y"]), int(min(job.w, job.h) * 0.09)
        ring = (f"m {cx} {cy - r} b {cx + r * 55 // 100} {cy - r} {cx + r} {cy - r * 55 // 100} {cx + r} {cy} "
                f"b {cx + r} {cy + r * 55 // 100} {cx + r * 55 // 100} {cy + r} {cx} {cy + r} "
                f"b {cx - r * 55 // 100} {cy + r} {cx - r} {cy + r * 55 // 100} {cx - r} {cy} "
                f"b {cx - r} {cy - r * 55 // 100} {cx - r * 55 // 100} {cy - r} {cx} {cy - r}")
        events = [drawing(hit, hit + hold, ring, f"\\1a&HFF&\\3c{YELLOW}&\\bord7\\shad0\\fad(100,80)", 2)]
        if p["note"]:
            events.append(txt(job, hit, hit + hold, p["x"], min(0.92, p["y"] + 0.14), p["note"], .05, YELLOW))
        v = burn(job, v, events)
    return job.finish(job.fx(v, "eq=contrast=1.1:saturation=1.1"), a)


@style(43, "2D Editorial Motion", "16:9", -16, afx=["highpass=f=80"], note="animated circles, leader lines and "
       "labels on the points you give", params=dict(callouts=P(None, "[{t,duration,x,y,text}]")))
def editorial(job):
    v, a = basic(job, "eq=saturation=0.95:contrast=1.06")
    items = job.p["callouts"] or []
    if not items:
        job.warnings.append("fallback: no callouts supplied, so nothing is annotated")
    events = []
    for c in items:
        t, x, y = float(c.get("t", 0.5)), float(c.get("x", 0.5)), float(c.get("y", 0.5))
        end = min(job.duration, t + float(c.get("duration", 3)))
        px, py, r = int(job.w * x), int(job.h * y), int(min(job.w, job.h) * 0.06)
        side = -1 if x > 0.55 else 1
        lx, ly = min(max(x + side * 0.2, 0.16), 0.84), min(max(y - 0.18, 0.1), 0.9)
        ex, ey = int(job.w * lx), int(job.h * ly)
        k = r * 55 // 100
        ring = (f"m {px} {py - r} b {px + k} {py - r} {px + r} {py - k} {px + r} {py} b {px + r} {py + k} {px + k} "
                f"{py + r} {px} {py + r} b {px - k} {py + r} {px - r} {py + k} {px - r} {py} b {px - r} {py - k} "
                f"{px - k} {py - r} {px} {py - r}")
        reveal = f"\\clip({px - r - 9},{py - r - 9},{px - r - 9},{py + r + 9})\\t(0,350,\\clip({px - r - 9},{py - r - 9},{px + r + 9},{py + r + 9}))"
        events.append(drawing(t, end, ring, f"\\1a&HFF&\\3c{YELLOW}&\\bord6\\shad0{reveal}", 2))
        start_x = px + side * r
        line = f"m {start_x} {py} l {ex} {ey + 30} l {ex} {ey + 36} l {start_x} {py + 6}"
        events.append(drawing(t + 0.3, end, line, f"\\1c{YELLOW}&\\bord0\\shad0\\fad(200,100)", 2))
        if c.get("text"):
            events.append(txt(job, t + 0.45, end, lx, ly, c["text"], .048, WHITE, 2, "\\bord5\\3c&H00101010&"))
    return job.finish(burn(job, v, events), a)


@style(44, "Isometric 2.5D Explainer", "16:9", -16, note="tilted planes and stacked steps in isometric projection "
       "(a 2.5D layout, not a 3D render)", params=dict(steps=P(None, "2-5 short step labels"), title=P("", "heading")))
def isometric(job):
    v, a = source(job)
    w, h = job.w, job.h
    v = framed(job, v)
    quad = [(0.05, 0.36), (0.40, 0.18), (0.20, 0.82), (0.55, 0.64)]  # tl, tr, bl, br of the footage plane
    q = [(int(w * x), int(h * y)) for x, y in quad]
    plane = job.fx(v, f"perspective=x0={q[0][0]}:y0={q[0][1]}:x1={q[1][0]}:y1={q[1][1]}:x2={q[2][0]}:y2={q[2][1]}:"
                      f"x3={q[3][0]}:y3={q[3][1]}:sense=destination:interpolation=linear")
    mask_events = [drawing(0, job.duration + 1, f"m {q[0][0]} {q[0][1]} l {q[1][0]} {q[1][1]} l {q[3][0]} {q[3][1]} "
                           f"l {q[2][0]} {q[2][1]}", "\\1c&H00FFFFFF&\\bord0\\shad0")]
    mask = burn(job, job.g.chain([], f"color=c=black:s={w}x{h}:r={job.fps_s}:d={job.duration + 1:.3f}"), mask_events)
    plane = job.g.chain([plane, job.fx(mask, FULL_MASK)], "alphamerge")
    out = job.g.chain([canvas(job, "0b1220"), plane], "overlay=shortest=1,format=yuv420p")
    steps = list(job.p["steps"] or [])[:5]
    if not steps:
        job.warnings.append("fallback: no steps given, so only the tilted footage plane is shown")
    events = []
    for i, label in enumerate(steps):
        t = 0.4 + i * max(0.5, (job.duration - 1.2) / max(1, len(steps)))
        y = 0.2 + i * 0.15
        top = [(int(w * x), int(h * yy)) for x, yy in ((0.62, y), (0.90, y - 0.035), (0.95, y + 0.045), (0.67, y + 0.08))]
        face = "m " + " l ".join(f"{x} {yy}" for x, yy in top)
        depth = int(h * 0.03)
        side = (f"m {top[3][0]} {top[3][1]} l {top[2][0]} {top[2][1]} l {top[2][0]} {top[2][1] + depth} "
                f"l {top[3][0]} {top[3][1] + depth}")
        rise = f"\\fad(220,0)\\move(0,{int(h * .04)},0,0,0,260)"
        for path, colour in ((side, "&H007A3A12"), (face, "&H00E8843A")):
            events.append(cap.event(t, job.duration, "Draw", f"{{\\an7{rise}\\1c{colour}&\\bord0\\shad0\\p1}}{path}{{\\p0}}", 1))
        events.append(txt(job, t + 0.15, job.duration, 0.785, y + 0.022, label, .038, WHITE, 5, "\\bord2"))
        if i:
            events.append(drawing(t, job.duration, f"m {int(w * .64)} {int(h * (y - .07))} l {int(w * .647)} "
                                  f"{int(h * (y - .07))} l {int(w * .647)} {int(h * y)} l {int(w * .64)} {int(h * y)}",
                                  "\\1c&H00FFD9B0&\\bord0\\fad(250,0)"))
    job.text(0.2, job.duration, job.p["title"], "title", 0.5, 0.08, 5, 0.06)
    return job.finish(burn(job, out, events), a)


@style(45, "Paper Cutout", "9:16", note="the subject as a sticker on textured paper (needs the matte model)",
       params=dict(fps=P(12, "stop-motion frame rate", 6, 24), paper=P("e9dfc8", "paper colour hex"),
                   headline=P("", "headline on the paper")))
def paper_cut(job):
    v, a, xy = cover(job)
    mask = matte_of(job, xy)
    back = canvas(job, job.p["paper"], 14)
    jitter = f"x='{job.w // 270}*(random(1)-0.5)':y='{job.w // 270}*(random(2)-0.5)'"
    if mask is None:
        tw, th = even(job.w * .78), even(job.h * .62)
        photo = job.fx(v, f"scale={tw}:{th}", f"pad={tw + 36}:{th + 36}:18:18:white", "format=rgba",
                       f"rotate=-0.04:c=none:ow=rotw(-0.04):oh=roth(-0.04)")
        out = job.g.chain([back, photo], f"overlay=x='(W-w)/2':y='(H-h)/2':format=auto:shortest=1")
    else:
        fill, ring = job.g.chain([mask], "split", 2)
        ring = job.fx(ring, "gblur=sigma=7", "lut=y='if(gt(val,12),255,0)'", "gblur=sigma=1")
        shadow_a, sticker_a = job.g.chain([ring], "split", 2)
        white = job.g.chain([], f"color=c=white:s={job.w}x{job.h}:r={job.fps_s}:d={job.duration:.3f},format=yuv420p")
        dark = job.g.chain([], f"color=c=black:s={job.w}x{job.h}:r={job.fps_s}:d={job.duration:.3f},format=yuv420p")
        sticker = job.g.chain([white, sticker_a], "alphamerge")
        shadow = job.g.chain([dark, job.fx(shadow_a, "gblur=sigma=12", "lut=y=val*0.4")], "alphamerge")
        person = job.g.chain([job.fx(v, "eq=saturation=1.15:contrast=1.08"), fill], "alphamerge")
        out = job.g.chain([back, shadow], "overlay=18:26:shortest=1")
        out = job.g.chain([out, sticker], f"overlay={jitter}:shortest=1")
        out = job.g.chain([out, person], f"overlay={jitter}:shortest=1")
    out = job.fx(out, f"fps={job.p['fps']:g}", "format=yuv420p")
    job.text(0.3, job.duration, job.p["headline"], "cta", 0.5, 0.08, 5, 0.065, box=True)
    return job.finish(out, a)


# ---------------------------------------------------------------- 46-50
@style(46, "Mixed Media Collage", "1:1", note="footage, type and your own images on paper",
       params=dict(headline=P("", "big headline"), tag=P("", "small label"), tilt=P(3.0, "frame tilt, degrees", -10, 10),
                   assets=P(None, "[{path,x,y,scale}] your images")))
def collage(job):
    v, a, _ = cover(job)
    tw, th = even(job.w * .74), even(job.h * .60)
    angle = job.p["tilt"] * 3.14159 / 180
    frame = job.fx(v, f"scale={tw}:{th}", f"pad={tw + 28}:{th + 28}:14:14:white", "format=rgba",
                   f"rotate={angle:.4f}:c=none:ow=rotw({angle:.4f}):oh=roth({angle:.4f})")
    out = job.g.chain([canvas(job, "d9cbb0", 18), frame], "overlay=(W-w)/2:(H-h)/2+H*0.04:shortest=1")
    for item in job.p["assets"] or []:
        if not Path(item.get("path", "")).is_file():
            raise UserError(f"asset not found: {item.get('path')}")
        job.sources.append(item["path"])
        i = job.g.add_input(item["path"], "-loop", "1", "-framerate", job.fps_s, "-t", f"{job.duration:.3f}")
        art = job.fx(f"{i}:v", "format=rgba", f"scale={even(job.w * float(item.get('scale', 0.25)))}:-2")
        out = job.g.chain([out, art], f"overlay=W*{float(item.get('x', 0.05)):g}:H*{float(item.get('y', 0.7)):g}")
    tape = [box(job, 0, job.duration, x, y, x + 0.17, y + 0.04, "&H0090D8F0", "50", 3) for x, y in ((0.08, 0.2), (0.74, 0.82))]
    events = tape
    if job.p["headline"]:
        events += [box(job, 0.3, job.duration, .08, .04, .92, .15, "&H00101010", "00", 6),
                   txt(job, 0.3, job.duration, .5, .095, job.p["headline"], .062, WHITE, 5, "\\bord0")]
    if job.p["tag"]:
        events += [box(job, 0.8, job.duration, .60, .88, .94, .95, "&H000000E0", "00", 6),
                   txt(job, 0.8, job.duration, .77, .915, job.p["tag"], .04, WHITE, 5, "\\bord0")]
    return job.finish(job.fx(burn(job, out, events), "format=yuv420p"), a)


@style(47, "Screen-to-World", "16:9", needs="secondary_input", note="pushes into the screen, then opens into the "
       "real scene", params=dict(x=P(0.5, "focus x on the screen", 0, 1), y=P(0.5, "focus y", 0, 1),
                                 final_zoom=P(1.8, "zoom at the end of the push", 1, 4), length=P(0.8, "transition, s", 0.3, 2)))
def screen_world(job):
    v, a = source(job)
    d = job.main["duration"]
    start = max(0.0, d - 2.0)
    screen = job.prep(v, job.main, fit="contain", color="0x0f172a")
    push = smooth(f"(T-{start:.3f})/{max(0.3, d - start):.3f}")
    screen = job.zoom(screen, f"1.001+{job.p['final_zoom'] - 1:g}*{push}", f"0.5+{job.p['x'] - 0.5:g}*{push}",
                      f"0.5+{job.p['y'] - 0.5:g}*{push}")
    other_path = job.spec.get("secondary_input")
    if not other_path:
        job.warnings.append("fallback: no real-world clip, so it only pushes into the screen")
        return job.finish(screen, a)
    other = job.info(other_path, "secondary_input")
    j = job.g.add_input(other_path)
    length = min(job.p["length"], d / 3, other["duration"] / 3)
    first = job.fx(screen, "format=yuv420p", "settb=AVTB")
    second = job.fx(job.prep(f"{j}:v", other), "format=yuv420p", "settb=AVTB")
    out = job.g.chain([first, second], f"xfade=transition=zoomin:duration={length:.3f}:offset={d - length:.3f}")
    job.duration = d - length + other["duration"]
    if a:
        def track(label, has, dur):
            if has:
                return job.g.chain([label], f"aresample=48000,aformat=channel_layouts=stereo,apad,atrim=0:{dur:.3f}")
            return job.g.chain([], f"anullsrc=r=48000:cl=stereo,atrim=0:{dur:.3f}")
        a = job.g.chain([track(a, True, d), track(f"{j}:a", other["has_audio"], other["duration"])],
                        f"acrossfade=d={length:.3f}")
    return job.finish(out, a)


@style(48, "Bento UI", "1:1", note="product video in a tile grid; numbers come only from you",
       params=dict(tiles=P(None, "[{title,value}] up to 3"), accent=P("38bdf8", "accent hex")))
def bento(job):
    v, a = source(job)
    w, h = job.w, job.h
    tiles = list(job.p["tiles"] or [])[:3]
    if not tiles:
        job.warnings.append("fallback: no tile texts supplied, so only the video tile is shown (no invented figures)")
    gap = even(w * .025)
    mw, mh = even(w - 2 * gap), even((h - 3 * gap) * (0.66 if tiles else 0.97))
    main = job.prep(v, job.main, size=(mw, mh), xy=job.reframe(job.spec["input"], job.main, size=(mw, mh)))
    main = rounded_tile(job, main, mw, mh, even(w * .035))
    back = canvas(job, "0b1020")
    rise = f"{gap}+H*0.05*pow(max(0,1-t/0.5),2)"
    out = job.g.chain([back, main], f"overlay={gap}:y='{rise}':shortest=1,format=yuv420p")
    events = []
    bgr = job.p["accent"][4:6] + job.p["accent"][2:4] + job.p["accent"][0:2]
    if tiles:
        tw = (w - gap * (len(tiles) + 1)) / len(tiles)
        for i, tile in enumerate(tiles):
            x0, x1 = (gap + i * (tw + gap)) / w, (gap + i * (tw + gap) + tw) / w
            y0, y1 = (2 * gap + mh) / h, 1 - gap / h
            t = 0.35 + 0.18 * i
            events += [box(job, t, job.duration, x0, y0, x1, y1, "&H003A2616", "00", 30),
                       txt(job, t, job.duration, (x0 + x1) / 2, y0 + (y1 - y0) * .4, tile.get("value", ""), .07, f"&H00{bgr}", 5, "\\bord0"),
                       txt(job, t, job.duration, (x0 + x1) / 2, y0 + (y1 - y0) * .76, tile.get("title", ""), .032, WHITE, 5, "\\bord0")]
    return job.finish(burn(job, out, events), a)


@style(49, "Glass Constellation", "16:9", note="frosted labels joined by thin lines; drawn only for labels you give",
       params=dict(nodes=P(None, "[{x,y,label}] up to 6"), radius=P(22, "panel corner radius", 0, 60)))
def constellation(job):
    v, a = basic(job, "eq=brightness=-0.03:saturation=0.95")
    nodes = list(job.p["nodes"] or [])[:6]
    if not nodes:
        job.warnings.append("fallback: no labelled nodes supplied, so no graphics are added")
        return job.finish(v, a)
    w, h = job.w, job.h
    pts = [(int(w * float(n.get("x", 0.5))), int(h * float(n.get("y", 0.5)))) for n in nodes]
    half_w, half_h = int(w * 0.11), int(h * 0.055)
    times = [0.3 + 0.35 * i for i in range(len(nodes))]
    panels = [(times[i], x - half_w, y - half_h, x + half_w, y + half_h) for i, (x, y) in enumerate(pts)]
    mask_events = [drawing(t, job.duration + 1, rounded(x0, y0, x1, y1, job.p["radius"]), "\\1c&H00FFFFFF&\\bord0\\shad0\\fad(250,0)")
                   for t, x0, y0, x1, y1 in panels]
    mask = burn(job, job.g.chain([], f"color=c=black:s={w}x{h}:r={job.fps_s}:d={job.duration:.3f}"), mask_events)
    base, blur = job.g.chain([job.fx(v, "format=gbrp")], "split", 2)
    blur = job.fx(blur, f"gblur=sigma={w / 90:.1f}", "lutrgb=r=val*0.7+45:g=val*0.7+48:b=val*0.7+56")
    v = job.g.chain([base, blur, job.fx(mask, "format=gbrp")], "maskedmerge,format=yuv420p")
    events = []
    for i, ((x, y), n) in enumerate(zip(pts, nodes)):
        if i:
            px, py = pts[i - 1]
            dx, dy = x - px, y - py
            edge = min(1.0, min(half_w / abs(dx) if dx else 9, half_h / abs(dy) if dy else 9))  # leave both panels
            if edge < 0.5:
                sx, sy, ex, ey = int(px + dx * edge), int(py + dy * edge), int(x - dx * edge), int(y - dy * edge)
                events.append(drawing(times[i] - 0.15, job.duration, f"m {sx} {sy} l {ex} {ey} l {ex} {ey + 3} l {sx} {sy + 3}",
                                      "\\1c&H00FFFFFF&\\1a&H50&\\bord0\\fad(300,0)", 0))
        events.append(drawing(times[i], job.duration, rounded(x - half_w, y - half_h, x + half_w, y + half_h, job.p["radius"]),
                              "\\1a&HFF&\\3c&H00FFFFFF&\\3a&H80&\\bord2\\shad0\\fad(250,0)", 2))
        events.append(txt(job, times[i] + 0.1, job.duration, x / w, y / h, n.get("label", ""), .052))
    return job.finish(burn(job, v, events), a)


@style(50, "Signal Broadcast", "16:9", -16, afx=["highpass=f=80"], note="pulse rings and a waveform drawn from the "
       "real audio", params=dict(title=P("", "lower-third title"), x=P(0.88, "pulse x", 0, 1), y=P(0.15, "pulse y", 0, 1),
                                 wave=P(True, "audio waveform"), colour=P("22d3ee", "accent hex")))
def signal(job):
    v, a = basic(job, "colorbalance=rs=-0.04:bs=0.07", "eq=contrast=1.08")
    w, h, p = job.w, job.h, job.p
    if p["wave"] and a:
        a, tap = job.g.chain([a], "asplit", 2)
        wh = even(h * 0.11)
        wave = job.g.chain([tap], f"showwaves=s={w}x{wh}:mode=cline:rate={job.fps_s}:colors=0x{p['colour']}:scale=sqrt,"
                           "format=rgba,colorkey=black:0.05:0.1")
        v = job.g.chain([v, wave], f"overlay=0:H-h-{even(h * .02)}:eof_action=pass,format=yuv420p")
    elif p["wave"]:
        job.warnings.append("no audio, so no waveform (it is never faked)")
    cx, cy, r = int(w * p["x"]), int(h * p["y"]), int(min(w, h) * 0.035)
    k = r * 55 // 100
    ring = (f"m 0 {-r} b {k} {-r} {r} {-k} {r} 0 b {r} {k} {k} {r} 0 {r} b {-k} {r} {-r} {k} {-r} 0 "
            f"b {-r} {-k} {-k} {-r} 0 {-r}")
    bgr = p["colour"][4:6] + p["colour"][2:4] + p["colour"][0:2]
    events = []
    t = 0.0
    while t < job.duration and len(events) < 200:
        events.append(cap.event(t, t + 1.2, "Draw", f"{{\\an5\\pos({cx},{cy})\\1a&HFF&\\3c&H00{bgr}&\\bord4\\shad0"
                                f"\\t(0,1200,\\fscx300\\fscy300\\3a&HFF&)\\p1}}{ring}{{\\p0}}", 2))
        t += 0.6
    events.append(cap.event(0, job.duration, "Draw", f"{{\\an5\\pos({cx},{cy})\\1c&H00{bgr}&\\bord0\\p1}}{ring}{{\\p0}}", 2))
    if p["title"]:
        events += [box(job, 0.4, job.duration, .03, .76, .42, .85, "&H002A170B", "10", 12),
                   box(job, 0.4, job.duration, .03, .76, .038, .85, f"&H00{bgr}", "00", 3, layer=2),
                   txt(job, 0.4, job.duration, .055, .805, p["title"], .042, WHITE, 4, "\\bord0")]
    return job.finish(burn(job, v, events), a)
