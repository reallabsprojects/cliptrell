"""Shared helpers: probing, safe output handling, filter escaping, loudness, beats."""
from __future__ import annotations

import array
import json
import os
import re
import shlex
import shutil
import signal
import stat
import subprocess
import tempfile
import sys
from fractions import Fraction
from pathlib import Path
from typing import Any

SKILL_DIR = Path(__file__).resolve().parent.parent
FONTS_DIR = SKILL_DIR / "assets" / "fonts"
ASPECTS = {"9:16": (1080, 1920), "16:9": (1920, 1080), "1:1": (1080, 1080),
           "4:5": (1080, 1350), "4:3": (1440, 1080)}


# masks must be exact 0..255: video "black" is 16, which would leave a 6% ghost outside the mask
FULL_MASK = "format=gray,lut=y='clip((val-24)*255/200,0,255)'"


class UserError(Exception):
    """A problem the user can fix; printed without a traceback."""


def need_tools() -> None:
    for tool in ("ffmpeg", "ffprobe"):
        if shutil.which(tool) is None:
            raise UserError(f"'{tool}' not found in PATH. Install FFmpeg (with libass) first.")


def cli(main) -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):  # Persian text on Windows consoles
            stream.reconfigure(encoding="utf-8", errors="replace")
    def stop(*_):
        raise KeyboardInterrupt
    try:
        signal.signal(signal.SIGTERM, stop)
    except (ValueError, OSError):
        pass
    try:
        raise SystemExit(main())
    except BrokenPipeError:  # output piped into head etc.
        raise SystemExit(0)
    except KeyboardInterrupt:
        print("Cancelled.", file=sys.stderr)
        raise SystemExit(130)
    except UserError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise SystemExit(1)


def run(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")


def read_json(path: Path) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise UserError(f"file not found: {path}")
    except json.JSONDecodeError as exc:
        raise UserError(f"invalid JSON in {path}: {exc}")


def _rate(value: str | None) -> float:
    try:
        return float(Fraction(value))
    except (TypeError, ValueError, ZeroDivisionError):
        return 0.0


def probe(path: str | Path) -> dict[str, Any]:
    path = Path(path)
    if not path.is_file():
        raise UserError(f"input not found: {path}")
    need_tools()
    proc = run(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)])
    if proc.returncode:
        raise UserError(f"ffprobe cannot read {path}: {proc.stderr.strip()}")
    data = json.loads(proc.stdout)
    streams = data.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"
              and not s.get("disposition", {}).get("attached_pic")), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    fmt = data.get("format", {})
    info: dict[str, Any] = {
        "path": str(path), "has_video": v is not None, "has_audio": a is not None,
        "duration": float(fmt.get("duration") or 0),
        "channels": a.get("channels") if a else 0,
        "sample_rate": int(a.get("sample_rate", 0)) if a else 0,
        "audio_codec": a.get("codec_name") if a else None,
    }
    if v:
        rotation = 0
        for side in v.get("side_data_list", []):
            rotation = int(side.get("rotation", rotation))
        rotation = int(v.get("tags", {}).get("rotate", rotation))
        sar = _rate((v.get("sample_aspect_ratio") or "1:1").replace(":", "/")) or 1.0
        w, h = int(v["width"]), int(v["height"])
        dw = round(w * sar)
        if abs(rotation) % 180 == 90:  # ffmpeg auto-rotates on decode
            dw, h = h, dw
        fps, rfps = _rate(v.get("avg_frame_rate")), _rate(v.get("r_frame_rate"))
        is_image = v.get("codec_name") in {"png", "mjpeg", "webp", "bmp", "tiff"} and (
            "image" in fmt.get("format_name", "") or "_pipe" in fmt.get("format_name", ""))
        info.update({
            "width": dw, "height": h, "fps": fps or rfps, "sar": sar, "rotation": rotation,
            "video_codec": v.get("codec_name"), "pix_fmt": v.get("pix_fmt"),
            "vfr": bool(fps and rfps and abs(fps - rfps) / rfps > 0.01),
            "hdr": v.get("color_transfer") in {"smpte2084", "arib-std-b67"},
            "nb_frames": int(v["nb_frames"]) if str(v.get("nb_frames", "")).isdigit() else None,
            "is_image": is_image,
        })
    return info


def filter_path(path: str | Path) -> str:
    """Escape a file path for use as a filter option value inside a filtergraph."""
    text = str(path).replace("\\", "/")
    for ch in ("\\", "'", ":"):          # level 1: option parser
        text = text.replace(ch, "\\" + ch)
    for ch in ("\\", "'", "[", "]", ",", ";"):  # level 2: graph parser
        text = text.replace(ch, "\\" + ch)
    return text


def _inspect_output_path(output: Path, inputs: list, allow_existing: bool) -> None:
    if ".." in Path(output).parts:
        raise UserError("output path cannot contain parent traversal; supply an explicit path")
    out_path = Path(os.path.abspath(output))
    if os.name == "nt" and (str(out_path).startswith("\\\\") or any(":" in x or x.endswith((".", " ")) for x in out_path.parts[1:])):
        raise UserError("output must be a normal local file path, not an alternate stream")
    for part in (*reversed(out_path.parents), out_path):
        try:
            info = part.lstat()
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise UserError(f"cannot inspect output path: {exc}") from exc
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise UserError(f"output path traverses a symbolic link or reparse point: {part}")
        if part == out_path and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1):
            raise UserError(f"output is not a regular single-link file: {output}")
        if part != out_path and not stat.S_ISDIR(info.st_mode):
            raise UserError(f"output parent is not a directory: {part}")
    out = out_path.resolve()
    for src in inputs:
        src = Path(src)
        if out == src.resolve() or (out.exists() and src.exists() and os.path.samefile(out, src)):
            raise UserError(f"output would destroy a source file: {output}. Choose another name.")
    if out.exists() and not allow_existing:
        raise UserError(f"output already exists: {output}. Existing outputs are immutable; choose a NEW filename (even with --overwrite).")


def guard_output(output: Path, inputs: list, overwrite: bool = False) -> None:
    """Write guard: existing outputs are always immutable. Legacy flag is ignored."""
    _inspect_output_path(output, inputs, False)


def inspect_output(output: Path, inputs: list) -> None:
    """Read-only validation for existing cache data and its aliases."""
    _inspect_output_path(output, inputs, True)


# Keep the initial identities so detectable concurrent changes cannot silently replace an output.
_TEMP_CONTEXT = {}


def _identity(path: Path, missing_ok=False):
    try:
        s = path.lstat()
    except FileNotFoundError:
        if missing_ok:
            return None
        raise
    if stat.S_ISLNK(s.st_mode) or getattr(s, "st_file_attributes", 0) & 0x400:
        raise UserError(f"unexpected linked path: {path}")
    return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_nlink)


def _parent_identities(path: Path):
    return tuple((str(p), _identity(p)[:2]) for p in reversed(Path(os.path.abspath(path)).parents))


def _cleanup_temp(partial: Path):
    context = _TEMP_CONTEXT.pop(str(partial), None)
    if context is None:
        return
    parents, _, owned = context
    try:
        if _parent_identities(partial) == parents and _identity(partial)[:2] == owned:
            partial.unlink()
    except (OSError, UserError):
        pass  # leave an orphan rather than deleting an unrelated replacement


def _publish_temp(partial: Path, output: Path, inputs: list, overwrite: bool) -> None:
    guard_output(output, inputs, overwrite)
    context = _TEMP_CONTEXT.get(str(partial))
    if context is None:
        raise UserError("output staging identity unavailable")
    parents, initial, owned = context
    target = Path(os.path.abspath(output))
    if _parent_identities(target) != parents or _parent_identities(partial) != parents or _identity(partial)[:2] != owned:
        raise UserError("output parent or staging file changed; original kept")
    if _identity(target, missing_ok=True) != initial:
        raise UserError("output changed during operation; original kept")
    try:
        os.link(partial, target)
    except FileExistsError:
        raise UserError(f"output appeared during render: {output}; original kept")
    except OSError as exc:
        raise UserError(f"safe exclusive publication unavailable: {exc}")
    _cleanup_temp(partial)


def _temporary_output(output: Path) -> Path:
    output = Path(os.path.abspath(output))
    output.parent.mkdir(parents=True, exist_ok=True)
    # Callers have checked source aliases; recheck path ancestry after mkdir.
    guard_output(output, [], True)
    parents = _parent_identities(output)
    initial = _identity(output, missing_ok=True)
    fd, path = tempfile.mkstemp(prefix=".vep-", suffix=output.suffix or ".mp4", dir=output.parent)
    try:
        s = os.fstat(fd)
        _TEMP_CONTEXT[str(Path(path))] = (parents, initial, (s.st_dev, s.st_ino))
    finally:
        os.close(fd)
    return Path(path)


def render_atomic(cmd: list[str], output: Path, overwrite: bool = False, inputs: list | None = None) -> str:
    """Render to a uniquely owned sibling; publish only after success."""
    inputs = inputs or []
    guard_output(output, inputs, overwrite)
    partial = _temporary_output(output)
    try:
        proc = run(cmd[:-1] + [str(partial)])
        if proc.returncode or not partial.exists() or not partial.stat().st_size:
            tail = "\n".join(proc.stderr.strip().splitlines()[-25:])
            raise UserError(f"ffmpeg failed:\n{tail}")
        _publish_temp(partial, output, inputs, overwrite)
        return proc.stderr
    finally:
        _cleanup_temp(partial)


def write_atomic(output: Path, text: str, inputs: list | None = None, overwrite: bool = False,
                 encoding: str = "utf-8") -> None:
    inputs = inputs or []
    guard_output(output, inputs, overwrite)
    partial = _temporary_output(output)
    try:
        partial.write_text(text, encoding=encoding)
        _publish_temp(partial, output, inputs, overwrite)
    finally:
        _cleanup_temp(partial)


def copy_atomic(source: Path, output: Path, inputs: list | None = None, overwrite: bool = False) -> None:
    inputs = [source, *(inputs or [])]
    guard_output(output, inputs, overwrite)
    partial = _temporary_output(output)
    try:
        shutil.copyfile(source, partial)
        _publish_temp(partial, output, inputs, overwrite)
    finally:
        _cleanup_temp(partial)


def font_warnings(log: str) -> list[str]:
    bad = [ln for ln in log.splitlines()
           if re.search(r"Glyph 0x[0-9A-Fa-f]+ not found|failed to find any fallback", ln)]
    return sorted(set(bad))[:5]


def show(cmd: list[str]) -> str:
    return shlex.join(cmd)


def parse_loudnorm(log: str) -> dict[str, float] | None:
    blocks = re.findall(r"\{[^{}]*\"input_i\"[^{}]*\}", log)
    if not blocks:
        return None
    return {k: float(v) for k, v in json.loads(blocks[-1]).items() if k != "normalization_type"}


def measure_loudness(path: str | Path) -> dict[str, float] | None:
    proc = run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-vn",
                "-af", "loudnorm=print_format=json", "-f", "null", "-"])
    return parse_loudnorm(proc.stderr)


def balanced_sum(terms: list[str]) -> str:
    """Sum many ffmpeg expression terms without building a very deep parse tree."""
    if not terms:
        return "0"
    if len(terms) == 1:
        return terms[0]
    mid = len(terms) // 2
    return f"({balanced_sum(terms[:mid])}+{balanced_sum(terms[mid:])})"


def atempo_chain(speed: float) -> str:
    parts = []
    while speed > 2.0:
        parts.append(2.0)
        speed /= 2.0
    while speed < 0.5:
        parts.append(0.5)
        speed /= 0.5
    parts.append(speed)
    return ",".join(f"atempo={p:.6g}" for p in parts)


def detect_beats(path: str | Path, min_gap: float = 0.34, sensitivity: float = 1.6) -> list[float]:
    """Simple energy-onset beat detector (no third-party packages)."""
    rate, hop = 8000, 160  # 20 ms frames
    proc = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-vn", "-ac", "1",
                           "-ar", str(rate), "-f", "s16le", "-"], capture_output=True)
    pcm = array.array("h")
    pcm.frombytes(proc.stdout[: len(proc.stdout) // 2 * 2])
    if sys.byteorder == "big":
        pcm.byteswap()
    energy = [(sum(x * x for x in pcm[i:i + hop]) / hop) ** 0.5
              for i in range(0, len(pcm) - hop, hop)]
    onset = [max(0.0, energy[i] - energy[i - 1]) for i in range(1, len(energy))]
    beats: list[float] = []
    window = 50  # 1 s
    for i, value in enumerate(onset):
        local = onset[max(0, i - window): i + window]
        t = (i + 1) * hop / rate
        if (value > 200 and value >= sensitivity * (sum(local) / len(local))
                and value == max(onset[max(0, i - 3): i + 4])
                and (not beats or t - beats[-1] >= min_gap)):
            beats.append(round(t, 3))
    return beats
