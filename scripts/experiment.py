"""Compare A/B results from supplied data. It never invents numbers or declares a winner from thin data."""
from __future__ import annotations

import csv
import math
from pathlib import Path

from common import UserError

METRICS = ["avg_watch_time_s", "retention_pct", "completion_pct", "rewatches", "saves", "shares", "conversions"]
RATES = {"retention_pct", "completion_pct"}


def number(row, name):
    value = (row.get(name) or "").strip()
    try:
        return float(value) if value else None
    except ValueError:
        raise UserError(f"{name}={value!r} is not a number")


def compare(path: Path) -> list[dict]:
    if not path.is_file():
        raise UserError(f"file not found: {path}")
    rows = list(csv.DictReader(path.read_text(encoding="utf-8-sig").splitlines()))
    if not rows or not {"variant", "platform", "checkpoint", "views"} <= set(rows[0]):
        raise UserError("CSV needs columns variant,platform,checkpoint,views and any of: " + ",".join(METRICS))
    groups: dict = {}
    for r in rows:
        groups.setdefault((r["platform"].strip().lower(), r["checkpoint"].strip()), {})[r["variant"].strip()] = r
    out = []
    for (platform, checkpoint), by in sorted(groups.items()):
        if len(by) < 2:
            out.append({"platform": platform, "checkpoint": checkpoint, "flags": ["only one variant: nothing to compare"]})
            continue
        (na, a), (nb, b) = sorted(by.items())[:2]
        va, vb = number(a, "views") or 0, number(b, "views") or 0
        flags = []
        if min(va, vb) < 1000:
            flags.append("small sample (under 1000 views): treat differences as noise")
        if min(va, vb) and max(va, vb) / min(va, vb) > 2:
            flags.append("unequal exposure: the platform showed one variant far more")
        metrics = {}
        for name in METRICS:
            x, y = number(a, name), number(b, name)
            if x is None or y is None:
                continue
            if name not in RATES | {"avg_watch_time_s"}:  # counts become per-1000-views rates
                x, y = (x / va * 1000 if va else None), (y / vb * 1000 if vb else None)
                if x is None or y is None:
                    continue
            item = {na: round(x, 2), nb: round(y, 2), "difference": round(y - x, 2)}
            if name == "completion_pct" and va and vb:
                p = (x * va + y * vb) / (100 * (va + vb))
                se = math.sqrt(max(p * (1 - p), 1e-9) * (1 / va + 1 / vb))
                item["unlikely_by_chance"] = abs((y - x) / 100 / se) > 1.96
            metrics[name] = item
        out.append({"platform": platform, "checkpoint": checkpoint, "views": {na: va, nb: vb}, "metrics": metrics,
                    "flags": flags})
    return out
