#!/usr/bin/env python3
"""Bounded offline trend snapshots. Existing catalogs are never modified."""
from __future__ import annotations

import argparse
import json
import os
import re
import stat
import tempfile
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

from common import UserError, cli

SCHEMA = 1
MAX_BYTES = 1024 * 1024
MAX_ENTRIES = 500
MAX_FIELD = 2048
STATUS = ["observed", "measured", "hypothesis"]
FIELDS = ["name", "platform", "observed_date", "source_url", "status", "visual_pattern", "caption_treatment",
          "pacing", "assets"]
REQUIRED = {"name", "platform", "observed_date", "status", "visual_pattern"}


def validate(entry: dict) -> list[str]:
    if not isinstance(entry, dict):
        return ["entry must be an object"]
    issues = []
    if set(entry) - (set(FIELDS) | {"measurement"}):
        issues.append("unknown field")
    for key, val in entry.items():
        if not isinstance(val, str) or len(val) > MAX_FIELD or any(ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF for c in val):
            issues.append(f"invalid string: {key}")
    if issues:
        return issues
    issues.extend(f"missing {f}" for f in sorted(REQUIRED) if not entry.get(f, "").strip())
    if entry.get("status") not in STATUS:
        issues.append("unknown evidence status")
    try:
        stamp = entry.get("observed_date", "")
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", stamp) or date.fromisoformat(stamp) > date.today():
            raise ValueError()
    except ValueError:
        issues.append("observed_date must be YYYY-MM-DD and not in the future")
    if entry.get("status") in ("observed", "measured"):
        try:
            u = urlsplit(entry.get("source_url", ""))
            if u.scheme not in ("http", "https") or not u.hostname or u.username or u.password:
                raise ValueError()
            _ = u.port
        except ValueError:
            issues.append("observed/measured trends need a valid HTTP(S) source_url")
    if entry.get("status") == "measured" and not entry.get("measurement", "").strip():
        issues.append("measured trends need a measurement note (metric, sample, period)")
    return issues


def _path(path: Path) -> Path:
    # Reject ambiguous Windows device/ADS syntax and dot components before normalization.
    if ".." in path.parts:
        raise UserError("catalog path must not contain '..'")
    p = Path(os.path.abspath(path))
    if os.name == "nt" and (str(p).startswith("\\\\") or any(":" in x or x.endswith((".", " ")) for x in p.parts[1:])):
        raise UserError("use a normal local catalog path without alternate streams")
    return p


def _stat(path: Path, directory: bool = False):
    s = path.lstat()
    if stat.S_ISLNK(s.st_mode) or getattr(s, "st_file_attributes", 0) & 0x400:
        raise UserError("catalog path cannot traverse symbolic links or reparse points")
    if directory:
        if not stat.S_ISDIR(s.st_mode):
            raise UserError("catalog parent must be a directory")
    elif not stat.S_ISREG(s.st_mode) or s.st_nlink != 1:
        raise UserError("catalog must be a regular single-link file")
    return s


def _parents(path: Path):
    return tuple((str(p), (s.st_dev, s.st_ino)) for p in reversed(path.parents)
                 for s in [_stat(p, directory=True)])


def _unique_object(pairs):
    obj = {}
    for k, v in pairs:
        if k in obj:
            raise ValueError("duplicate JSON key")
        obj[k] = v
    return obj


def _data(data):
    if not isinstance(data, dict) or set(data) != {"schema", "trends"} or type(data["schema"]) is not int or data["schema"] != SCHEMA:
        raise UserError("unsupported catalog schema")
    rows = data["trends"]
    if not isinstance(rows, list) or len(rows) > MAX_ENTRIES:
        raise UserError("invalid or oversized catalog entries")
    return data


def load(path: Path, missing_ok: bool = False) -> dict:
    p = _path(path)
    try:
        parents = _parents(p)
        try:
            before = _stat(p)
        except FileNotFoundError:
            if missing_ok:
                return {"schema": SCHEMA, "trends": []}
            raise
        if before.st_size > MAX_BYTES:
            raise UserError("catalog exceeds 1 MiB")
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        with os.fdopen(os.open(p, flags), "rb") as f:
            opened = os.fstat(f.fileno())
            if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino) or opened.st_nlink != 1 or not stat.S_ISREG(opened.st_mode):
                raise UserError("catalog changed while opening")
            raw = f.read(MAX_BYTES + 1)
            after = os.fstat(f.fileno())
        if len(raw) > MAX_BYTES or (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns) or _parents(p) != parents:
            raise UserError("catalog changed or exceeded size limit")
        current = _stat(p)
        if (current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns) != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
            raise UserError("catalog changed while reading")
        return _data(json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique_object))
    except (OSError, ValueError, RecursionError) as exc:
        raise UserError(f"cannot read catalog: {exc}") from exc


def save_snapshot(path: Path, data: dict):
    p = _path(path)
    try:
        parents = _parents(p)
        try:
            _stat(p)
        except FileNotFoundError:
            pass
        else:
            raise UserError("output exists; use a new snapshot filename")
        payload = (json.dumps(data, indent=1, ensure_ascii=False) + "\n").encode("utf-8")
        if len(payload) > MAX_BYTES:
            raise UserError("catalog snapshot exceeds 1 MiB")
        fd, name = tempfile.mkstemp(prefix=".vep-trend-", suffix=".tmp", dir=p.parent)
        owned = Path(name)
        identity = None
        try:
            with os.fdopen(fd, "wb") as f:
                info = os.fstat(f.fileno())
                identity = (info.st_dev, info.st_ino)
                f.write(payload)
                f.flush()
                os.fsync(f.fileno())
            if _parents(p) != parents:
                raise UserError("catalog parent changed")
            s = _stat(owned)
            if (s.st_dev, s.st_ino) != identity:
                raise UserError("catalog staging file changed")
            os.link(owned, p)  # atomic exclusive publication; never replace even under contention
        finally:
            # Never unlink a replacement in a changed parent directory.
            try:
                if identity is not None and _parents(p) == parents:
                    s = owned.lstat()
                    if (s.st_dev, s.st_ino) == identity and not stat.S_ISLNK(s.st_mode):
                        owned.unlink()
            except (OSError, UserError):
                pass
    except OSError as exc:
        raise UserError(f"cannot publish new catalog snapshot: {exc}") from exc


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["add", "list", "validate"])
    p.add_argument("--catalog", type=Path, default=Path("trends.json"))
    p.add_argument("--out", type=Path, help="new snapshot path; required when adding to an existing catalog")
    p.add_argument("--measurement")
    for f in FIELDS:
        p.add_argument(f"--{f.replace('_', '-')}")
    a = p.parse_args()
    source = _path(a.catalog)
    try:
        _stat(source)
        exists = True
    except FileNotFoundError:
        exists = False
    if a.action == "add" and exists and not a.out:
        raise UserError("existing catalogs are immutable; supply --out with a NEW filename")
    if a.action != "add" and a.out:
        raise UserError("--out is only used with add")
    data = load(source, missing_ok=a.action == "add" and not exists)
    bad = {str(i + 1): validate(t) for i, t in enumerate(data["trends"]) if validate(t)}
    if a.action == "validate":
        print(json.dumps({"entries": len(data["trends"]), "invalid": bad}, ensure_ascii=False))
        return 2 if bad else 0
    if bad:
        raise UserError("catalog contains invalid entries; original kept; use validate")
    if a.action == "add":
        entry = {f: getattr(a, f) or "" for f in FIELDS}
        if a.measurement:
            entry["measurement"] = a.measurement
        issues = validate(entry)
        if issues:
            raise UserError("; ".join(issues))
        if len(data["trends"]) >= MAX_ENTRIES:
            raise UserError("catalog has reached the 500-entry limit")
        data["trends"].append(entry)
        target = a.out or source
        save_snapshot(target, data)
        print(f"added; {len(data['trends'])} entries in new snapshot {target}")
        return 0
    for t in data["trends"]:
        print(f"{t['observed_date']}  {t['status']:10}  {t['platform']:10}  {t['name']}")
    if not data["trends"]:
        print("catalog is empty")
    return 0


if __name__ == "__main__":
    cli(main)
