#!/usr/bin/env python3
"""Social copy support: a compact brief for the writer and a fact check of the draft. Nothing is published."""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import captions as cap
from common import UserError, cli, read_json

STYLES = ["question", "result-first", "educational", "storytelling", "curiosity-gap", "comparison", "verified-quote",
          "humor", "behind-the-scenes", "product-introduction"]
LIMITS = {"instagram": 5, "youtube": 5, "tiktok": 5, "linkedin": 4, "telegram": 3}
FIELDS = ["hook", "caption", "cta", "hashtags", "title_options", "cover_text", "pinned_comment"]
HYPE = r"viral|guaranteed|100\s?%|۱۰۰\s?٪|وایرال|تضمین(ی|‌شده)|بی‌نظیر|معجزه"
TO_EN = str.maketrans(cap.FA_DIGITS, "0123456789")


def transcript_text(path: Path) -> str:
    return " ".join(cap.normalize(" ".join(w["w"] for w in cap.words_of(s))) for s in cap.load_segments(path))


def numbers(text: str) -> set[str]:
    return set(re.findall(r"\d+(?:[.,]\d+)?", text.translate(TO_EN)))


def brief(path: Path, platform: str, lang: str, style: str) -> dict:
    if platform not in LIMITS or style not in STYLES:
        raise UserError(f"platform: {', '.join(LIMITS)}; style: {', '.join(STYLES)}")
    text = transcript_text(path)
    sentences = [s.strip() for s in re.split(r"(?<=[.!?؟])\s+", text) if s.strip()]
    return {"platform": platform, "language": lang, "style": style, "max_hashtags": LIMITS[platform],
            "return_json_with": FIELDS, "facts_you_may_use": sentences[:40], "numbers_in_video": sorted(numbers(text)),
            "latin_names": sorted(set(re.findall(r"[A-Z][A-Za-z0-9.+-]{2,}", text))),
            "rules": "Use only what the video says. No invented features, testimonials, statistics or virality claims."}


def check(draft: dict, path: Path, platform: str) -> dict:
    text = transcript_text(path)
    body = " ".join(json.dumps(draft.get(k, ""), ensure_ascii=False) for k in FIELDS)
    issues = []
    invented = numbers(re.sub(r"#\S+", " ", body)) - numbers(text)
    if invented:
        issues.append(f"numbers that are not in the video: {', '.join(sorted(invented))}")
    if re.search(HYPE, body, re.I):
        issues.append("unsupported hype or guarantee wording")
    tags = draft.get("hashtags") or []
    if len(tags) > LIMITS.get(platform, 5):
        issues.append(f"too many hashtags ({len(tags)} > {LIMITS.get(platform, 5)})")
    for quote in re.findall(r"[«“]([^»”]{8,})[»”]", body):
        if cap.normalize(quote) not in text:
            issues.append(f"quoted words not found in the video: {quote[:40]}")
    missing = [f for f in FIELDS[:4] if not draft.get(f)]
    if missing:
        issues.append("missing: " + ", ".join(missing))
    return {"status": "issues" if issues else "pass", "issues": issues,
            "note": "Automatic checks only; a person still reviews meaning and tone."}


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["brief", "check"])
    p.add_argument("transcript", type=Path)
    p.add_argument("--draft", type=Path)
    p.add_argument("--platform", default="instagram")
    p.add_argument("--lang", choices=["fa", "en"], default="fa")
    p.add_argument("--style", default="question")
    a = p.parse_args()
    if a.action == "brief":
        print(json.dumps(brief(a.transcript, a.platform, a.lang, a.style), ensure_ascii=False))
        return 0
    if not a.draft:
        raise UserError("check needs --draft draft.json")
    result = check(read_json(a.draft), a.transcript, a.platform)
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 2 if result["issues"] else 0


if __name__ == "__main__":
    cli(main)
