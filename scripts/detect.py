#!/usr/bin/env python3
"""Detectors used by the renderers: speech, cuts/dissolves, beats, loud peaks, motion, faces, camera sync.

Everything is level-independent (thresholds adapt to the recording) and pure Python;
face detection additionally needs opencv-python-headless (<5) and is skipped without it.
"""
from __future__ import annotations

import array
import functools
import math
import subprocess
import sys
from pathlib import Path

from common import UserError, probe


# ---------------------------------------------------------------- audio
def pcm(path, rate: int = 8000, af: str | None = None, limit: float | None = None) -> array.array:
    cmd = ["ffmpeg", "-v", "error", "-i", str(path), "-vn", "-ac", "1"]
    if af:
        cmd += ["-af", af]
    if limit:
        cmd += ["-t", f"{limit:g}"]
    cmd += ["-ar", str(rate), "-f", "s16le", "-"]
    raw = subprocess.run(cmd, capture_output=True).stdout
    data = array.array("h")
    data.frombytes(raw[: len(raw) // 2 * 2])
    if sys.byteorder == "big":
        data.byteswap()
    return data


def rms(samples: array.array, hop: int) -> list[float]:
    return [math.sqrt(sum(x * x for x in samples[i:i + hop]) / hop)
            for i in range(0, len(samples) - hop + 1, hop)]


def decibels(values: list[float]) -> list[float]:
    return [20 * math.log10(max(v, 0.5) / 32768) for v in values]


def percentile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, int(round(q / 100 * (len(ordered) - 1)))))]


def speech_spans(path, min_silence=0.45, pad=0.1, threshold_db: float | None = None) -> tuple[list[list[float]], dict]:
    """[start, end] spans that contain sound above the recording's own noise floor."""
    info = probe(path)
    if not info["has_audio"]:
        raise UserError(f"{path} has no audio to detect speech in")
    hop, rate = 160, 8000  # 20 ms
    db = decibels(rms(pcm(path, rate, "highpass=f=90"), hop))
    total = info["duration"]
    floor, peak = percentile(db, 8), percentile(db, 95)
    meta = {"noise_floor_db": round(floor, 1), "speech_level_db": round(peak, 1)}
    if threshold_db is None:
        if peak - floor < 8:
            meta["warning"] = "no clear pauses (constant noise or music); nothing was removed"
            return [[0.0, total]], meta
        threshold_db = floor + max(6.0, 0.35 * (peak - floor))
    meta["threshold_db"] = round(threshold_db, 1)
    step = hop / rate
    spans: list[list[float]] = []
    start = None
    for i, level in enumerate(db + [-200.0]):
        if start is None and level > threshold_db:
            start = i
        elif start is not None and level < threshold_db - 3:  # hysteresis keeps word tails
            spans.append([start * step, i * step])
            start = None
    joined: list[list[float]] = []
    for a, b in spans:
        if joined and a - joined[-1][1] < min_silence:
            joined[-1][1] = b
        else:
            joined.append([a, b])
    out: list[list[float]] = []
    for a, b in joined:
        if b - a < 0.15:  # clicks and bumps
            continue
        a, b = max(0.0, a - pad), min(total, b + pad)
        if out and a <= out[-1][1]:
            out[-1][1] = b
        else:
            out.append([round(a, 3), round(b, 3)])
    return [[round(a, 3), round(b, 3)] for a, b in out], meta


def _onsets(path, af: str | None) -> list[float]:
    env = rms(pcm(path, 8000, af), 80)  # 10 ms
    if not env:
        return []
    top = percentile(env, 99) or 1.0
    env = [v / top for v in env]
    return [0.0, 0.0] + [max(0.0, env[i] - env[i - 2]) for i in range(2, len(env))]


def _pick(onset: list[float], min_gap: int) -> list[int]:
    if not onset:
        return []
    strong = percentile(onset, 99)
    if strong < 0.04:
        return []
    picked: list[int] = []
    for i, v in enumerate(onset):
        if v < 0.22 * strong or v < max(onset[max(0, i - 5): i + 6]):
            continue
        local = onset[max(0, i - 60): i + 60]
        if v < 2.0 * sum(local) / len(local):
            continue
        if picked and i - picked[-1] < min_gap:
            continue
        picked.append(i)
    return picked


def beats(path) -> dict:
    """Beat times in seconds, plus tempo and confidence. Grid-fitted when the tempo is steady."""
    onset, picked = [], []
    for band in ("lowpass=f=150,lowpass=f=150", None):  # kick drum first, full band as fallback
        onset = _onsets(path, band)
        picked = _pick(onset, 20)
        if len(picked) >= 4:
            break
    times = [round(i / 100, 3) for i in picked]
    result = {"beats": times, "bpm": None, "confidence": 0.0, "method": "onsets"}
    if len(picked) < 6:
        return result
    n = len(onset)
    mean = sum(onset) / n
    nz = [(i, v - mean) for i, v in enumerate(onset) if v > mean]

    def corr(lag: int) -> float:
        return sum(v * max(0.0, onset[i + lag] - mean) for i, v in nz if i + lag < n)

    scores = {lag: corr(lag - 1) * 0.5 + corr(lag) + corr(lag + 1) * 0.5 for lag in range(30, 101)}
    best = max(scores, key=lambda k: scores[k] * math.exp(-0.5 * (math.log2(k / 50) / 0.9) ** 2))
    marks = set()
    for i in picked:
        marks.update(range(i - 5, i + 6))

    def fit(period: float, phase: float):
        grid = [phase + k * period for k in range(int((n - phase) / period) + 1)]
        return sum(round(g) in marks for g in grid), grid

    top: tuple = (-1.0, [], 0)
    for period in [best + d / 20 for d in range(-30, 31)]:  # refine: long clips magnify tempo error
        for i in picked[:12]:
            phase = i % period
            hits, grid = fit(period, phase)
            error = sum(min((p - phase) % period, period - (p - phase) % period) for p in picked)
            score = hits - error / (len(picked) * period)
            if score > top[0]:
                top = (score, grid, period)
    _, grid, period = top
    confidence = sum(round(g) in marks for g in grid) / max(1, len(grid))
    explained = sum(any(abs(p - g) <= 5 for g in grid) for p in picked) / len(picked)
    result["bpm"] = round(6000 / period, 1)
    result["confidence"] = round(min(confidence, explained), 2)
    if result["confidence"] >= 0.6:
        snapped = []
        for g in grid:  # keep the real attack time when an onset sits on the grid point
            near = [p for p in picked if abs(p - g) <= 5]
            snapped.append(round((min(near, key=lambda p: abs(p - g)) if near else g) / 100, 3))
        result.update(beats=snapped, method="grid")
    return result


def loud_peaks(path, limit: int = 40) -> list[float]:
    """Sudden loud moments (explosions, shouts, hits)."""
    db = decibels(rms(pcm(path), 400))  # 50 ms
    if not db:
        return []
    high, mid = percentile(db, 94), percentile(db, 50)
    found: list[tuple[float, float]] = []
    for i, v in enumerate(db):
        if v >= max(high, mid + 6) and v == max(db[max(0, i - 10): i + 11]):
            t = i * 0.05
            if not found or t - found[-1][0] >= 1.0:
                found.append((t, v))
    return sorted(t for t, _ in sorted(found, key=lambda x: -x[1])[:limit])


# ---------------------------------------------------------------- picture
def frames(path, width=48, height=27, rate: float | None = None, gray=False) -> tuple[list[bytes], float]:
    info = probe(path)
    fps = rate or min(info["fps"] or 30, 30)
    pix, depth = ("gray", 1) if gray else ("rgb24", 3)
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-an", "-vf",
                          f"fps={fps:.6g},scale={width}:{height}:flags=area,format={pix}",
                          "-f", "rawvideo", "-"], capture_output=True).stdout
    size = width * height * depth
    return [raw[i:i + size] for i in range(0, len(raw) - size + 1, size)], fps


def mad(a: bytes, b: bytes) -> float:
    return sum(map(lambda x, y: x - y if x > y else y - x, a, b)) / len(a)


def cuts(path, sensitivity: float = 1.0) -> dict:
    """Hard cuts and gradual transitions. Camera motion and single-frame flashes are rejected."""
    f, fps = frames(path)
    n = len(f)
    if n < 3:
        return {"cuts": [], "dissolves": []}
    d = [0.0] + [mad(f[i - 1], f[i]) for i in range(1, n)]
    floor = 9.0 / sensitivity
    hard: list[int] = []
    for i in range(1, n):
        if d[i] < floor:
            continue
        before, after = d[max(1, i - 6):i], d[i + 1:i + 7]
        calm = min(percentile(before, 50) if before else 0, percentile(after, 50) if after else 0)
        if d[i] < 3 * calm or d[i] < 1.35 * max(d[max(1, i - 2):i] + d[i + 1:i + 3] + [0]):
            continue
        if i + 3 < n and mad(f[i - 1], f[i + 3]) < 0.4 * d[i]:  # flash: picture comes back
            continue
        if i > 3 and mad(f[i - 4], f[i]) < 0.4 * d[i]:          # end of the same flash
            continue
        hard.append(i)

    k = max(3, round(fps * 0.4))
    soft: list[tuple[int, float]] = []
    for i in range(k, n - k, 2):
        a, m, b = f[i - k], f[i], f[i + k]
        change = mad(a, b)
        if change < 14 / sensitivity or any(abs(i - h) <= k + 1 for h in hard):
            continue
        if max(d[i - k + 1:i + k + 1]) > 0.45 * change:
            continue
        blend = bytes((x + y) >> 1 for x, y in zip(a, b))
        if mad(m, blend) < 0.2 * change:  # middle frame is a mix of both ends: dissolve or fade
            soft.append((i, change))
    groups: list[list[tuple[int, float]]] = []
    for item in soft:
        if groups and item[0] - groups[-1][-1][0] <= k:
            groups[-1].append(item)
        else:
            groups.append([item])
    dissolves = []
    for g in groups:
        peak = max(c for _, c in g)
        centre = [i for i, c in g if c >= 0.95 * peak]
        dissolves.append(round(centre[len(centre) // 2] / fps, 2))
    return {"cuts": [round(i / fps, 2) for i in hard], "dissolves": dissolves}


def motion_peak(path, window: float = 1.0) -> float:
    """Centre time of the busiest moment, used to place slow motion."""
    f, fps = frames(path, gray=True, rate=10)
    if len(f) < 4:
        return len(f) / fps / 2
    d = [0.0] + [mad(f[i - 1], f[i]) for i in range(1, len(f))]
    cap = percentile(d, 90)  # a cut must not outweigh sustained action
    d = [min(v, cap) for v in d]
    half = max(1, round(window * fps / 2))
    lo, hi = int(len(d) * 0.12), max(int(len(d) * 0.12) + 1, int(len(d) * 0.88))
    best = max(range(lo, hi), key=lambda i: (sum(d[max(0, i - half):i + half]), -abs(i - len(d) / 2)))
    return best / fps


# ---------------------------------------------------------------- faces
@functools.lru_cache(maxsize=16)
def faces(path, every: float = 0.4) -> list[tuple[float, float, float, float]] | None:
    """[(time, centre_x, centre_y, width)] as fractions of the frame; None if OpenCV is unavailable."""
    try:
        import cv2
        import numpy as np
        base = Path(cv2.data.haarcascades)
        front = cv2.CascadeClassifier(str(base / "haarcascade_frontalface_default.xml"))
        side = cv2.CascadeClassifier(str(base / "haarcascade_profileface.xml"))
        if front.empty():
            return None
    except (ImportError, AttributeError):
        return None
    info = probe(path)
    w = 640
    h = max(2, int(round(info["height"] * w / info["width"] / 2)) * 2)
    rate = [] if info.get("is_image") else ["-vf", f"fps={1 / every:.6g},scale={w}:{h}"]
    cmd = ["ffmpeg", "-v", "error", "-i", str(path), "-an", *(rate or ["-vf", f"scale={w}:{h}"]),
           "-pix_fmt", "gray", "-f", "rawvideo", "-"]
    raw = subprocess.run(cmd, capture_output=True).stdout
    found, last = [], None
    for n in range(len(raw) // (w * h)):
        img = cv2.equalizeHist(np.frombuffer(raw, np.uint8, w * h, n * w * h).reshape(h, w))
        boxes = list(front.detectMultiScale(img, 1.1, 5, minSize=(36, 36)))
        if not boxes:
            boxes = list(side.detectMultiScale(img, 1.1, 5, minSize=(36, 36)))
        if not boxes:
            boxes = [(w - x - bw, y, bw, bh) for x, y, bw, bh in
                     side.detectMultiScale(cv2.flip(img, 1), 1.1, 5, minSize=(36, 36))]
        if not boxes:  # tilted head: look again with the picture rotated
            for angle in (-30, 30):
                turn = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
                hits = front.detectMultiScale(cv2.warpAffine(img, turn, (w, h)), 1.1, 5, minSize=(36, 36))
                back = cv2.invertAffineTransform(turn)
                for x, y, bw, bh in hits:
                    cx, cy = back @ (x + bw / 2, y + bh / 2, 1)
                    boxes.append((int(cx - bw / 2), int(cy - bh / 2), bw, bh))
                if boxes:
                    break
        if not boxes:
            continue
        def weight(box):
            x, y, bw, bh = box
            near = 1.0 if last is None else 1.0 / (1 + 4 * abs((x + bw / 2) / w - last))
            return bw * bh * near
        x, y, bw, bh = max(boxes, key=weight)
        last = (x + bw / 2) / w
        found.append((round(n * every, 2), float(last), float((y + bh / 2) / h), float(bw / w)))
    return found


# ---------------------------------------------------------------- multicam
def _envelope(path, hop_hz: int, limit: float) -> list[float]:
    env = decibels(rms(pcm(path, 8000, "highpass=f=90", limit), 8000 // hop_hz))
    rise = [0.0] + [max(0.0, env[i] - env[i - 1]) for i in range(1, len(env))]
    mean = sum(rise) / max(1, len(rise))
    return [v - mean for v in rise]


def _match(a: list[float], b: list[float], lags) -> tuple[int, float]:
    best, best_score = 0, -1e18
    for lag in lags:
        i0, i1 = max(0, -lag), min(len(a), len(b) - lag)
        if i1 - i0 < min(len(a), len(b)) * 0.3:
            continue
        x, y = a[i0:i1], b[i0 + lag:i1 + lag]
        norm = math.sqrt(sum(v * v for v in x) * sum(v * v for v in y)) or 1.0
        score = sum(map(float.__mul__, x, y)) / norm
        if score > best_score:
            best, best_score = lag, score
    return best, best_score


def sync_offsets(paths: list, max_lag: float = 30.0) -> tuple[list[float], list[float]]:
    """Seconds to skip at the start of each camera so they line up, and a match score per camera."""
    coarse = [_envelope(p, 50, 180) for p in paths]
    fine = [_envelope(p, 200, 180) for p in paths]
    lags, scores = [0.0], [1.0]
    for i in range(1, len(paths)):
        span = int(max_lag * 50)
        c, _ = _match(coarse[0], coarse[i], range(-span, span + 1))
        lag, score = _match(fine[0], fine[i], range(c * 4 - 8, c * 4 + 9))
        lags.append(lag / 200)
        scores.append(round(score, 2))
    base = min(lags)
    return [round(v - base, 3) for v in lags], scores


def speaker_switches(paths: list, offsets: list[float], duration: float, min_shot: float = 2.0) -> list[dict]:
    """Show the camera whose own microphone is most active relative to its usual level."""
    step = 0.25
    levels = []
    for path, off in zip(paths, offsets):
        db = decibels(rms(pcm(path, 8000, "highpass=f=90"), 2000))[int(off / step):]
        floor = percentile(db, 10)
        span = max(6.0, percentile(db, 95) - floor)
        levels.append([(v - floor) / span for v in db])
    n = min([int(duration / step)] + [len(x) for x in levels])
    smooth = [[sum(x[max(0, i - 2):i + 3]) / len(x[max(0, i - 2):i + 3]) for i in range(n)] for x in levels]
    switches, current, since = [], None, 0.0
    for i in range(n):
        t = i * step
        best = max(range(len(paths)), key=lambda c: smooth[c][i])
        if current is None:
            current = best
            switches.append({"t": 0.0, "cam": best})
        elif (best != current and t - since >= min_shot and smooth[best][i] > 0.35
              and smooth[best][i] > smooth[current][i] + 0.15
              and all(smooth[best][j] >= smooth[current][j] for j in range(i, min(n, i + 3)))):
            current, since = best, t
            switches.append({"t": round(t, 2), "cam": best})
    return switches


# ---------------------------------------------------------------- word timing
def align_words(path, words: list[str], spans: list[list[float]]) -> list[dict]:
    """Estimate word times: share the voiced time by word length, then snap to quiet points.

    An approximation (no acoustic model): typical error is a fraction of a word.
    """
    env = rms(pcm(path, 8000, "highpass=f=90"), 80)  # 10 ms
    voiced = [(a, b) for a, b in spans if b > a]
    total = sum(b - a for a, b in voiced)
    if not words or total <= 0:
        return []

    def clock(pos: float) -> float:  # position inside voiced time -> real time
        for a, b in voiced:
            if pos <= b - a:
                return a + pos
            pos -= b - a
        return voiced[-1][1]

    weights = [len(w) + 1.0 for w in words]
    unit = total / sum(weights)
    edges, pos = [], 0.0
    for w in weights[:-1]:
        pos += w * unit
        t = clock(pos)
        lo, hi = max(0, int((t - 0.14) * 100)), min(len(env), int((t + 0.14) * 100) + 1)
        if hi > lo:
            t = min(range(lo, hi), key=lambda i: env[i] * (1 + 4 * abs(i / 100 - t))) / 100
        edges.append(max(t, edges[-1] + 0.05 if edges else voiced[0][0] + 0.05))
    starts = [voiced[0][0]] + edges
    ends = edges + [voiced[-1][1]]
    return [{"word": w, "start": round(a, 3), "end": round(max(b, a + 0.05), 3)} for w, a, b in zip(words, starts, ends)]
