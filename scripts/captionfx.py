#!/usr/bin/env python3
"""20 caption styles applied as a separate pass over a finished master (so any preset mixes with any style)."""
from __future__ import annotations

import argparse
import json
import re
import shutil
import struct
import tempfile
from pathlib import Path

import captions as cap
import detect
import models
from common import FONTS_DIR, FULL_MASK, UserError, cli, filter_path, font_warnings, guard_output, probe, render_atomic, run, write_atomic

WHITE, BLACK, YELLOW, CYAN, MAGENTA = "&H00FFFFFF", "&H00000000", "&H0000E5FF", "&H00FFE500", "&H00E03DFF"
BOLD, BLACKF, REG, SERIF = ("Vazirmatn", -1), ("Vazirmatn Black", 0), ("Vazirmatn", 0), ("Noto Naskh Arabic", 0)

# id: name, font, size (share of the short side), words per cue, chars per line, anchor, kind
STYLES = {
    1: ("Word Pop", BLACKF, .13, 1, 20, "low", "pop"), 2: ("Kinetic Typography", BLACKF, .085, 4, 16, "low", "kinetic"),
    3: ("Karaoke Highlight", BOLD, .064, 6, 22, "bottom", "karaoke"), 4: ("Editorial Serif", SERIF, .066, 8, 28, "bottom", "serif"),
    5: ("Glass Capsule", BOLD, .056, 6, 24, "bottom", "glass"), 6: ("Liquid Glass", BOLD, .056, 6, 24, "bottom", "liquid"),
    7: ("Native Minimal", REG, .047, 8, 30, "bottom", "plain"), 8: ("Comic Bubble", BLACKF, .058, 5, 16, "above", "bubble"),
    9: ("Speaker Colors", BOLD, .064, 6, 22, "bottom", "speaker"), 10: ("Behind Subject", BLACKF, .17, 2, 11, "upper", "behind"),
    11: ("Spatial Text", BLACKF, .078, 3, 12, "beside", "spatial"), 12: ("Marker Highlight", BOLD, .066, 6, 22, "bottom", "marker"),
    13: ("Typewriter", BOLD, .060, 7, 24, "bottom", "typewriter"), 14: ("Paper Cutout", BLACKF, .060, 4, 16, "bottom", "paper"),
    15: ("Neon Outline", BLACKF, .082, 3, 14, "low", "neon"), 16: ("Magazine Layout", BLACKF, .10, 6, 18, "low", "magazine"),
    17: ("Floating Labels", BOLD, .046, 4, 16, "beside", "floating"), 18: ("Data Captions", BOLD, .060, 7, 22, "bottom", "data"),
    19: ("Bilingual Glass", BOLD, .050, 12, 30, "bottom", "bilingual"), 20: ("Adaptive Captions", BOLD, .066, 5, 20, "bottom", "adaptive"),
}
NEEDS = {10: "matte model (falls back to normal top captions)", 19: "translations in the transcript",
         9: "speaker labels in the transcript (otherwise one colour)", 11: "face tracking for placement (else sides)",
         17: "face tracking for placement (else sides)"}
STOP = cap.NO_LINE_END | cap.NO_LINE_START | {"من", "تو", "ما", "شما", "می‌کنم", "کنید", "شد", "این", "یه", "you", "is", "it", "we"}


def family_name(font: Path) -> str | None:
    """Family name from a TTF/OTF name table (to use a locally licensed font such as Kalameh)."""
    data = font.read_bytes()
    for i in range(struct.unpack(">H", data[4:6])[0]):
        tag, _, off, _ = struct.unpack(">4sIII", data[12 + 16 * i:28 + 16 * i])
        if tag == b"name":
            _, count, start = struct.unpack(">HHH", data[off:off + 6])
            for k in range(count):
                plat, _, _, name_id, length, pos = struct.unpack(">6H", data[off + 6 + 12 * k:off + 18 + 12 * k])
                if name_id == 1:
                    raw = data[off + start + pos:off + start + pos + length]
                    return raw.decode("utf-16-be" if plat in (0, 3) else "latin-1", "replace")
    return None


def fonts_for(brand: dict, work: Path) -> tuple[Path, str | None]:
    """Bundled fonts plus the brand's local folder; Kalameh is used only if the user supplies it."""
    folder = brand.get("font_dir")
    if not folder:
        return FONTS_DIR, None
    local = sorted(p for p in Path(folder).glob("*") if p.suffix.lower() in (".ttf", ".otf"))
    if not local:
        raise UserError(f"no .ttf/.otf in font_dir {folder}")
    target = work / "fonts"
    target.mkdir()
    for p in [*FONTS_DIR.glob("*.ttf"), *local]:
        shutil.copy(p, target / p.name)
    wanted = str(brand.get("font", "kalameh")).lower()
    match = next((p for p in local if wanted in p.name.lower()), None)
    return target, family_name(match) if match else None


def clean_key(word: str) -> str:
    return re.sub(r"[^\w\u0600-\u06ff]", "", word)


def keyword(words: list[str]) -> int:
    def score(i):
        w = clean_key(words[i])
        return len(w) + 10 * bool(re.search("[0-9۰-۹]", w)) - 8 * (w in STOP)
    return max(range(len(words)), key=score)


def language_of(text: str) -> str:
    return "fa" if cap.is_rtl(text) else "en"


def localised(segments: list[dict], lang: str) -> list[dict]:
    """Source text or a supplied translation; translations are never invented here."""
    out, missing = [], []
    for n, seg in enumerate(segments):
        source = " ".join(w["w"] for w in cap.words_of(seg))
        if not source:
            continue
        item = dict(seg)
        if lang == "bilingual":
            other = "en" if language_of(source) == "fa" else "fa"
            item["secondary"] = (seg.get("translations") or {}).get(other)
            if not item["secondary"]:
                missing.append(n)
        elif lang != "auto" and language_of(source) != lang:
            text = (seg.get("translations") or {}).get(lang)
            if not text:
                missing.append(n)
                continue
            words = cap.words_of(seg)
            item = {"start": words[0]["s"], "end": words[-1]["e"], "text": text, "speaker": seg.get("speaker")}
        out.append(item)
    if missing:
        raise UserError(f"no {lang} translation for segment(s) {missing[:10]}. Run `captionfx.py template`, translate "
                        "it, have the user review it, then pass that file.")
    return out


def cues_for(segments, style: int, lang: str, digits: str) -> list[dict]:
    _, _, _, max_words, max_chars, _, kind = STYLES[style]
    cues = []
    for seg in segments:
        chunks = cap.chunks_of([seg], max_words, max_chars, digits)
        second = seg.get("secondary", "")
        second_words = second.split()
        for n, chunk in enumerate(chunks):
            a, b = n * len(second_words) // len(chunks), (n + 1) * len(second_words) // len(chunks)
            cues.append({"words": [w["w"] for w in chunk], "times": [w["s"] for w in chunk], "start": chunk[0]["s"],
                         "end": chunk[-1]["e"], "secondary": " ".join(second_words[a:b]), "speaker": seg.get("speaker")})
    for i, c in enumerate(cues):
        c["end"] = max(c["end"], c["start"] + 0.7)
        if i + 1 < len(cues):
            nxt = cues[i + 1]["start"]
            c["end"] = nxt if nxt - c["end"] < 0.3 else min(c["end"], nxt)
    return [c for c in cues if c["end"] - c["start"] > 0.05]


def block(words, layout, rtl, tag=None) -> str:
    """Join words into lines; tag(i) returns override tags for one word (reset afterwards)."""
    lines = []
    for line in layout:
        parts = []
        for i in line:
            t = tag(i) if tag else ""
            parts.append(("{" + t + "}" + words[i] + "{\\r}") if t else words[i])
        edge = cap.RLM if rtl else cap.LRM
        lines.append(edge + " ".join(parts) + edge)
    return "\\N".join(lines)


def rounded(x0, y0, x1, y1, r) -> str:
    r = int(min(r, (x1 - x0) / 2, (y1 - y0) / 2))
    x0, y0, x1, y1 = int(x0), int(y0), int(x1), int(y1)
    return (f"m {x0 + r} {y0} l {x1 - r} {y0} b {x1} {y0} {x1} {y0} {x1} {y0 + r} l {x1} {y1 - r} "
            f"b {x1} {y1} {x1} {y1} {x1 - r} {y1} l {x0 + r} {y1} b {x0} {y1} {x0} {y1} {x0} {y1 - r} "
            f"l {x0} {y0 + r} b {x0} {y0} {x0} {y0} {x0 + r} {y0}")


def drawing(start, end, path, tags, layer=0) -> str:
    return cap.event(start, end, "Draw", "{\\an7\\pos(0,0)" + tags + "\\p1}" + path + "{\\p0}", layer)


def luminance(video: str, t: float, box) -> float:
    x0, y0, x1, y1 = (max(0, int(v)) for v in box)
    raw = __import__("subprocess").run(["ffmpeg", "-v", "error", "-ss", f"{t:.2f}", "-i", video, "-frames:v", "1", "-vf",
                                        f"crop={max(2, x1 - x0)}:{max(2, y1 - y0)}:{x0}:{y0},scale=1:1:flags=area",
                                        "-pix_fmt", "gray", "-f", "rawvideo", "-"], capture_output=True).stdout
    return raw[0] if raw else 0


def face_box(faces, t: float, w: int, h: int):
    """Area the face occupies around time t (union of nearby detections, padded), so text stays clear of it."""
    if not faces:
        return None
    near = [f for f in faces if abs(f[0] - t) <= 1.6] or faces  # turned heads are missed for a while
    boxes = [(cx * w - fw * w * 0.55, cy * h - fw * w * 0.75, cx * w + fw * w * 0.55, cy * h + fw * w * 0.75)
             for _, cx, cy, fw in near]
    pad = 0.12 * max(b[2] - b[0] for b in boxes)
    return (min(b[0] for b in boxes) - pad, min(b[1] for b in boxes) - pad,
            max(b[2] for b in boxes) + pad, max(b[3] for b in boxes) + pad)


def overlaps(a, b) -> bool:
    return bool(a and b and a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3])


def subject_top(matte: Path, t: float, h: int, left: float, right: float, pre: str = "") -> float | None:
    """First row where the subject covers a fifth of the given width, in canvas pixels.

    `pre` is the filter chain that frames the matte like the picture (cover crop); without it the matte is
    read as it is, which is right only when it already has the picture's framing."""
    if pre:
        cmd = ["ffmpeg", "-v", "error", "-i", str(matte), "-vf", f"{pre},trim=start={t:.2f}:duration=0.5,"
               "scale=64:128:flags=area", "-frames:v", "1", "-pix_fmt", "gray", "-f", "rawvideo", "-"]
    else:
        cmd = ["ffmpeg", "-v", "error", "-ss", f"{t:.2f}", "-i", str(matte), "-frames:v", "1", "-vf",
               "scale=64:128:flags=area", "-pix_fmt", "gray", "-f", "rawvideo", "-"]
    raw = __import__("subprocess").run(cmd, capture_output=True).stdout
    for row in range(len(raw) // 64):
        a, b = max(0, int(left * 64)), min(64, int(right * 64) + 1)
        if sum(v > 128 for v in raw[row * 64 + a:row * 64 + b]) >= 0.2 * (b - a):
            return row / 128 * h
    return None


def build(cues, style: int, w: int, h: int, safe: dict, faces, video: str, brand: dict, work: Path,
          matte: Path | None = None) -> dict:
    """ASS text for the style plus glass panels, behind-subject flag and notes."""
    name, (font, bold), scale, _, max_chars, anchor, kind = STYLES[style]
    fonts, custom = fonts_for(brand, work)
    if custom and font.startswith("Vazirmatn"):
        font, bold = custom, -1
    accent = brand.get("accent_ass", YELLOW)
    short = min(w, h)
    size = int(short * scale)
    side = int(w * safe["side"])
    limit = w - 2 * side - size
    notes: list[str] = []
    plans = []
    for c in cues:
        words = c["words"]
        layout = cap.wrap(words, max_chars if w <= h else int(max_chars * 1.6))
        plans.append((layout, cap.is_rtl(" ".join(words))))
    texts = [" ".join(c["words"][i] for i in line) for c, (layout, _) in zip(cues, plans) for line in layout]
    widths = cap.measure_widths([cap.mark(t) for t in texts], size, font, bold, fonts)
    widest = max(widths or [0])
    if widest > limit:
        size = max(int(size * limit / widest), int(size * 0.55))
        notes.append(f"caption size reduced to {size}px to stay inside the safe area")
        widths = [int(x * size / int(short * scale)) for x in widths]
    second = [c["secondary"] for c in cues]
    second_size = int(size * 0.74)
    widths2 = cap.measure_widths([cap.mark(t or " ") for t in second], second_size, font, bold, fonts) if any(second) else []
    speakers: dict = {}
    events, panels, k, flat = [], [], 0, iter(widths)
    hidden_face = 0
    for n, (c, (layout, rtl)) in enumerate(zip(cues, plans)):
        words, s, e = c["words"], c["start"], c["end"]
        key = keyword(words)
        line_w = max([next(flat) for _ in layout] or [0])
        height = int(len(layout) * size * 1.28)
        if kind in ("kinetic", "magazine", "data"):
            height = int(height * 1.35)
        if c["secondary"]:
            line_w = max(line_w, widths2[n])
            height += int(second_size * 1.35)
        face = face_box(faces, (s + e) / 2, w, h)
        top, bottom = h * safe["top"] + height / 2, h * (1 - safe["bottom"]) - height / 2
        spots = {"bottom": [bottom, top], "low": [h * 0.68, bottom, top], "upper": [h * 0.3, top],
                 "above": [max(top, (face[1] - height * 0.7) if face else top), bottom],
                 "beside": [bottom, top]}[anchor]
        x = w / 2
        if anchor == "beside":
            left = (face and (face[0] + face[2]) / 2 > w / 2) if face else bool(n % 2)
            x = min(max(side + line_w / 2 + 8, w * (0.27 if left else 0.73)), w - side - line_w / 2 - 8)
            beside = (face[1] + face[3]) / 2 + (height if n % 2 else -height) if face else h * 0.6
            below, over = (face[3] + height * 0.7, face[1] - height * 0.7) if face else (bottom, top)
            spots = [min(max(top, v), bottom) for v in (beside, below, over, bottom, top)]
        box = lambda cy: (x - line_w / 2, cy - height / 2, x + line_w / 2, cy + height / 2)
        y = next((cy for cy in spots if not overlaps(box(cy), face) or kind == "behind"), spots[0])
        if kind == "behind" and matte:
            head = subject_top(matte, (s + e) / 2, h, (x - line_w / 2) / w, (x + line_w / 2) / w)
            if head is not None:  # let the subject cover the lower part of the words
                y = min(max(top, head), bottom)
        hidden_face += overlaps(box(y), face) and kind != "behind"
        x, y = int(x), int(y)
        pos = f"{{\\an5\\pos({x},{y})}}"
        steps = [(c["times"][i] if i else s, c["times"][i + 1] if i + 1 < len(words) else e, i) for i in range(len(words))]
        steps = [(a, b, i) for a, b, i in steps if b - a > 0.02]
        pad_x, pad_y = int(size * 0.55), int(size * 0.3)
        x0, y0, x1, y1 = x - line_w / 2 - pad_x, y - height / 2 - pad_y, x + line_w / 2 + pad_x, y + height / 2 + pad_y
        add = lambda a, b, text, layer=1, style_="Cap": events.append(cap.event(a, b, style_, text, layer))

        if kind == "pop":
            colour = accent if n % 3 == 2 else WHITE
            add(s, e, f"{{\\an5\\pos({x},{y})\\1c{colour}&\\fscx55\\fscy55\\t(0,90,\\fscx110\\fscy110)"
                      f"\\t(90,160,\\fscx100\\fscy100)}}" + block(words, layout, rtl))
        elif kind == "kinetic":
            for a, b, i in steps:
                def tag(j, i=i):
                    extra = f"\\fs{int(size * 1.3)}\\1c{accent}&" if j == key else ""
                    if j > i:
                        return extra + "\\alpha&HFF&"
                    return extra + ("\\alpha&HC0&\\t(0,110,\\alpha&H00&)" if j == i else "")
                add(a, b, pos + block(words, layout, rtl, tag))
        elif kind == "karaoke":
            for a, b, i in steps:
                add(a, b, pos + block(words, layout, rtl, lambda j, i=i: f"\\1c{accent}&" if j <= i else "\\1a&H50&"))
        elif kind == "speaker":
            who = c["speaker"] if c["speaker"] is not None else "-"
            colour = speakers.setdefault(who, [WHITE, YELLOW, CYAN, MAGENTA][len(speakers) % 4])
            add(s, e, f"{{\\an5\\pos({x},{y})\\1c{colour}&\\fad(80,60)}}" + block(words, layout, rtl))
        elif kind == "serif":
            add(s, e, f"{{\\an5\\pos({x},{y})\\fad(250,200)}}" + block(words, layout, rtl))
            events.append(drawing(s, e, rounded(x - size, y + height / 2 + 6, x + size, y + height / 2 + 9, 1),
                                  f"\\1c{accent}&\\bord0\\shad0\\fad(250,200)"))
        elif kind in ("glass", "liquid", "bilingual"):
            panels.append((s, e, x0, y0, x1, y1, (y1 - y0) / 2 if len(layout) == 1 and not c["secondary"] else size * 0.7))
            events.append(drawing(s, e, rounded(x0, y0, x1, y1, panels[-1][6]),
                                  f"\\1a&HFF&\\3c{WHITE}&\\3a&H{'50' if kind == 'liquid' else '90'}&\\bord"
                                  f"{3 if kind == 'liquid' else 2}\\shad0\\blur{1.5 if kind == 'liquid' else 0.5}"))
            if kind == "liquid":
                events.append(drawing(s, e, rounded(x0 + size * .5, y0 + 5, x1 - size * .5, y0 + 9, 2),
                                      f"\\1c{WHITE}&\\1a&H60&\\bord0\\shad0\\blur3"))
            body = block(words, layout, rtl)
            if c["secondary"]:
                edge = cap.RLM if cap.is_rtl(c["secondary"]) else cap.LRM
                body += f"\\N{{\\fs{second_size}\\1c{accent}&}}" + edge + c["secondary"] + edge
            add(s, e, f"{{\\an5\\pos({x},{y})\\fad(90,70)}}" + body, 2)
        elif kind == "plain":
            add(s, e, pos + block(words, layout, rtl))
        elif kind == "bubble":
            events.append(drawing(s, e, rounded(x0, y0, x1, y1, size * 0.8), f"\\1c{WHITE}&\\3c{BLACK}&\\bord4\\shad4"))
            tail_y = y1 - 2
            events.append(drawing(s, e, f"m {x - size // 3} {int(tail_y)} l {x + size // 3} {int(tail_y)} l "
                                        f"{x - size // 4} {int(tail_y + size * 0.7)}", f"\\1c{WHITE}&\\bord0\\shad0"))
            add(s, e, pos + block(words, layout, rtl), 2)
        elif kind == "behind":
            add(s, e, f"{{\\an5\\pos({x},{y})\\fscx80\\fscy80\\t(0,160,\\fscx100\\fscy100)}}" + block(words, layout, rtl))
        elif kind == "spatial":
            lean = 26 if x < w / 2 else -26
            add(s, e, f"{{\\an5\\move({x},{y},{x},{y - size // 4})\\frx10\\fry{lean}\\fad(140,100)}}"
                      + block(words, layout, rtl, lambda j: f"\\1c{accent}&" if j == key else ""))
        elif kind == "marker":
            add(s, e, pos + block(words, layout, rtl, lambda j: f"\\1a&HFF&\\3c{accent}&\\bord{int(size * .2)}"
                                  "\\shad0\\blur2" if j == key else "\\alpha&HFF&"), 0)
            add(s, e, pos + block(words, layout, rtl, lambda j: f"\\1c{BLACK}&\\bord0\\shad0" if j == key else ""), 1)
        elif kind == "typewriter":
            for a, b, i in steps:
                add(a, b, pos + block(words, layout, rtl, lambda j, i=i: "\\alpha&HFF&" if j > i else ""))
        elif kind == "paper":
            tilt = ((n * 37) % 7 - 3) * 0.8
            add(s, e, f"{{\\an5\\pos({x},{y})\\frz{tilt:.1f}\\fscx92\\fscy92\\t(0,80,\\fscx100\\fscy100)}}"
                      + block(words, layout, rtl))
        elif kind == "neon":
            glow = MAGENTA if n % 2 == 0 else CYAN
            add(s, e, f"{{\\an5\\pos({x},{y})\\1a&HFF&\\3c{glow}&\\bord{int(size * .12)}\\blur{int(size * .14)}\\shad0}}"
                      + block(words, layout, rtl), 0)
            add(s, e, f"{{\\an5\\pos({x},{y})\\3c{glow}&\\bord3\\blur1\\shad0}}" + block(words, layout, rtl), 1)
        elif kind == "magazine":
            edge_x = int(w - side - 24) if rtl else side + 24
            al = 6 if rtl else 4
            rest = [w_ for i, w_ in enumerate(words) if i != key]
            mk = cap.RLM if rtl else cap.LRM
            add(s, e, f"{{\\an{al}\\pos({edge_x},{y - size // 2})\\1c{accent}&\\fad(120,80)}}{mk}{words[key]}{mk}")
            if rest:
                add(s, e, f"{{\\an{al}\\pos({edge_x},{y + int(size * .45)})\\fs{int(size * .5)}\\fad(200,80)}}"
                          f"{mk}{' '.join(rest)}{mk}")
            bar = edge_x + (14 if rtl else -20)
            events.append(drawing(s, e, rounded(bar, y - size, bar + 6, y + size * .75, 3), f"\\1c{accent}&\\bord0"))
        elif kind == "floating":
            drift = size // 2 if n % 2 else -size // 2
            add(s, e, f"{{\\an5\\move({x},{y},{x},{y + drift})\\fad(150,100)}}" + block(words, layout, rtl))
        elif kind == "data":
            found = next((i for i, t in enumerate(words) if re.search("[0-9۰-۹]", t)), None)
            if found is None:
                add(s, e, pos + block(words, layout, rtl))
            else:
                digits = re.search(r"[0-9۰-۹]+", words[found]).group(0)
                value = int(digits.translate(str.maketrans(cap.FA_DIGITS, "0123456789")))
                fa = digits[0] in cap.FA_DIGITS
                before, after = words[found].split(digits, 1)
                ramp = min(0.6, (e - s) / 2)
                for step in range(1, 9):
                    shown = str(round(value * step / 8)).zfill(1)
                    shown = shown.translate(str.maketrans("0123456789", cap.FA_DIGITS)) if fa else shown
                    a, b = s + ramp * (step - 1) / 8, s + ramp * step / 8 if step < 8 else e
                    add(a, b, f"{{\\an5\\pos({x},{y - size})\\fs{int(size * 2.6)}\\1c{accent}&}}{before}{shown}{after}")
                rest = [t for i, t in enumerate(words) if i != found]
                add(s, e, f"{{\\an5\\pos({x},{y + size})}}" + block(rest, cap.wrap(rest, max_chars), rtl) if rest else "")
        elif kind == "adaptive":
            bright = luminance(video, (s + e) / 2, box(y)) > 150
            big = 1.22 if len(words) <= 3 and line_w * 1.22 < limit else 1.0
            colour = f"\\1c{BLACK}&\\3c{WHITE}&\\bord6" if bright else f"\\1c{WHITE}&\\3c{BLACK}&\\bord6"
            add(s, e, f"{{\\an5\\pos({x},{y})\\fs{int(size * big)}{colour}\\fad(80,60)}}" + block(words, layout, rtl))
    if hidden_face:
        notes.append(f"{hidden_face} cue(s) could not avoid the face; check them")
    if kind == "speaker" and set(speakers) == {"-"}:
        notes.append("no speaker labels in the transcript: one colour used (identities are never guessed)")
    outline, border, colour, edge, shadow = 4, 1, WHITE, BLACK, None
    if kind in ("glass", "liquid", "bilingual"):
        outline = 1
    elif kind in ("serif", "plain"):
        outline, edge = 2, "&H40000000"
    elif kind == "bubble":
        outline, colour = 0, "&H00101010"
    elif kind == "paper":
        outline, border, colour, edge = int(size * .28), 3, "&H00202020", "&H00E6F0F5"
    elif kind == "floating":
        outline, border, edge = int(size * .3), 3, "&H00302018"
    elif kind in ("pop", "behind", "kinetic"):
        outline = max(6, size // 12)
    styles = [cap.style_line("Cap", font, size, bold, outline, border, 5, side, side, 0, edge=edge, colour=colour),
              cap.style_line("Draw", font, size, 0, 0, 1, 7, 0, 0, 0)]
    ass = cap.header(w, h, styles) + "\n".join(x for x in events if x) + "\n"
    return {"ass": ass, "panels": panels, "kind": kind, "notes": notes, "fonts": fonts, "size": size, "name": name}


def apply(video: str, segments: list[dict], style: int, out: Path, lang: str = "auto", safe: dict | None = None,
          brand: dict | None = None, digits: str = "keep", overwrite: bool = False, crf: int = 18,
          sidecars: bool = True, protected: list | None = None) -> dict:
    if style not in STYLES:
        raise UserError("caption style must be 1..20")
    info = probe(video)
    w, h = info["width"], info["height"]
    guard_output(out, [video, *(protected or [])], overwrite)
    safe = safe or {"top": 0.10, "bottom": 0.20 if h > w else 0.08, "side": 0.07}
    brand = brand or {}
    mode = "bilingual" if style == 19 and lang == "auto" and any(s.get("translations") for s in segments) else lang
    notes = []
    if style == 19 and mode != "bilingual":
        notes.append("bilingual glass without translations: showing one language")
    cues = cues_for(localised(segments, mode), style, mode, digits)
    if not cues:
        raise UserError("no caption text found")
    faces = detect.faces(video)
    work = Path(tempfile.mkdtemp(prefix="vep-cap-"))
    try:
        matte = None
        if STYLES[style][6] == "behind":
            try:
                matte = work / "matte.mp4"
                if models.matte_video(video, matte) < 0.2:
                    raise UserError("no clear subject found")
            except UserError as exc:
                matte = None
                notes.append(f"behind-subject unavailable ({exc}); text is drawn on top instead")
        built = build(cues, style, w, h, safe, faces, str(video), brand, work, matte)
        ass = work / "captions.ass"
        ass.write_text(built["ass"], encoding="utf-8-sig")
        sub = lambda p: f"subtitles=filename={filter_path(p.as_posix())}:fontsdir={filter_path(built['fonts'].as_posix())}"
        cmd = ["ffmpeg", "-hide_banner", "-nostats", "-y", "-i", str(video)]
        if built["panels"]:
            mask = work / "mask.ass"
            mask.write_text(cap.header(w, h, [cap.style_line("Draw", "Vazirmatn", 20, 0, 0, 1, 7, 0, 0, 0)])
                            + "\n".join(drawing(a, b, rounded(x0, y0, x1, y1, r), "\\bord0\\shad0\\1c&H00FFFFFF&")
                                        for a, b, x0, y0, x1, y1, r in built["panels"]) + "\n", encoding="utf-8-sig")
            if built["kind"] == "liquid":  # magnified, lightly blurred backdrop reads as refraction
                glass = (f"scale={int(w * 1.08) // 2 * 2}:{int(h * 1.08) // 2 * 2},crop={w}:{h},"
                         f"gblur=sigma={w / 130:.1f},lutrgb=r='val*0.62+34':g='val*0.62+36':b='val*0.62+42'")
            else:
                glass = f"gblur=sigma={w / 55:.1f},lutrgb=r='val*0.45+18':g='val*0.45+18':b='val*0.45+22'"
            graph = (f"color=c=black:s={w}x{h}:r={info['fps']:.6g}:d={info['duration']:.3f},{sub(mask)},format=gbrp[m];"
                     f"[0:v]format=gbrp,split[a][b];[b]{glass}[g];[a][g][m]maskedmerge,format=yuv420p,{sub(ass)}[v]")
        elif matte:
            cmd += ["-i", str(matte)]
            graph = (f"[0:v]split[bg][fg];[bg]{sub(ass)}[t];[1:v]fps={info['fps']:.6g},scale={w}:{h},{FULL_MASK}[m];"
                     f"[fg][m]alphamerge[c];[t][c]overlay=eof_action=repeat,format=yuv420p[v]")
        else:
            graph = f"[0:v]{sub(ass)},format=yuv420p[v]"
        cmd += ["-filter_complex", graph, "-map", "[v]", "-map", "0:a?", "-c:a", "copy", "-c:v", "libx264", "-crf",
                str(crf), "-preset", "veryfast" if w < 600 else "medium", "-movflags", "+faststart", "-t",
                f"{info['duration']:.3f}", str(out)]
        log = render_atomic(cmd, out, overwrite, [video, *(protected or [])])
        notes += built["notes"] + [f"font problem: {x}" for x in font_warnings(log)]
        files, skipped = export(cues, built["ass"], out.with_suffix(""), overwrite, [video, *(protected or [])]) if sidecars else ([], [])
        if skipped:
            notes.append(f"kept existing file(s), not overwritten: {', '.join(skipped)}")
        return {"output": str(out), "style": built["name"], "cues": len(cues), "notes": notes, "files": files}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def export(cues: list[dict], ass: str, stem: Path, overwrite: bool = False, protected: list | None = None) -> tuple:
    """Editable sidecars: SRT, VTT, ASS and structured JSON."""
    text = lambda c: " ".join(c["words"]) + (("\n" + c["secondary"]) if c["secondary"] else "")
    srt = "\n".join(f"{i}\n{cap.srt_stamp(c['start'])} --> {cap.srt_stamp(c['end'])}\n{text(c)}\n"
                    for i, c in enumerate(cues, 1))
    vtt = "WEBVTT\n\n" + "\n".join(f"{cap.srt_stamp(c['start']).replace(',', '.')} --> "
                                   f"{cap.srt_stamp(c['end']).replace(',', '.')}\n{text(c)}\n" for c in cues)
    data = {"cues": [{"start": round(c["start"], 3), "end": round(c["end"], 3), "text": " ".join(c["words"]),
                      "secondary": c["secondary"] or None, "speaker": c["speaker"]} for c in cues]}
    out = {".srt": srt, ".vtt": vtt, ".ass": ass, ".captions.json": json.dumps(data, ensure_ascii=False, indent=1)}
    keep = {Path(p).resolve() for p in protected or []}
    written, skipped = [], []
    for suffix, body in out.items():
        target = Path(str(stem) + suffix)
        if target.resolve() in keep or target.is_symlink() or (target.exists() and not overwrite):
            skipped.append(target.name)
            continue
        try:
            write_atomic(target, body, list(keep), overwrite)
        except UserError:
            skipped.append(target.name)
            continue
        written.append(str(target))
    return written, skipped


def template(source: Path, lang: str) -> dict:
    """Segments with an empty translation field for the host model or the user to fill and review."""
    return {"instructions": f"Fill translations.{lang} faithfully; keep names; do not add claims. Needs human review.",
            "segments": [{**s, "translations": {**(s.get("translations") or {}), lang: ""}}
                         for s in cap.load_segments(source)]}


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    a_ = sub.add_parser("apply")
    a_.add_argument("video")
    a_.add_argument("captions", type=Path)
    a_.add_argument("--style", type=int, default=5)
    a_.add_argument("--out", type=Path, required=True)
    a_.add_argument("--lang", choices=["auto", "fa", "en", "bilingual"], default="auto")
    a_.add_argument("--digits", choices=["keep", "fa", "en"], default="keep")
    a_.add_argument("--brand", type=Path)
    a_.add_argument("--overwrite", action="store_true", help="deprecated compatibility flag; existing outputs are never replaced")
    t = sub.add_parser("template")
    t.add_argument("captions", type=Path)
    t.add_argument("--lang", choices=["fa", "en"], default="en")
    t.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    if a.cmd == "list":
        for n, s in STYLES.items():
            print(f"{n:2} {s[0]}" + (f"  [needs {NEEDS[n]}]" if n in NEEDS else ""))
    elif a.cmd == "template":
        if a.out.exists():
            raise UserError(f"{a.out} exists")
        write_atomic(a.out, json.dumps(template(a.captions, a.lang), ensure_ascii=False, indent=1), [a.captions])
    else:
        brand = json.loads(a.brand.read_text("utf-8")) if a.brand else None
        print(json.dumps(apply(a.video, cap.load_segments(a.captions), a.style, a.out, a.lang, brand=brand,
                               digits=a.digits, overwrite=a.overwrite, protected=[a.captions] + ([a.brand] if a.brand else [])), ensure_ascii=False,
                         indent=1))
    return 0


if __name__ == "__main__":
    cli(main)
