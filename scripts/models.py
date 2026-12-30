#!/usr/bin/env python3
"""Optional local models: download only with consent, verify SHA-256, run matting / depth."""
from __future__ import annotations

import argparse
import hashlib
import os
import subprocess
import tempfile
import urllib.request
from pathlib import Path

from common import UserError, cli, probe, run, guard_output, _temporary_output, _publish_temp, _cleanup_temp, copy_atomic

GH = "https://github.com/"
MODELS = {
    "matte": dict(file="u2netp.onnx", mb=5, license="Apache-2.0 (U-2-Net weights, rembg release)",
                  url=GH + "danielgatis/rembg/releases/download/v0.0.0/u2netp.onnx",
                  sha="309c8469258dda742793dce0ebea8e6dd393174f89934733ecc8b14c76f4ddd8"),
    "depth": dict(file="midas_small.onnx", mb=67, license="MIT (MiDaS v2.1 small)",
                  url=GH + "isl-org/MiDaS/releases/download/v2_1/model-small.onnx",
                  sha="2d8c6cb8f415229daf1eb041024208e2608c9f98e17c81cc7c6ecb449c56fd58"),
    "whisper-base": dict(file="sherpa-onnx-whisper-base", mb=208, license="MIT (OpenAI Whisper, sherpa-onnx export)",
                         url=GH + "k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-whisper-base.tar.bz2",
                         sha="911b2083efd7c0dca2ac3b358b75222660dc09fb716d64fbfc417ba6c99ff3de", archive=True),
    "whisper-small": dict(file="sherpa-onnx-whisper-small", mb=610, license="MIT (OpenAI Whisper, sherpa-onnx export)",
                          url=GH + "k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-whisper-small.tar.bz2",
                          sha="486a46afbb7ba798507190ffe02fea2dd726049af212e774537efac6afb210a6", archive=True),
}


def folder() -> Path:
    return Path(os.environ.get("VEP_MODELS") or Path.home() / ".cache" / "video-edit-pro" / "models")


def path(name: str) -> Path | None:
    m = MODELS[name]
    target = folder() / m["file"]
    # Directory existence is not proof of a verified model archive. Fail closed
    # until per-member provenance and safe installation are implemented.
    if m.get("archive") or folder().is_symlink() or target.is_symlink() or not target.is_file():
        return None
    return target if sha256(target) == m["sha"] else None


def need(name: str) -> Path:
    found = path(name)
    if not found:
        m = MODELS[name]
        if m.get("archive"):
            raise UserError("archive-model loading is disabled pending verified member installation; supply a reviewed SRT or a trusted local faster-whisper model")
        raise UserError(f"model '{name}' is not installed or not verified. After explicit user approval, run: vep.py models download {name} --yes")
    return found


def sha256(file: Path) -> str:
    h = hashlib.sha256()
    with open(file, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def download(name: str, yes: bool) -> Path:
    if name not in MODELS:
        raise UserError(f"unknown model; choose from {', '.join(MODELS)}")
    m = MODELS[name]
    if m.get("archive"):
        raise UserError("archive-model downloads are disabled pending safe verified member installation")
    found = path(name)
    if found:
        return found
    if not yes:
        raise UserError(f"{name}: {m['mb']} MB from {m['url']} ({m['license']}). Add --yes once the user agrees.")
    base = folder()
    if base.is_symlink():
        raise UserError("model directory is a symbolic link")
    base.mkdir(parents=True, exist_ok=True)
    target = base / m["file"]
    guard_output(target, [], False)
    with tempfile.TemporaryDirectory(prefix=".vep-model-", dir=base) as work:
        partial = Path(work) / m["file"]
        urllib.request.urlretrieve(m["url"], partial)
        if sha256(partial) != m["sha"]:
            raise UserError(f"checksum mismatch for {name}; no model installed")
        copy_atomic(partial, target, [], False)
    return need(name)


def _session(name: str):
    try:
        import onnxruntime as ort
        import numpy as np
        import cv2
    except ImportError as exc:
        raise UserError(f"needs: pip install onnxruntime 'opencv-python-headless<5' numpy ({exc.name} missing)")
    return ort.InferenceSession(str(need(name)), providers=["CPUExecutionProvider"]), np, cv2


def _predict(sess, np, cv2, bgr, size):
    x = cv2.cvtColor(cv2.resize(bgr, (size, size)), cv2.COLOR_BGR2RGB).astype(np.float32) / 255
    x = ((x - (0.485, 0.456, 0.406)) / (0.229, 0.224, 0.225)).transpose(2, 0, 1)[None].astype(np.float32)
    out = sess.run(None, {sess.get_inputs()[0].name: x})[0]
    out = out[0, 0] if out.ndim == 4 else out[0]
    return (out - out.min()) / max(1e-6, out.max() - out.min())


def matte_video(source: str, out: Path, fps: float = 12) -> float:
    """Grayscale subject mask (white = subject) for a video; returns the share of frames with a subject."""
    guard_output(out, [source], False)
    partial = _temporary_output(out)
    reader = writer = None
    try:
        sess, np, cv2 = _session("matte")
        info = probe(source)
        w, h = 480, max(2, int(round(480 * info["height"] / info["width"] / 2)) * 2)
        reader = subprocess.Popen(["ffmpeg", "-v", "error", "-i", str(source), "-an", "-vf",
                                   f"fps={fps:g},scale=320:320", "-pix_fmt", "bgr24", "-f", "rawvideo", "-"],
                                  stdout=subprocess.PIPE)
        writer = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{w}x{h}",
                                   "-r", f"{fps:g}", "-i", "-", "-c:v", "libx264", "-crf", "12", "-preset", "veryfast",
                                   "-pix_fmt", "yuv420p", str(partial)], stdin=subprocess.PIPE)
        previous, frames, present = None, 0, 0
        while True:
            raw = reader.stdout.read(320 * 320 * 3)
            if len(raw) < 320 * 320 * 3:
                break
            mask = _predict(sess, np, cv2, np.frombuffer(raw, np.uint8).reshape(320, 320, 3), 320)
            mask = np.clip((mask - 0.35) / 0.3, 0, 1)
            previous = mask if previous is None else 0.65 * mask + 0.35 * previous  # steadies flicker
            frames += 1
            present += float(previous.mean()) > 0.03
            writer.stdin.write((cv2.resize(previous, (w, h)) * 255).astype(np.uint8).tobytes())
        writer.stdin.close()
        writer_rc, reader_rc = writer.wait(), reader.wait()
        if writer_rc or reader_rc or not frames:
            raise UserError("subject matting failed")
        _publish_temp(partial, out, [source], False)
        return present / frames
    finally:
        for child in (writer, reader):
            if child is not None and child.poll() is None:
                child.kill()
                child.wait()
        _cleanup_temp(partial)


def subject_track(source: str, every: float = 0.4) -> list[tuple[float, float, float, float]]:
    """[(time, head_x, head_y, head_width)] as frame fractions, from the subject mask (works for tilted heads)."""
    sess, np, cv2 = _session("matte")
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(source), "-an", "-vf", f"fps={1 / every:.6g},scale=320:320",
                          "-pix_fmt", "bgr24", "-f", "rawvideo", "-"], capture_output=True).stdout
    size, out = 320 * 320 * 3, []
    for n in range(len(raw) // size):
        mask = _predict(sess, np, cv2, np.frombuffer(raw, np.uint8, size, n * size).reshape(320, 320, 3), 320) > 0.5
        rows = np.where(mask.sum(axis=1) >= 6)[0]
        if not len(rows):
            continue
        top = rows[0]
        head = mask[top:top + max(12, int((rows[-1] - top) * 0.3))]
        cols = np.where(head.any(axis=0))[0]
        xs = head.sum(axis=0)
        out.append((round(n * every, 2), float((xs * np.arange(320)).sum() / xs.sum() / 320),
                    float((top + head.shape[0] * 0.55) / 320), float((cols[-1] - cols[0]) / 320)))
    return out


def depth_image(photo: str, out: Path) -> None:
    """Estimated depth map (white = near) from one photo."""
    guard_output(out, [photo], False)
    sess, np, cv2 = _session("depth")
    info = probe(photo)
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(photo), "-frames:v", "1", "-pix_fmt", "bgr24",
                          "-f", "rawvideo", "-"], capture_output=True).stdout
    img = np.frombuffer(raw, np.uint8).reshape(info["height"], info["width"], 3)
    depth = cv2.resize(_predict(sess, np, cv2, img, 256), (info["width"], info["height"]))
    partial = _temporary_output(out)
    try:
        if not cv2.imwrite(str(partial), (depth * 255).astype(np.uint8)):
            raise UserError("depth image encoding failed")
        _publish_temp(partial, out, [photo], False)
    finally:
        _cleanup_temp(partial)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["list", "download"])
    p.add_argument("name", nargs="?")
    p.add_argument("--yes", action="store_true", help="the user approved the download")
    a = p.parse_args()
    if a.action == "list":
        for name, m in MODELS.items():
            print(f"{name:14} {'installed' if path(name) else 'missing':9} {m['mb']:>4} MB  {m['license']}")
        return 0
    print(download(a.name or "", a.yes))
    return 0


if __name__ == "__main__":
    cli(main)
