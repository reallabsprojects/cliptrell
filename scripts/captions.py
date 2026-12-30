#!/usr/bin/env python3
"""Persian/RTL-safe captions: SRT/VTT/JSON -> ASS, proofreading round-trip, overlays, checks.

Text stays in logical Unicode order: libass (HarfBuzz + FriBidi) does shaping and BiDi.
Never pre-shape or reverse the text.
"""
from __future__ import annotations

import argparse
import difflib
import json
import re
from pathlib import Path

from common import (ASPECTS, FONTS_DIR, UserError, cli, filter_path, font_warnings, need_tools,
                    read_json, run, write_atomic, render_atomic)

RLM, LRM, ZWNJ = "\u200f", "\u200e", "\u200c"
FA = "\u0621-\u064a\u067e\u0686\u0698\u06a9\u06af\u06cc\u06c0\u06c2\u064b-\u0655"
FA_DIGITS = "۰۱۲۳۴۵۶۷۸۹"
PRESETS = {  # font, size (fraction of short side), outline, box, words per cue, chars per line
    "hormozi": dict(font="Vazirmatn Black", size=0.11, bold=0, outline=9, box=False, words=3, chars=14),
    "clean": dict(font="Vazirmatn", size=0.064, bold=-1, outline=5, box=False, words=6, chars=22),
    "boxed": dict(font="Vazirmatn", size=0.060, bold=-1, outline=12, box=True, words=6, chars=22),
    "doc": dict(font="Vazirmatn", size=0.052, bold=-1, outline=3, box=False, words=9, chars=30),
}
NO_LINE_END = {"از", "به", "در", "با", "که", "و", "تا", "برای", "بی", "یک", "یه", "این", "آن", "اون", "هر", "چه",
               "یا", "اما", "ولی", "the", "a", "an", "of", "to", "and", "or", "in", "on", "for", "with"}
NO_LINE_START = {"را", "رو", "هم", "ها", "های", "است"}


def is_rtl(text: str) -> bool:
    """Base direction by the majority language, so «Claude Code خیلی خوبه» stays right-to-left."""
    words = text.split()
    fa = sum(bool(re.search(f"[{FA}\u0590-\u05ff]", w)) for w in words)
    latin = sum(bool(re.search("[A-Za-z]", w)) for w in words)
    return fa > 0 and fa >= latin


def mark(text: str) -> str:
    """Pin the paragraph direction for libass' auto-detection."""
    if is_rtl(text):
        return RLM + text + RLM
    return LRM + text + LRM if re.search(f"[{FA}]", text) else text


def normalize(text: str, digits: str = "keep") -> str:
    """Persian letters, half-spaces, punctuation; optional digit conversion."""
    text = re.sub(r"<[^>]+>|\{\\[^}]*\}", "", text)
    text = text.replace("\u064a", "\u06cc").replace("\u0643", "\u06a9").replace("\u0649", "\u06cc")
    text = text.translate({0x0660 + i: FA_DIGITS[i] for i in range(10)})
    text = text.replace("\\", "\uff3c").replace("{", "(").replace("}", ")")
    text = " ".join(text.split())
    if is_rtl(text):
        text = re.sub(f"(?<![{FA}{ZWNJ}])(ن?می) (?=[{FA}])", "\\1" + ZWNJ, text)
        text = re.sub(f"([{FA}]ه) ی(?![{FA}])", "\\1" + ZWNJ + "ی", text)  # ezafe: «پروژه ی»
        text = re.sub(f"([{FA}]) (ها|های|هایی|هام|هات|هاش|ترین)(?![{FA}{ZWNJ}])", "\\1" + ZWNJ + "\\2", text)
        text = re.sub(f"(?<=[{FA}{FA_DIGITS}]) ?\\?", "؟", text)
        text = re.sub(f"(?<=[{FA}]) ?,", "،", text)
        text = re.sub(f"(?<=[{FA}]) ?;", "؛", text)
        text = re.sub(r" +([،؛؟!.:])(?=\s|$)", r"\1", text)
        text = re.sub(f"([،؛؟])(?=[{FA}])", r"\1 ", text)
    if digits != "keep":
        table = str.maketrans("0123456789", FA_DIGITS) if digits == "fa" else str.maketrans(FA_DIGITS, "0123456789")
        text = " ".join(w if re.search("[A-Za-z]", w) else w.translate(table) for w in text.split(" "))
    return text


def seconds(stamp: str) -> float:
    total = 0.0
    for part in stamp.strip().replace(",", ".").split(":"):
        total = total * 60 + float(part)
    return total


def load_segments(path: Path) -> list[dict]:
    path = Path(path)
    if not path.is_file():
        raise UserError(f"file not found: {path}")
    if path.suffix.lower() == ".json":
        data = read_json(path)
        items = data.get("segments", []) if isinstance(data, dict) else data
        if items and "word" in items[0]:
            items = [{"start": items[0]["start"], "end": items[-1]["end"], "words": items}]
        return items
    out = []
    for block in re.split(r"\n\s*\n", path.read_text(encoding="utf-8-sig").replace("\r", "")):
        lines = block.strip().split("\n")
        for i, line in enumerate(lines):
            if "-->" in line:
                try:
                    start, end = line.split("-->")
                    out.append({"start": seconds(start), "end": seconds(end.split()[0]),
                                "text": " ".join(lines[i + 1:])})
                except ValueError:
                    raise UserError(f"bad timestamp in {path.name}: {line!r}")
                break
    return out


def words_of(seg: dict) -> list[dict]:
    if seg.get("words"):
        return [{"w": str(x.get("w") or x.get("word") or x.get("text", "")).strip(), "s": float(x.get("s", x.get("start"))),
                 "e": float(x.get("e", x.get("end")))} for x in seg["words"]
                if str(x.get("w") or x.get("word") or x.get("text", "")).strip()]
    words = str(seg.get("text", "")).split()
    start, end = float(seg["start"]), float(seg["end"])
    total = sum(len(w) + 1 for w in words) or 1
    out, t = [], start
    for w in words:  # estimate word timing from length
        d = (end - start) * (len(w) + 1) / total
        out.append({"w": w, "s": t, "e": t + d})
        t += d
    return out


def prepared_words(seg: dict, digits: str) -> list[dict]:
    """Normalize the whole sentence (half-spaces join words) and keep the timings aligned."""
    words = words_of(seg)
    if not words:
        return []
    fixed = normalize(" ".join(w["w"] for w in words), digits).split(" ")
    out, i = [], 0
    for token in fixed:
        if i >= len(words):
            break
        span = 1 + token.count(ZWNJ) - sum(w["w"].count(ZWNJ) for w in words[i:i + 1])
        span = max(1, min(span, len(words) - i))
        out.append({"w": token, "s": words[i]["s"], "e": words[i + span - 1]["e"]})
        i += span
    return [w for w in out if w["w"]]


def latin_pair(a: str, b: str) -> bool:
    """Two neighbouring Latin words are usually one name («Real Labs»): keep them together."""
    return bool(re.search("[A-Za-z]", a) and re.search("[A-Za-z]", b)) and not re.search(f"[{FA}]", a + b)


def split_phrase(words: list[dict], max_words: int, max_chars: int) -> list[list[dict]]:
    """Balanced cue boundaries (dynamic programming): no orphan words, no cue ending on «از/به/که»."""
    n = len(words)
    text = [w["w"] for w in words]
    total = len(" ".join(text))
    count = max(1, -(-n // max_words), -(-total // (max_chars * 2)))
    target = total / count
    best: list[tuple[float, int]] = [(0.0, 0)] + [(float("inf"), 0)] * n
    for j in range(1, n + 1):
        for i in range(max(0, j - max_words), j):
            size = len(" ".join(text[i:j]))
            if size > max_chars * 2 and j - i > 1:
                continue
            cost = best[i][0] + (size - target) ** 2 / max_chars + 12.0
            cost += 25 * (j - i == 1 and n > 1) + 15 * (j < n and text[j - 1] in NO_LINE_END)
            cost += 15 * (j < n and text[j] in NO_LINE_START) + 30 * (j < n and latin_pair(text[j - 1], text[j]))
            cost -= 8 * (j < n and text[j - 1][-1] in "،,؛:")
            if cost < best[j][0]:
                best[j] = (cost, i)
    out, j = [], n
    while j > 0:
        i = best[j][1]
        out.append(words[i:j])
        j = i
    return out[::-1]


def chunks_of(segments, max_words: int, max_chars: int, digits="keep") -> list[list[dict]]:
    chunks: list[list[dict]] = []
    for seg in segments:
        phrase: list[dict] = []
        for word in prepared_words(seg, digits):
            if phrase and (word["s"] - phrase[-1]["e"] > 0.6 or phrase[-1]["w"][-1] in ".!?\u061f"):
                chunks += split_phrase(phrase, max_words, max_chars)
                phrase = []
            phrase.append(word)
        if phrase:
            chunks += split_phrase(phrase, max_words, max_chars)
    return chunks


def wrap(words: list[str], max_chars: int) -> list[list[int]]:
    """Word indexes per line, breaking where Persian readers expect it."""
    if len(" ".join(words)) <= max_chars or len(words) == 1:
        return [list(range(len(words)))]

    def cost(k):
        a, b = " ".join(words[:k]), " ".join(words[k:])
        c = max(len(a), len(b)) + 0.2 * abs(len(a) - len(b))
        c += 9 * (words[k - 1] in NO_LINE_END) + 9 * (words[k] in NO_LINE_START) + 25 * latin_pair(words[k - 1], words[k])
        c += 5 * (len(words) >= 4 and (k == 1 or k == len(words) - 1))
        c -= 6 * (words[k - 1][-1] in "،,.؛:!؟?")
        return c

    cut = min(range(1, len(words)), key=cost)
    lines = [list(range(cut)), list(range(cut, len(words)))]
    if max(len(" ".join(words[i] for i in ln)) for ln in lines) > max_chars * 1.6 and len(words) > 3:
        lines, cur = [], []
        for i, w in enumerate(words):
            if cur and len(" ".join(words[j] for j in cur + [i])) > max_chars:
                lines.append(cur)
                cur = []
            cur.append(i)
        lines.append(cur)
    return lines


def compose(words: list[str], lines: list[list[int]], active: int | None, rtl: bool) -> str:
    out = []
    for line in lines:
        parts = [("{\\1c&H00E5FF&}" + words[i] + "{\\1c&HFFFFFF&}") if i == active else words[i] for i in line]
        edge = RLM if rtl else (LRM if any(re.search(f"[{FA}]", words[i]) for i in line) else "")
        out.append(edge + " ".join(parts) + edge)
    return "\\N".join(out)


def stamp(t: float) -> str:
    cs = round(max(0.0, t) * 100)
    return f"{cs // 360000}:{cs // 6000 % 60:02}:{cs // 100 % 60:02}.{cs % 100:02}"


def header(w: int, h: int, styles: list[str]) -> str:
    return ("[Script Info]\nScriptType: v4.00+\n"
            f"PlayResX: {w}\nPlayResY: {h}\nWrapStyle: 0\nScaledBorderAndShadow: yes\n\n"
            "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
            "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, "
            "Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n" + "\n".join(styles)
            + "\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")


def style_line(name, font, size, bold, outline, border, align, ml, mr, mv, edge="&H00000000",
               colour="&H00FFFFFF") -> str:
    # Encoding -1 lets libass detect each line's base direction. Spacing must stay 0 (joined letters).
    return (f"Style: {name},{font},{size},{colour},&H0000E5FF,{edge},&H60000000,{bold},0,0,0,100,100,0,0,"
            f"{border},{outline},{0 if border == 3 else 2},{align},{ml},{mr},{mv},-1")


def event(start: float, end: float, style: str, text: str, layer: int = 0) -> str:
    return f"Dialogue: {layer},{stamp(start)},{stamp(end)},{style},,0,0,0,,{text}"


def measure_widths(lines: list[str], size: int, font: str, bold: int, fonts: Path = FONTS_DIR) -> list[int]:
    """Real rendered width of each line in pixels (one libass pass, one frame per line)."""
    if not lines:
        return []
    need_tools()
    width, height = 4000, even_(size * 2.4)
    body = header(width, height, [style_line("M", font, size, bold, 0, 1, 5, 0, 0, 0)])
    body += "".join(event(i, i + 1, "M", "{\\q2\\shad0}" + text) + "\n" for i, text in enumerate(lines))
    import tempfile
    with tempfile.TemporaryDirectory(prefix="vep-m-") as tmp:
        ass = Path(tmp) / "m.ass"
        ass.write_text(body, encoding="utf-8-sig")
        proc = run(["ffmpeg", "-hide_banner", "-nostats", "-f", "lavfi", "-i",
                    f"color=c=black:s={width}x{height}:r=1:d={len(lines)}", "-vf",
                    f"subtitles=filename={filter_path(ass.as_posix())}:fontsdir={filter_path(fonts.as_posix())},bbox",
                    "-f", "null", "-"])
    out = [0] * len(lines)
    for n, w in re.findall(r"\bn:\s*(\d+) .*?\bw:(\d+)", proc.stderr):
        if int(n) < len(out):
            out[int(n)] = int(w)
    return out


def even_(x: float) -> int:
    return max(2, int(round(x / 2)) * 2)


def build_ass(segments, size=(1080, 1920), preset="clean", highlight=False, position="bottom", margin=None,
              max_words=None, max_chars=None, digits="keep", pop=None, fonts: Path = FONTS_DIR) -> tuple[str, list[str]]:
    if preset not in PRESETS:
        raise UserError(f"unknown caption preset {preset}; use {', '.join(PRESETS)}")
    if position not in ("bottom", "middle", "top"):
        raise UserError("caption position must be bottom, middle or top")
    w, h = size
    p = PRESETS[preset]
    portrait = w <= h
    max_words = max_words or p["words"]
    max_chars = max_chars or (p["chars"] if portrait else int(p["chars"] * 1.5))
    pop = preset == "hormozi" if pop is None else pop
    default = 0.22 if h / w > 1.6 else 0.12 if h > w else 0.09 if h == w else 0.07  # clear of app UI
    align, mv = {"bottom": (2, int(h * (margin if margin is not None else default))),
                 "middle": (5, 0), "top": (8, int(h * 0.12))}[position]
    side = int(w * 0.07)
    font_size = int(min(w, h) * p["size"])
    chunks = chunks_of(segments, max_words, max_chars, digits)
    if not chunks:
        raise UserError("no caption text found")
    plans = []
    for chunk in chunks:
        words = [x["w"] for x in chunk]
        plans.append((words, wrap(words, max_chars), is_rtl(" ".join(words))))

    notes: list[str] = []
    safe = w - 2 * side - 2 * p["outline"]
    texts = [compose([words[i] for i in ln], [list(range(len(ln)))], None, rtl)
             for words, layout, rtl in plans for ln in layout]
    widest = max(measure_widths(texts, font_size, p["font"], p["bold"], fonts) or [0])
    if widest > safe:
        smaller = max(int(font_size * safe / widest * 0.98), int(font_size * 0.6))
        notes.append(f"captions: font reduced {font_size}->{smaller}px so the longest line fits the frame")
        font_size = smaller

    box = p["box"]
    lines = [header(w, h, [style_line("Cap", p["font"], font_size, p["bold"], p["outline"], 3 if box else 1,
                                      align, side, side, mv, edge="&H00141414" if box else "&H00000000")])]
    fast = 0
    for n, (chunk, (words, layout, rtl)) in enumerate(zip(chunks, plans)):
        start, end = chunk[0]["s"], max(chunk[-1]["e"], chunk[0]["s"] + 0.7)
        if n + 1 < len(chunks):
            following = chunks[n + 1][0]["s"]
            end = following if following - end < 0.3 else min(end, following)
        if end - start < 0.05:
            continue
        fast += len(" ".join(words)) / (end - start) > 22
        intro = "{\\fad(50,0)\\fscx90\\fscy90\\t(0,110,\\fscx100\\fscy100)}" if pop else ""
        if highlight:
            for i, word in enumerate(chunk):
                a = start if i == 0 else word["s"]
                b = chunk[i + 1]["s"] if i + 1 < len(chunk) else end
                if b > a:
                    lines.append(event(a, b, "Cap", (intro if i == 0 else "") + compose(words, layout, i, rtl)))
        else:
            lines.append(event(start, end, "Cap", intro + compose(words, layout, None, rtl)))
    if fast:
        notes.append(f"captions: {fast} cue(s) are faster than 22 characters per second")
    return "\n".join(lines) + "\n", notes


ROLE_STYLE = {  # font, bold, text colour, box/outline colour
    "title": ("Vazirmatn", -1, "&H00FFFFFF", "&H00000000"),
    "label": ("Vazirmatn Black", 0, "&H00FFFFFF", "&H00141414"),
    "name": ("Vazirmatn", -1, "&H00141414", "&H00FFFFFF"),
    "sub": ("Vazirmatn", 0, "&H00FFFFFF", "&H00141414"),
    "badge": ("Vazirmatn Black", 0, "&H00FFFFFF", "&H00481DE1"),
    "cta": ("Vazirmatn Black", 0, "&H00141414", "&H0000E5FF"),
    "osd": ("Vazirmatn", -1, "&H00F0F0F0", "&H00202020"),
}


def overlay_ass(w: int, h: int, items: list[dict]) -> str:
    """Titles, labels, lower thirds, badges, tickers: each item positioned in canvas fractions."""
    styles, events = [], []
    for n, it in enumerate(items):
        font, bold, colour, edge = ROLE_STYLE.get(it["role"], ROLE_STYLE["title"])
        size = int(min(w, h) * it["size"])
        text = normalize(it["text"])
        box = it.get("box", False)
        outline = int(size * 0.22) if box else max(2, size // 18)
        styles.append(style_line(f"o{n}", font, size, bold, outline, 3 if box else 1, it["align"], 0, 0, 0,
                                 edge=edge, colour=colour))
        x, y = int(w * it["x"]), int(h * it["y"])
        if it.get("shape") == "dot":
            r = max(4, size)
            k = int(r * 0.552)
            path = (f"m 0 {-r} b {k} {-r} {r} {-k} {r} 0 b {r} {k} {k} {r} 0 {r} "
                    f"b {-k} {r} {-r} {k} {-r} 0 b {-r} {-k} {-k} {-r} 0 {-r}")
            styles[-1] = style_line(f"o{n}", font, size, bold, max(2, r // 3), 1, 5, 0, 0, 0, edge="&H00FFFFFF",
                                     colour="&H00481DE1")
            events.append(event(it["start"], it["end"], f"o{n}", f"{{\\an5\\pos({x},{y})\\fad(150,150)\\p1}}{path}{{\\p0}}", 1))
            continue
        if it["role"] == "title" or not it.get("extra", "").startswith("crawl"):
            max_width = int(w * 0.9)
            actual = measure_widths([mark(text)], size, font, bold)[0]
            shrink = f"\\fs{int(size * max_width / actual)}" if actual > max_width else ""
            events.append(event(it["start"], it["end"], f"o{n}",
                                f"{{\\an{it['align']}\\pos({x},{y})\\fad(150,150){shrink}}}{mark(text)}", 1))
        else:  # crawl: Persian travels left-to-right, Latin right-to-left
            width = measure_widths([mark(text)], size, font, bold)[0]
            speed = w / 9
            rtl = is_rtl(text)
            anchor, x1, x2 = (6, 0, w + width) if rtl else (4, w, -width)
            cycle, t = (w + width) / speed, it["start"]
            while t < it["end"]:
                events.append(event(t, t + cycle, f"o{n}", f"{{\\an{anchor}\\q2\\move({x1},{y},{x2},{y},0,"
                                    f"{int(cycle * 1000)})}}{mark(text)}", 1))
                t += cycle
    return header(w, h, styles) + "\n".join(events) + "\n"


def preview(ass: Path, out: Path, time: float, size: tuple[int, int], video: str | None) -> dict:
    need_tools()
    w, h = size
    subs = f"subtitles=filename={filter_path(ass.as_posix())}:fontsdir={filter_path(FONTS_DIR.as_posix())}"
    if video:
        src = ["-ss", f"{time:g}", "-i", video]
        fit = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},"
    else:
        src, fit = ["-f", "lavfi", "-i", f"color=c=0x334155:s={w}x{h}:d=1"], ""
    out.parent.mkdir(parents=True, exist_ok=True)
    log = render_atomic(["ffmpeg", "-hide_banner", "-v", "verbose", "-y", *src, "-vf",
                f"{fit}setpts=PTS-STARTPTS+{time:g}/TB,{subs}", "-frames:v", "1", "-update", "1", str(out)], out, False, [ass]+([video] if video else []))
    fonts = sorted({ln.split("fontselect:")[1].strip() for ln in log.splitlines() if "fontselect:" in ln})
    return {"preview": str(out), "fonts_used": fonts, "font_problems": font_warnings(log)}


def srt_stamp(t: float) -> str:
    ms = round(t * 1000)
    return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"


def to_srt(segments: list[dict]) -> str:
    out = []
    for n, seg in enumerate(segments, 1):
        words = words_of(seg)
        if words:
            text = normalize(" ".join(w["w"] for w in words))
            out.append(f"{n}\n{srt_stamp(words[0]['s'])} --> {srt_stamp(words[-1]['e'])}\n{text}\n")
    return "\n".join(out)


def apply_corrections(timed: list[dict], proofed: list[dict]) -> list[dict]:
    """Keep the speech recognizer's word timings, take the user's proofread text."""
    old = [w for seg in timed for w in words_of(seg)]
    new = [(i, w) for i, seg in enumerate(proofed) for w in normalize(seg.get("text", "")).split()]
    key = lambda s: re.sub(f"[^{FA}A-Za-z0-9۰-۹]", "", normalize(s).replace(ZWNJ, ""))
    matcher = difflib.SequenceMatcher(a=[key(w["w"]) for w in old], b=[key(w) for _, w in new], autojunk=False)
    times: list[tuple[float, float] | None] = [None] * len(new)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for k in range(j2 - j1):
                times[j1 + k] = (old[i1 + k]["s"], old[i1 + k]["e"])
        elif tag == "replace":
            a, b = old[i1]["s"], old[i2 - 1]["e"]
            step = (b - a) / (j2 - j1)
            for k in range(j2 - j1):
                times[j1 + k] = (a + k * step, a + (k + 1) * step)
    for j, value in enumerate(times):  # words the user added: fit them inside their SRT cue
        if value is None:
            seg = proofed[new[j][0]]
            prev = times[j - 1][1] if j and times[j - 1] else float(seg["start"])
            times[j] = (prev, prev + 0.25)
    out = []
    for i, seg in enumerate(proofed):
        words = [{"word": w, "start": round(times[j][0], 3), "end": round(times[j][1], 3)}
                 for j, (s, w) in enumerate(new) if s == i]
        if words:
            out.append({"start": words[0]["start"], "end": words[-1]["end"], "words": words})
    return out


def check(ass: Path) -> dict:
    """Overflow, overlap, reading speed and missing glyphs for an existing .ass file."""
    text = ass.read_text(encoding="utf-8-sig")
    res = re.search(r"PlayResX:\s*(\d+)\s+PlayResY:\s*(\d+)", text)
    if not res:
        raise UserError("no PlayRes in this .ass")
    w = int(res.group(1))
    styles = {f[0]: f for f in (ln[len("Style: "):].split(",") for ln in text.splitlines() if ln.startswith("Style: "))}
    issues, seen, previous = [], {}, {}
    for ln in text.splitlines():
        if not ln.startswith("Dialogue:"):
            continue
        parts = ln.split(",", 9)
        start, end, name, body = seconds(parts[1]), seconds(parts[2]), parts[3], parts[9]
        plain = re.sub(r"\{[^}]*\}", "", body)
        if start < previous.get(name, 0) - 0.011:
            issues.append(f"cues overlap at {parts[1]}")
        previous[name] = end
        if "\\move" not in body:
            for piece in plain.split("\\N"):
                seen.setdefault((name, piece), parts[1])
        length = len(re.sub("[\u200e\u200f]", "", plain.replace("\\N", " ")))
        if end - start > 0.5 and length / (end - start) > 25:
            issues.append(f"too fast to read at {parts[1]}")
    for name, style in styles.items():
        keys = [k for k in seen if k[0] == name]
        widths = measure_widths([k[1] for k in keys], int(style[2]), style[1], int(style[7]))
        for key, width in zip(keys, widths):
            if width > w * 0.96:
                issues.append(f"line wider than the frame at {seen[key]}: {key[1]}")
    return {"file": str(ass), "issues": issues, "status": "issues" if issues else "pass"}


def write(path: Path, text: str, overwrite: bool, protected: list | None = None) -> None:
    write_atomic(path, text, protected, overwrite, "utf-8-sig")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("make", help="SRT/VTT/JSON -> ASS")
    m.add_argument("source", type=Path)
    m.add_argument("--out", type=Path, default=Path("captions.ass"))
    m.add_argument("--aspect", choices=ASPECTS, default="9:16")
    m.add_argument("--preset", choices=PRESETS, default="hormozi")
    m.add_argument("--position", choices=["bottom", "middle", "top"], default="bottom")
    m.add_argument("--highlight", action="store_true", help="colour the spoken word")
    m.add_argument("--digits", choices=["keep", "fa", "en"], default="keep")
    m.add_argument("--max-words", type=int)
    m.add_argument("--max-chars", type=int)
    m.add_argument("--overwrite", action="store_true", help="deprecated compatibility flag; existing outputs are never replaced")
    e = sub.add_parser("export", help="word-timed JSON -> SRT for the user to proofread")
    e.add_argument("source", type=Path)
    e.add_argument("--out", type=Path, default=Path("proofread.srt"))
    e.add_argument("--overwrite", action="store_true", help="deprecated compatibility flag; existing outputs are never replaced")
    g = sub.add_parser("merge", help="proofread SRT + original JSON -> corrected JSON, timings kept")
    g.add_argument("timed", type=Path)
    g.add_argument("proofread", type=Path)
    g.add_argument("--out", type=Path, default=Path("corrected.json"))
    g.add_argument("--overwrite", action="store_true", help="deprecated compatibility flag; existing outputs are never replaced")
    v = sub.add_parser("preview", help="render one frame so shaping can be checked by eye")
    v.add_argument("ass", type=Path)
    v.add_argument("--out", type=Path, default=Path("caption_preview.png"))
    v.add_argument("--time", type=float, default=1.0)
    v.add_argument("--aspect", choices=ASPECTS, default="9:16")
    v.add_argument("--video")
    c = sub.add_parser("check", help="overflow / overlap / speed report")
    c.add_argument("ass", type=Path)
    a = p.parse_args()
    if a.cmd == "make":
        text, notes = build_ass(load_segments(a.source), ASPECTS[a.aspect], a.preset, a.highlight, a.position,
                                max_words=a.max_words, max_chars=a.max_chars, digits=a.digits)
        write(a.out, text, a.overwrite, [a.source])
        print("\n".join([f"Wrote {a.out}", *notes]))
    elif a.cmd == "export":
        write(a.out, to_srt(load_segments(a.source)), a.overwrite, [a.source])
        print(f"Wrote {a.out}. Edit the text only, keep the cue numbers and times, then run: captions.py merge")
    elif a.cmd == "merge":
        data = apply_corrections(load_segments(a.timed), load_segments(a.proofread))
        write(a.out, json.dumps({"segments": data}, ensure_ascii=False, indent=2), a.overwrite, [a.timed, a.proofread])
        print(f"Wrote {a.out}")
    elif a.cmd == "check":
        report = check(a.ass)
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 2 if report["issues"] else 0
    else:
        if not a.ass.is_file():
            raise UserError(f"not found: {a.ass}")
        print(json.dumps(preview(a.ass, a.out, a.time, ASPECTS[a.aspect], a.video), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    cli(main)
