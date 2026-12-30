"""Filtergraph engine shared by render_style.py and timeline.py."""
from __future__ import annotations

import difflib
import json
import math
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

import captions as cap
import detect
import models
from common import (ASPECTS, FONTS_DIR, UserError, atempo_chain, balanced_sum, filter_path,
                    font_warnings, guard_output, parse_loudnorm, probe, render_atomic, run, show)

DIALOGUE = ["highpass=f=80", "afftdn=nf=-25", "acompressor=threshold=-20dB:ratio=3:attack=8:release=180:makeup=2"]
TONEMAP = ("zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=tonemap=mobius:desat=0,"
           "zscale=t=bt709:m=bt709:r=tv,format=yuv420p")


INTENSITY = {"clean": 0.5, "dynamic": 1.0, "high": 1.5}
AMOUNTS = {"punch", "zoom", "pulse", "amplitude", "intensity", "jitter", "flicker", "hue_step", "glow", "halation"}
PERIODS = {"shot", "burst_every", "cut_every"}
PIXELS = {"shift", "blur", "jitter", "radius", "divider", "depth_blur"}
ENCODERS = {"libx264": [], "h264_nvenc": ["-rc", "vbr", "-b:v", "0"], "h264_videotoolbox": ["-b:v", "10M"],
            "h264_qsv": []}


def pick_encoder(name: str) -> str:
    """'auto' tries hardware encoders with a real one-frame encode and falls back to libx264."""
    if name != "auto":
        if name not in ENCODERS:
            raise UserError(f"encoder must be auto or one of {', '.join(ENCODERS)}")
        return name
    for enc in ("h264_nvenc", "h264_videotoolbox", "h264_qsv"):
        test = run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=640x360:d=0.1", "-c:v", enc, "-f", "null", "-"])
        if test.returncode == 0:
            return enc
    return "libx264"


class P:
    """One documented, range-checked style setting."""

    def __init__(self, default, help, lo=None, hi=None, choices=None):
        self.default, self.help, self.lo, self.hi, self.choices = default, help, lo, hi, choices

    def check(self, name: str, value):
        d = self.default
        if value is None:
            return d
        if self.choices:
            if value not in self.choices:
                raise UserError(f"{name}={value!r}: use one of {', '.join(map(str, self.choices))}")
        elif isinstance(d, bool):
            if isinstance(value, str):
                value = {"true": True, "1": True, "false": False, "0": False}.get(value.lower(), value)
            if not isinstance(value, bool):
                raise UserError(f"{name} must be true or false")
        elif self.lo is not None or self.hi is not None or isinstance(d, (int, float)):
            try:
                value = float(value)
            except (TypeError, ValueError):
                raise UserError(f"{name} must be a number")
            if (self.lo is not None and value < self.lo) or (self.hi is not None and value > self.hi):
                raise UserError(f"{name}={value:g} is out of range {self.lo}..{self.hi}")
        elif isinstance(d, str) and not isinstance(value, str):
            raise UserError(f"{name} must be text")
        return value

    def describe(self) -> str:
        rng = f" [{self.lo}..{self.hi}]" if self.lo is not None else ""
        rng = f" [{'|'.join(map(str, self.choices))}]" if self.choices else rng
        return f"default {json.dumps(self.default, ensure_ascii=False)}{rng} - {self.help}"


COMMON_KEYS = {"style_id", "input", "output", "secondary_input", "secondary_inputs", "depth_input", "aspect",
               "fit", "focus_x", "focus_y", "reframe", "fps", "captions", "subtitles_ass", "caption_preset",
               "caption_highlight", "caption_position", "fonts_dir", "music", "music_mode", "lut", "fade",
               "letterbox", "preview_seconds", "audio", "params", "timing", "reference_blueprint", "_comment",
               "proxy", "encoder", "intensity", "grade", "motion", "sound", "sfx", "captions_external", "assets", "crf"}
AUDIO_KEYS = {"loudness_i", "denoise", "music_db", "source_db", "normalize", "deess"}
LEGACY = {"speed_ramp": "speed_ramp", "beats": "beats", "bpm": "bpm", "whips": "whips",
          "shake_windows": "windows", "switches": "switches", "camera_offsets": "camera_offsets",
          "master_audio": "master_audio", "pan": "pan", "parallax_strength": "strength",
          "lens_k1": "lens_k1", "loop_seconds": "loop"}
TIMING = {"avg_shot_sec": "shot", "duration": "duration", "transition_offset": "offset",
          "transition_duration": "duration"}


def unknown(keys, allowed, where: str) -> None:
    for key in keys:
        if key not in allowed:
            hint = difflib.get_close_matches(key, sorted(allowed), 1)
            raise UserError(f"unknown {where} '{key}'" + (f" (did you mean '{hint[0]}'?)" if hint else ""))


def resolve_params(meta: dict, spec: dict) -> dict:
    """Merge defaults, legacy top-level keys, timing.* and params.*; reject typos."""
    table: dict[str, P] = meta["params"]
    unknown(spec, COMMON_KEYS | set(LEGACY), "setting")
    unknown(spec.get("audio") or {}, AUDIO_KEYS, "audio setting")
    given: dict[str, Any] = {}
    for key, name in LEGACY.items():
        if key in spec and name in table:
            given[name] = spec[key]
    for key, value in (spec.get("timing") or {}).items():
        name = TIMING.get(key, key)
        if name in table:
            given[name] = value
    unknown(spec.get("params") or {}, set(table), f"param for style {meta['id']}")
    given.update(spec.get("params") or {})
    out = {name: p.check(name, given.get(name)) for name, p in table.items()}
    level = INTENSITY.get(spec.get("intensity") or "dynamic")
    if level is None:
        raise UserError("intensity must be clean, dynamic or high")
    proxy = float(spec.get("proxy") or 1)
    for name, p in table.items():
        v = out[name]
        if not isinstance(v, (int, float)) or isinstance(v, bool):
            continue
        if name not in given and level != 1:
            if name in AMOUNTS:
                v = v * level
            elif name in PERIODS:
                v = v / level
        if name in PIXELS:
            v = v * proxy
        if p.lo is not None:
            v = max(v, p.lo if name not in PIXELS else 0)
        if p.hi is not None:
            v = min(v, p.hi)
        out[name] = v
    return out


class Graph:
    def __init__(self):
        self.inputs: list[list[str]] = []
        self.chains: list[str] = []
        self.n = 0

    def add_input(self, path, *pre) -> int:
        self.inputs.append([*pre, "-i", str(path)])
        return len(self.inputs) - 1

    def label(self) -> str:
        self.n += 1
        return f"l{self.n}"

    def chain(self, sources: list[str], filters: str, outputs: int = 1):
        labels = [self.label() for _ in range(outputs)]
        self.chains.append("".join(f"[{s}]" for s in sources) + filters + "".join(f"[{x}]" for x in labels))
        return labels[0] if outputs == 1 else labels


def even(x: float) -> int:
    return max(2, int(round(x / 2)) * 2)


def smooth(expr: str) -> str:
    """Smoothstep easing of a 0..1 expression."""
    e = f"clip({expr},0,1)"
    return f"({e}*{e}*(3-2*{e}))"


class Job:
    """State for one render: canvas, inputs, chains, overlays and audio decisions."""

    def __init__(self, spec: dict, meta: dict, dry: bool = False):
        self.spec, self.meta, self.dry = spec, meta, dry
        self.style_id = meta["id"]
        self.p = resolve_params(meta, spec)
        self.g = Graph()
        self.warnings: list[str] = []
        self.sources: list[str] = []
        self.overlay: list[dict] = []
        self.tmp: Path | None = None
        self.time_map: list[tuple[float, float, float, float]] | None = None  # src_a, src_b, out_a, speed
        self.music_mode = spec.get("music_mode") or meta.get("music_mode", "duck")
        self.caption_margin: float | None = None
        self.captions_default: list[dict] | None = None

    # ------------------------------------------------ setup helpers
    def tmpdir(self) -> Path:
        if self.tmp is None:
            self.tmp = Path(tempfile.mkdtemp(prefix="vep-"))
        return self.tmp

    def info(self, path, role="input") -> dict:
        if not path:
            raise UserError(f"style {self.style_id} requires '{role}' (spec field or command-line flag)")
        if Path(path).is_file():
            self.sources.append(str(path))
            return probe(path)
        if not self.dry:
            raise UserError(f"{role} not found: {path}")
        self.warnings.append(f"{role} {path} not found; dry-run assumes 1920x1080, 30 fps, 10 s with audio")
        return dict(path=str(path), width=1920, height=1080, fps=30.0, duration=10.0, has_audio=True,
                    has_video=True, is_image=False, hdr=False, missing=True)

    def open_main(self) -> dict:
        self.main = self.info(self.spec.get("input"))
        if not self.main.get("has_video"):
            raise UserError("the input has no video stream")
        aspect = self.spec.get("aspect") or self.meta["aspect"]
        if aspect == "source":
            self.w, self.h = even(self.main["width"]), even(self.main["height"])
        elif aspect in ASPECTS:
            self.w, self.h = ASPECTS[aspect]
        else:
            raise UserError(f"unknown aspect {aspect}; use source or one of {', '.join(ASPECTS)}")
        k = float(self.spec.get("proxy") or 1)
        if k != 1:
            self.w, self.h = even(self.w * k), even(self.h * k)
        src_fps = 30.0 if self.main.get("is_image") else (self.main.get("fps") or 30.0)
        self.fps = float(self.spec.get("fps") or self.p.get("fps") or min(src_fps, 60))
        self.fps_s = {23.976: "24000/1001", 29.97: "30000/1001", 59.94: "60000/1001"}.get(
            round(self.fps, 3), f"{self.fps:.6g}")
        self.duration = self.main["duration"]
        return self.main

    def analyzable(self, info: dict) -> bool:
        return not self.dry and not info.get("missing")

    # ------------------------------------------------ picture
    def reframe(self, path: str, info: dict, fx=None, track=False, window=None, size=None):
        """Return (x_expr, y_expr) for the cover crop: manual focus, detected face, or centre."""
        w, h = size or (self.w, self.h)
        scale = max(w / info["width"], h / info["height"])
        iw, ih = info["width"] * scale, info["height"] * scale
        fx = self.spec.get("focus_x") if fx is None else fx
        fy = self.spec.get("focus_y")
        mode = self.spec.get("reframe", "auto")
        manual = (f"(iw-ow)*{float(fx if fx is not None else 0.5):g}",
                  f"(ih-oh)*{float(fy if fy is not None else 0.5):g}")
        cropped = iw / w > 1.08 or ih / h > 1.08
        if fx is not None or fy is not None or mode != "auto" or not cropped or not self.analyzable(info):
            return manual
        samples = detect.faces(path)
        if samples is None:
            self.warnings.append("face detection unavailable (pip install 'opencv-python-headless<5'); centre crop used")
            return manual
        total = max(1.0, (window[1] - window[0]) if window else info["duration"]) / 0.4
        if not info.get("is_image") and len(samples) < 0.9 * info["duration"] / 0.4 and models.path("matte"):
            try:  # tilted or turned heads are missed: fill those moments from the top of the subject mask
                seen = [t for t, *_ in samples]
                filled = [m for m in models.subject_track(path) if all(abs(m[0] - t) > 0.2 for t in seen)]
                if filled:
                    samples = sorted([*samples, *filled])
                    self.warnings.append(f"face missed in {len(filled)} moment(s); framing followed the subject mask there")
            except UserError:
                pass
        if window:
            samples = [s for s in samples if window[0] <= s[0] <= window[1]]
        need = 1 if info.get("is_image") else max(1, min(3, total * 0.2), total * 0.15)
        if len(samples) < need:
            if not info.get("is_image"):
                self.warnings.append(f"no steady face found in {Path(path).name}; centre crop used (set focus_x to override)")
            return manual

        def want(s):
            x = min(max(s[1] * iw - w / 2, 0), max(0, iw - w))
            y = min(max(s[2] * ih - h * 0.42, 0), max(0, ih - h))
            return x, y

        pts = [(s[0], *want(s)) for s in samples]
        mid = lambda v: sorted(v)[len(v) // 2]
        filtered = [(pts[i][0], mid([q[1] for q in pts[max(0, i - 2):i + 3]]),
                     mid([q[2] for q in pts[max(0, i - 2):i + 3]])) for i in range(len(pts))]
        if not track or window:
            return f"{mid([q[1] for q in pts]):.0f}", f"{mid([q[2] for q in pts]):.0f}"
        out = []
        for axis, size_ in ((1, w), (2, h)):
            cur = filtered[0][axis]
            terms = [f"{cur:.0f}"]
            last = -1.0
            for i, q in enumerate(filtered):
                if abs(q[axis] - cur) > 0.07 * size_ and q[0] - last > 0.5 and len(terms) < 80:
                    terms.append(f"({q[axis] - cur:.0f})*" + smooth(f"(t-{max(0, q[0] - 0.2):.2f})/0.6"))
                    cur, last = q[axis], q[0]
            out.append(balanced_sum(terms))
        return out[0], out[1]

    def prep(self, source: str, info: dict, fit=None, xy=None, size=None, pre: str = "", color="black") -> str:
        """CFR, HDR→SDR, square pixels, BT.709, then cover / contain / blur into the canvas."""
        w, h = size or (self.w, self.h)
        fit = fit or self.spec.get("fit") or self.meta.get("fit", "cover")
        head = pre + f"fps={self.fps_s},"
        if info.get("hdr"):
            if "zscale" in run(["ffmpeg", "-hide_banner", "-filters"]).stdout:
                head += TONEMAP + ","
                self.warnings.append("HDR source tone-mapped to SDR; check skin tones")
            else:
                self.warnings.append("HDR source but this ffmpeg lacks zscale; colors may look washed")
        head += "scale=iw*sar:ih,setsar=1,"
        tail = "out_color_matrix=bt709:out_range=tv:flags=lanczos"
        cover = (f"scale={w}:{h}:force_original_aspect_ratio=increase:force_divisible_by=2:{tail},")
        contain = (f"scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2:{tail}")
        if fit == "blur":
            bg, fg = self.g.chain([source], head + "split", 2)
            bg = self.g.chain([bg], cover + f"crop={w}:{h},boxblur={max(8, w // 40)}:2,eq=brightness=-0.06,setsar=1")
            fg = self.g.chain([fg], contain)
            return self.g.chain([bg, fg], "overlay=(W-w)/2:(H-h)/2,setsar=1")
        if fit == "contain":
            return self.g.chain([source], head + contain + f",pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color={color},setsar=1")
        x, y = xy or ("(iw-ow)*0.5", "(ih-oh)*0.5")
        return self.g.chain([source], head + cover + f"crop={w}:{h}:x='{x}':y='{y}',setsar=1")

    def fx(self, label: str, *filters: str) -> str:
        items = [f for f in filters if f]
        return self.g.chain([label], ",".join(items)) if items else label

    def zoom(self, label: str, z: str, cx: str = "0.5", cy: str = "0.5") -> str:
        """Sub-pixel smooth zoom/pan (perspective, evaluated per frame). T in expressions = seconds."""
        t = f"(on/{self.fps:.6g})"
        z, cx, cy = (re.sub(r"\bT\b", t, s) for s in (z, cx, cy))
        hw, hh = f"(W/2/({z}))", f"(H/2/({z}))"
        x, y = f"clip(W*({cx}),{hw},W-{hw})", f"clip(H*({cy}),{hh},H-{hh})"
        corners = dict(x0=f"{x}-{hw}", y0=f"{y}-{hh}", x1=f"{x}+{hw}", y1=f"{y}-{hh}",
                       x2=f"{x}-{hw}", y2=f"{y}+{hh}", x3=f"{x}+{hw}", y3=f"{y}+{hh}")
        args = ":".join(f"{k}='{v}'" for k, v in corners.items())
        return self.g.chain([label], f"perspective={args}:interpolation=cubic:sense=source:eval=frame,setsar=1")

    def letterbox(self, label: str, ratio: float) -> str:
        bar = even((self.h - self.w / ratio) / 2) if ratio and self.w / self.h < ratio - 0.01 else 0
        if not bar:
            return label
        return self.fx(label, f"drawbox=x=0:y=0:w=iw:h={bar}:color=black:t=fill",
                       f"drawbox=x=0:y=ih-{bar}:w=iw:h={bar}:color=black:t=fill")

    def glow(self, label: str, amount: float, threshold: int = 0, tint=(1.0, 1.0, 1.0)) -> str:
        if amount <= 0:
            return label
        base, hi = self.g.chain([label], "format=gbrp,split", 2)
        curve = lambda k: f"'clip((val-{threshold})*{255 / max(1, 255 - threshold):.3f}*{k:g},0,255)'"
        hi = self.g.chain([hi], f"scale=iw/4:ih/4,lutrgb=r={curve(tint[0])}:g={curve(tint[1])}:b={curve(tint[2])},"
                          f"gblur=sigma=6,scale={self.w}:{self.h},format=gbrp,setsar=1")
        out = self.g.chain([base, hi], f"blend=all_mode=screen:all_opacity={min(1, amount):g}:shortest=1")
        return self.fx(out, "format=yuv420p")

    def text(self, start: float, end: float, text: str, role: str, x: float, y: float, align: int = 5,
             size: float = 0.045, box: bool = False, extra: str = "") -> None:
        """Queue Persian-safe overlay text; x/y are fractions of the canvas."""
        if text:
            self.overlay.append(dict(start=start, end=end, text=str(text), role=role, x=x, y=y,
                                     align=align, size=size, box=box, extra=extra))

    # ------------------------------------------------ time
    def map_time(self, t: float) -> float | None:
        if self.time_map is None:
            return t
        for a, b, out, speed in self.time_map:
            if a - 0.02 <= t <= b + 0.02:
                return out + (min(max(t, a), b) - a) / speed
        return None

    def caption_segments(self) -> list[dict]:
        """spec.captions (SRT/VTT/JSON, timed on the SOURCE) remapped to the output timeline."""
        if self.captions_default is None:
            segs = cap.load_segments(Path(self.spec["captions"])) if self.spec.get("captions") else []
            self.captions_default = remap(segs, self.map_time) if self.time_map else segs
        return self.captions_default

    def speech_starts(self) -> list[float]:
        """Output-time starts of spoken phrases, for punch-ins and whips."""
        if not (self.main["has_audio"] and self.analyzable(self.main)):
            return []
        spans, _ = detect.speech_spans(self.main["path"], min_silence=0.3)
        starts = [self.map_time(a + 0.08) for a, _ in spans]
        return [t for t in starts if t is not None and 0.5 < t < self.duration - 0.5]

    # ------------------------------------------------ finishing
    def finish(self, v: str, voice: str | None) -> dict:
        spec = self.spec
        total = self.duration
        audio = spec.get("audio") or {}
        v = self.letterbox(v, float(spec.get("letterbox", self.p.get("letterbox", 0)) or 0))
        picture = []
        if spec.get("grade"):
            picture.append(profile("color", spec["grade"])["filters"])
        if spec.get("motion"):
            m = profile("motion", spec["motion"])
            v = self.zoom(v, m["z"], m.get("cx", "0.5"), m.get("cy", "0.5"))
        if spec.get("lut"):
            if not Path(spec["lut"]).is_file():
                raise UserError(f"lut not found: {spec['lut']}")
            picture.append(f"lut3d=file={filter_path(spec['lut'])}")
        fade = float(spec.get("fade", self.meta.get("fade", 0)) or 0)
        if fade:
            fade = min(fade, total / 3)
            picture += [f"fade=t=in:d={fade:g}", f"fade=t=out:st={max(0, total - fade):.3f}:d={fade:g}"]
        fonts = Path(spec.get("fonts_dir") or FONTS_DIR)
        fonts = fonts if fonts.is_dir() else FONTS_DIR
        subs = lambda p: f"subtitles=filename={filter_path(Path(p).as_posix())}:fontsdir={filter_path(fonts.as_posix())}"
        if self.overlay:
            path = self.tmpdir() / "overlay.ass"
            path.write_text(cap.overlay_ass(self.w, self.h, self.overlay), encoding="utf-8-sig")
            picture.append(subs(path))
        if spec.get("subtitles_ass"):
            ass = Path(spec["subtitles_ass"])
            if ass.is_file():
                check_playres(ass, self.w, self.h)
                if self.time_map:
                    self.warnings.append("subtitles_ass times are read on the OUTPUT timeline; "
                                         "use 'captions' (SRT/JSON) to have them follow speed changes and cuts")
            elif not self.dry:
                raise UserError(f"subtitles not found: {ass}")
            picture.append(subs(ass))
        elif spec.get("captions") and not spec.get("captions_external"):
            if not Path(spec["captions"]).is_file() and not self.dry:
                raise UserError(f"captions not found: {spec['captions']}")
            if Path(spec["captions"]).is_file():
                ass_text, notes = cap.build_ass(
                    self.caption_segments(), (self.w, self.h),
                    preset=spec.get("caption_preset", self.meta.get("preset", "clean")),
                    highlight=spec.get("caption_highlight", self.meta.get("highlight", False)),
                    position=spec.get("caption_position", "bottom"), margin=self.caption_margin, fonts=fonts)
                self.warnings += notes
                path = self.tmpdir() / "captions.ass"
                path.write_text(ass_text, encoding="utf-8-sig")
                picture.append(subs(path))
        v = self.g.chain([v], ",".join(picture + ["format=yuv420p"]))
        sound = profile("sound", spec["sound"]) if spec.get("sound") else {}
        audio = {**{k: sound[k] for k in ("loudness_i", "denoise", "music_db", "deess") if k in sound}, **audio}

        # ---- audio: cleanup, music
        music = spec.get("music")
        if voice:
            chain = list(self.meta.get("afx", []))
            want = audio.get("denoise", self.p.get("denoise", False))
            chain = [c for c in chain if c not in DIALOGUE]
            chain = (DIALOGUE + chain) if want else chain
            chain += sound.get("filters", [])
            if audio.get("deess"):
                chain.append("deesser=i=0.4:m=0.5:f=0.5")
            if "source_db" in audio:
                chain.append(f"volume={float(audio['source_db']):g}dB")
            voice = self.g.chain([voice], ",".join(chain + ["aresample=48000", "aformat=channel_layouts=stereo"]))
        if music:
            if not Path(music).is_file() and not self.dry:
                raise UserError(f"music not found: {music}")
            if Path(music).is_file():
                self.sources.append(str(music))
            m = self.g.add_input(music, "-stream_loop", "-1")
            lead = self.music_mode == "lead"
            level = float(audio.get("music_db", 0 if (lead or not voice) else -12))
            bed = self.g.chain([f"{m}:a"], f"aresample=48000,aformat=channel_layouts=stereo,atrim=0:{total:.3f},"
                               f"volume={level:g}dB,afade=t=out:st={max(0, total - 1):.3f}:d=1")
            if not voice:
                voice = bed
            elif lead:
                low = self.g.chain([voice], f"volume={float(audio.get('source_db', -14)) if 'source_db' not in audio else 0:g}dB")
                voice = self.g.chain([bed, low], "amix=inputs=2:duration=first:normalize=0")
            else:
                keep, key = self.g.chain([voice], "apad,asplit", 2)
                ducked = self.g.chain([bed, key], "sidechaincompress=threshold=0.02:ratio=8:attack=15:release=350")
                voice = self.g.chain([keep, ducked], f"amix=inputs=2:duration=shortest:normalize=0")
        for n, fx in enumerate(spec.get("sfx") or []):
            path, at = Path(fx["file"]), float(fx.get("t", 0))
            if not path.is_file():
                raise UserError(f"sound effect not found: {path}")
            self.sources.append(str(path))
            j = self.g.add_input(path)
            hit = self.g.chain([f"{j}:a"], f"aresample=48000,aformat=channel_layouts=stereo,adelay={int(at * 1000)}:all=1,"
                               f"volume={float(fx.get('gain_db', -6)):g}dB,apad,atrim=0:{total:.3f}")
            voice = hit if not voice else self.g.chain([self.g.chain([voice], f"apad,atrim=0:{total:.3f}"), hit],
                                                       "amix=inputs=2:duration=first:normalize=0")
        if voice:
            voice = self.g.chain([voice], f"apad,atrim=0:{total:.3f}")
        self.v, self.a = v, voice
        self.target = float(audio.get("loudness_i") or self.meta.get("lufs", -14))
        self.normalize = audio.get("normalize", True)
        return self


def profile(kind: str, name: str) -> dict:
    """Reusable colour / motion / sound profiles from presets/profiles.json, usable with any preset."""
    table = json.loads((Path(__file__).resolve().parent.parent / "presets" / "profiles.json").read_text("utf-8"))[kind]
    if name not in table:
        raise UserError(f"unknown {kind} profile '{name}'; use one of {', '.join(table)}")
    return table[name]


def remap(segments: list[dict], mapper) -> list[dict]:
    """Move caption words through cuts/speed changes; words that were cut out disappear."""
    out = []
    for seg in segments:
        words = []
        for w in cap.words_of(seg):
            mid = mapper((w["s"] + w["e"]) / 2)
            if mid is None:
                continue
            a, b = mapper(w["s"]), mapper(w["e"])
            a = mid - 0.05 if a is None or a > mid else a
            b = mid + 0.05 if b is None or b < mid else b
            words.append({"word": w["w"], "start": round(a, 3), "end": round(b, 3)})
        if words:
            out.append({"start": words[0]["start"], "end": words[-1]["end"], "words": words})
    return out


def check_playres(ass: Path, w: int, h: int) -> None:
    head = ass.read_text(encoding="utf-8-sig", errors="replace")[:2000]
    x, y = re.search(r"PlayResX:\s*(\d+)", head), re.search(r"PlayResY:\s*(\d+)", head)
    if x and y and abs(int(x.group(1)) / int(y.group(1)) - w / h) > 0.02:
        raise UserError(f"{ass.name} was made for {x.group(1)}x{y.group(1)} but the video is {w}x{h}; text would be "
                        "stretched. Pass the SRT/JSON as 'captions' instead, or rebuild the .ass for this aspect.")


# ---------------------------------------------------------------- running
def audio_chains(chains: list[str], target: str) -> list[str]:
    """Only the chains that feed the audio label, so measuring skips the picture work."""
    needed, picked, consumed, produced, audio_only = {target}, [], {target}, [], set()
    for chain in reversed(chains):
        head = re.match(r"^(?:\[[^\]]+\])*", chain).group(0)
        tail = re.search(r"(?:\[l\d+\])*$", chain).group(0)
        outputs = re.findall(r"\[(l\d+)\]", tail)
        if needed & set(outputs):
            inputs = re.findall(r"\[([^\]]+)\]", head)
            picked.append(chain)
            needed |= set(inputs)
            consumed |= set(inputs)
            produced += outputs
            if re.sub(r"^(?:\[[^\]]+\])*", "", chain).startswith("asplit"):
                audio_only.update(outputs)
    return picked[::-1] + [f"[{x}]{'a' if x in audio_only else ''}nullsink" for x in produced if x not in consumed]


def _inputs(job: Job) -> list[str]:
    return [a for args in job.g.inputs for a in args]


def _graph_args(job: Job, graph: str, name: str) -> list[str]:
    """Long graphs go through a file (Windows limits command lines to 32k characters)."""
    if len(graph) < 7000 or job.dry:
        return ["-filter_complex", graph]
    path = job.tmpdir() / name
    path.write_text(graph, encoding="utf-8")
    version = re.search(r"version n?(\d+)", run(["ffmpeg", "-version"]).stdout)
    flag = "-/filter_complex" if version and int(version.group(1)) >= 7 else "-filter_complex_script"
    return [flag, str(path)]


def master_chain(gain: float) -> str:
    return f"volume={gain:.2f}dB,alimiter=limit=0.79:level=false:attack=5:release=60:latency=1,aresample=48000"


def measure(job: Job) -> float | None:
    """Gain (dB) that brings the mix to the target; re-measured after limiting. None = silent."""
    base = audio_chains(job.g.chains, job.a)

    def level(filters: str):
        graph = ";".join(base + [f"[{job.a}]{filters}loudnorm=print_format=json[aout]"])
        cmd = ["ffmpeg", "-hide_banner", "-nostats", *_inputs(job), *_graph_args(job, graph, "measure.txt"),
               "-map", "[aout]", "-t", f"{job.duration:.3f}", "-f", "null", "-"]
        return parse_loudnorm(run(cmd).stderr)

    first = level("")
    if first is None:
        job.warnings.append("loudness measurement failed; audio left at its original level")
        return 0.0
    if first["input_i"] < -65:
        job.warnings.append("audio is silent or nearly silent; loudness normalization skipped")
        return None
    gain = job.target - first["input_i"]
    for _ in range(3):
        check = level(master_chain(gain) + ",")
        if check is None or abs(job.target - check["input_i"]) <= 0.5:
            break
        gain += job.target - check["input_i"]
        gain = min(gain, job.target - first["input_i"] + 8)
    if gain > 20:
        job.warnings.append(f"source audio is very quiet (+{gain:.0f} dB applied); background noise is amplified")
    return gain


def command(job: Job, output: Path, gain: float | None = 0.0) -> list[str]:
    st = job.meta
    chains = list(job.g.chains)
    audio_out = None
    if job.a:
        if gain is None or not job.normalize:
            chains.append(f"[{job.a}]anull[aout]")
        else:
            chains.append(f"[{job.a}]{master_chain(gain)}[aout]")
        audio_out = "[aout]"
    preview = float(job.spec.get("preview_seconds") or 0)
    limit = min(job.duration, preview) if preview else job.duration
    cmd = ["ffmpeg", "-hide_banner", "-nostats", "-y", *_inputs(job), *_graph_args(job, ";".join(chains), "graph.txt"),
           "-map", f"[{job.v}]"]
    cmd += ["-map", audio_out, "-c:a", "aac", "-b:a", "192k"] if audio_out else ["-an"]
    encoder = pick_encoder(job.spec.get("encoder") or "libx264")
    crf = str(job.spec.get("crf") or st.get("crf", 18))
    if encoder == "libx264":
        speed = "veryfast" if float(job.spec.get("proxy") or 1) < 1 else st.get("x264", "medium")
        cmd += ["-c:v", encoder, "-crf", crf, "-preset", speed]
        if st.get("tune"):
            cmd += ["-tune", st["tune"]]
    else:
        cmd += ["-c:v", encoder, *ENCODERS[encoder]]
        cmd += ["-cq", crf] if encoder == "h264_nvenc" else []
    cmd += ["-pix_fmt", "yuv420p", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
            "-movflags", "+faststart", "-t", f"{limit:.3f}", str(output)]
    return cmd


def render(job: Job, output: Path, overwrite: bool) -> dict:
    try:
        guard_output(output, job.sources, overwrite)
        gain = (measure(job) if job.normalize else 0.0) if job.a else 0.0
        log = render_atomic(command(job, output, gain), output, overwrite, job.sources)
        job.warnings += [f"caption font problem: {x}" for x in font_warnings(log)]
        info = probe(output)
        return {k: info.get(k) for k in ("path", "duration", "width", "height", "fps", "has_audio")}
    finally:
        if job.tmp:
            shutil.rmtree(job.tmp, ignore_errors=True)
