"""Cached pipeline: cut list -> preset -> caption style -> outputs, plus variants, stems and OTIO export."""
from __future__ import annotations

import hashlib
import json
import shutil
import re
import tempfile
import time
from pathlib import Path

import captions as cap
import captionfx
import qa_check
import timeline as tl_mod
from analyze import peak_rss_mb
from common import UserError, filter_path, guard_output, inspect_output, probe, read_json, render_atomic, run, copy_atomic, write_atomic, _temporary_output, _publish_temp, _cleanup_temp
from engine import render as engine_render
from models import sha256
from render_style import STYLES, build

ROOT = Path(__file__).resolve().parent.parent
VERSION = (ROOT / "VERSION").read_text().strip()


def code_key() -> str:
    h = hashlib.sha256()
    for f in sorted([*ROOT.glob("scripts/*.py"), *ROOT.glob("presets/*.json")]):
        h.update(f.read_bytes())
    return h.hexdigest()[:12]


def key_of(payload: dict, files: list) -> str:
    data = {"p": payload, "f": [sha256(Path(f)) for f in files if f and Path(f).is_file()], "code": code_key()}
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()[:20]


class Stages:
    """Each stage output is stored by content key, so repeats and interrupted runs resume."""

    def __init__(self, cache: Path, protected=None):
        self.cache, self.log = Path(cache), []
        self.protected = list(protected or [])
        if self.cache.is_symlink():
            raise UserError("stage cache directory is a symbolic link")
        self.cache.mkdir(parents=True, exist_ok=True)

    def run(self, name: str, key: str, make) -> Path:
        if not re.fullmatch(r"[a-z]+", name) or not re.fullmatch(r"[a-f0-9]{20}", key):
            raise UserError("invalid stage cache identifier")
        target = self.cache / f"{name}-{key}.mp4"
        meta = target.with_suffix(".json")
        started = time.time()
        inspect_output(target, self.protected)
        inspect_output(meta, [*self.protected, target])
        hit = target.is_file() and meta.is_file()
        if hit:
            self._validate(target, key)
        else:
            if target.exists() or meta.exists():
                raise UserError("incomplete stage cache; choose a new cache directory")
            extra = make(target) or {}
            if not target.is_file() or target.is_symlink():
                raise UserError("stage failed to create a safe output")
            envelope = {"_vep_stage": {"key": key, "sha256": sha256(target), "sidecars": self._sidecar_hashes(target, extra)}, "data": extra}
            write_atomic(meta, json.dumps(envelope, ensure_ascii=False), [*self.protected, target], False)
        self.log.append({"stage": name, "key": key, "cached": hit, "seconds": round(time.time() - started, 2)})
        return target

    def _sidecar_hashes(self, path: Path, data: dict) -> dict:
        if not isinstance(data, dict):
            raise UserError("invalid stage cache metadata")
        allowed = {str(path.with_suffix("")) + s for s in (".srt", ".vtt", ".ass", ".captions.json")}
        files = data.get("files", [])
        if not isinstance(files, list) or not all(isinstance(f, str) and f in allowed for f in files):
            raise UserError("unexpected staged sidecar path")
        result = {}
        for f in files:
            q = Path(f)
            inspect_output(q, [*self.protected, path])
            if not q.is_file():
                raise UserError("missing staged sidecar")
            result[f] = sha256(q)
        return result

    def _validate(self, path: Path, key: str) -> dict:
        meta = path.with_suffix(".json")
        inspect_output(path, self.protected)
        inspect_output(meta, [*self.protected, path])
        envelope = read_json(meta)
        if not isinstance(envelope, dict):
            raise UserError("invalid stage cache metadata")
        data = envelope.get("data")
        expected = {"key": key, "sha256": sha256(path), "sidecars": self._sidecar_hashes(path, data)}
        if envelope.get("_vep_stage") != expected:
            raise UserError("stage cache integrity mismatch; choose a new cache directory")
        return data

    def info(self, path: Path) -> dict:
        return self._validate(path, path.stem.rsplit("-", 1)[-1])


def source_files(timeline: dict) -> list[str]:
    files = [c["src"] for c in timeline.get("clips", [])]
    captions = timeline.get("captions")
    files += list(captions.values()) if isinstance(captions, dict) else [captions] if captions else []
    plan = timeline.get("plan", {})
    files += [v for k, v in (plan.get("inputs") or {}).items() if isinstance(v, str)]
    files += (plan.get("inputs") or {}).get("secondary_inputs", [])
    files += [timeline.get("music")] + [s.get("file") for s in timeline.get("sfx") or []]
    return sorted({f for f in files if f and Path(f).is_file()})


def render_master(timeline: dict, stages: Stages, preset=None, caption_style=None, proxy=None, params=None,
                  profiles=None) -> tuple[Path, list, dict]:
    """Cut and preset stages. Returns the master video, captions on its timeline, and the delivery settings."""
    plan = dict(timeline.get("plan") or {})
    preset = preset if preset is not None else plan.get("preset")
    profiles = {k: v for k, v in (profiles or {}).items() if v}
    if preset is not None and int(preset) not in STYLES:
        raise UserError("preset must be 1..50 (see vep.py list-presets)")
    audio = dict(timeline.get("audio") or {})
    mix = {k: timeline[k] for k in ("music", "music_mode", "sfx") if timeline.get(k)}
    cut = {k: v for k, v in timeline.items() if k not in ("plan", "audio", "music", "music_mode", "sfx")}
    cut["captions_external"] = True
    if proxy:
        cut["proxy"] = proxy
    if preset is not None:
        cut.update(aspect="source", crf=14, audio={"normalize": False})
        cut.pop("grade", None), cut.pop("motion", None), cut.pop("sound", None)
    else:
        cut.update(audio=audio, **mix, **{k: v for k, v in profiles.items() if k != "intensity"})

    def make_cut(target: Path):
        job = tl_mod.build(cut)
        segments = job.captions_default or []
        engine_render(job, target, False)
        return {"segments": segments, "warnings": job.warnings, "w": job.w, "h": job.h}

    master = stages.run("cut", key_of(cut, source_files(timeline)), make_cut)
    info = stages.info(master)
    segments, warnings = info["segments"], list(info["warnings"])
    delivery = {"aspect": timeline.get("aspect"), "loudness_i": audio.get("loudness_i")}
    if preset is not None:
        meta = STYLES[int(preset)]
        aspect = timeline.get("aspect") if timeline.get("aspect") not in (None, "source") else meta["aspect"]
        spec = {"input": str(master), "aspect": aspect, **mix, **profiles, **(plan.get("inputs") or {}),
                "audio": audio, "params": {**(plan.get("params") or {}), **(params or {})},
                "crf": 14 if caption_style else 18, "captions_external": bool(caption_style)}
        if proxy:
            spec["proxy"] = proxy
        if segments and not caption_style and int(preset) in (5, 6, 23, 27):
            path = stages.cache / f"seg-{key_of({'s': segments}, [])}.json"
            content = json.dumps({"segments": segments}, ensure_ascii=False)
            inspect_output(path, [*stages.protected, master])
            if path.exists():
                if path.read_text("utf-8") != content:
                    raise UserError("segment cache mismatch; choose a new cache directory")
            else:
                write_atomic(path, content, [*stages.protected, master], False)
            spec["captions"] = str(path)

        def make_preset(target: Path):
            job = build(int(preset), {**spec, "output": str(target)})
            engine_render(job, target, False)
            return {"warnings": job.warnings, "target": job.target}

        files = [str(master), *source_files({**timeline, "clips": []})]
        master = stages.run("preset", key_of({**spec, "input": None, "id": preset}, files), make_preset)
        done = stages.info(master)
        warnings += done["warnings"]
        delivery = {"aspect": aspect, "loudness_i": done["target"]}
    else:
        delivery["loudness_i"] = audio.get("loudness_i", -14)
    delivery["warnings"] = warnings
    delivery["preset"] = preset
    return master, segments, delivery


def add_hook(source: Path, text: str, target: Path, seconds: float) -> None:
    info = probe(source)
    guard_output(target, [source], False)
    with tempfile.TemporaryDirectory(prefix="vep-hook-", dir=target.parent) as tmp:
        ass = Path(tmp) / "hook.ass"
        write_atomic(ass, cap.overlay_ass(info["width"], info["height"], [dict(start=0, end=seconds, text=text, role="cta",
                     x=0.5, y=0.16, align=5, size=0.065, box=True)]), [source], False, "utf-8-sig")
        render_atomic(["ffmpeg", "-hide_banner", "-y", "-i", str(source), "-vf",
                       f"subtitles=filename={filter_path(ass.as_posix())}:fontsdir={filter_path(cap.FONTS_DIR.as_posix())}",
                       "-c:a", "copy", "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                       str(target)], target, False, [source])


def render_project(timeline_path: Path, out: Path, preset=None, caption_style=None, lang="auto", proxy=None,
                   brand=None, params=None, profiles=None, overwrite=False, cache: Path = Path(".vep-cache/stages"),
                   hook: str | None = None, hook_seconds: float = 2.5, protected_files=None) -> dict:
    started = time.time()
    timeline = read_json(timeline_path)
    plan = timeline.get("plan") or {}
    brand = brand or plan.get("brand") or {}
    caption_style = caption_style if caption_style is not None else plan.get("caption_style")
    files = sorted(set(source_files(timeline) + [str(p) for p in (protected_files or []) if p and Path(p).is_file()]))
    before = {f: sha256(Path(f)) for f in files}
    guard_output(out, [timeline_path, *files], overwrite)
    stages = Stages(cache, [timeline_path, *files, out])
    master, segments, delivery = render_master(timeline, stages, preset, caption_style, proxy, params, profiles)
    notes, sidecars = list(delivery["warnings"]), []
    if caption_style and segments:
        platform = read_json(ROOT / "presets" / "platform.json").get(plan.get("platform", ""), {})

        def make_captions(target: Path):
            result = captionfx.apply(str(master), segments, int(caption_style), target, lang, platform.get("safe"),
                                     brand, overwrite=False, protected=[timeline_path, *files, out])
            return {"notes": result["notes"], "files": result["files"]}

        master = stages.run("captions", key_of({"style": caption_style, "lang": lang, "brand": brand,
                                                "segments": segments}, [str(master)]), make_captions)
        done = stages.info(master)
        notes += done["notes"]
        sidecars = done["files"]
    elif caption_style:
        notes.append("caption style requested but the timeline has no captions/transcript")
    if hook:
        base = master
        master = stages.run("hook", key_of({"text": hook, "s": hook_seconds}, [str(base)]),
                            lambda target: add_hook(base, hook, target, hook_seconds))
    out.parent.mkdir(parents=True, exist_ok=True)
    copy_atomic(master, out, [timeline_path, *files], overwrite)

    def free(target: Path) -> bool:
        """A side file is written only if it cannot destroy anything the user made."""
        try:
            guard_output(target, [timeline_path, *files, out], overwrite)
            return True
        except UserError:
            notes.append(f"kept existing {target.name}; not overwritten")
            return False

    copied = []
    for f in sidecars:
        suffix = ".captions.json" if f.endswith(".captions.json") else Path(f).suffix
        target = out.with_name(out.stem + suffix)
        if free(target):
            copy_atomic(Path(f), target, [timeline_path, *files, out], overwrite)
            copied.append(str(target))
    first, at = timeline["clips"][0], min(1.0, probe(out)["duration"] / 3)
    cover, compare_img = out.with_name(out.stem + ".cover.jpg"), out.with_name(out.stem + ".before-after.jpg")
    for target, args in ((cover, ["-i", str(out), "-vf", "thumbnail=90"]),
                         (compare_img, ["-ss", f"{float(first.get('start', 0)) + at:.2f}", "-i", first["src"], "-ss",
                                        f"{at:.2f}", "-i", str(out), "-filter_complex",
                                        "[0:v]scale=-2:720,setsar=1[a];[1:v]scale=-2:720,setsar=1[b];[a][b]hstack"])):
        if free(target):
            try:
                render_atomic(["ffmpeg", "-v", "error", "-y", *args, "-frames:v", "1", "-update", "1", "-q:v", "3",
                               str(target)], target, overwrite, [timeline_path, *files, out])
                copied.append(str(target))
            except UserError as exc:
                notes.append(f"preview {target.name} skipped: {exc}")
    loud = delivery["loudness_i"] if delivery["loudness_i"] is not None else -14
    aspect = delivery["aspect"] if delivery["aspect"] not in (None, "source") else None
    qa = qa_check.check(out, aspect, float(loud))
    if "no audio stream" in qa["issues"] and not any(probe(c["src"])["has_audio"] for c in timeline["clips"]):
        qa["issues"].remove("no audio stream")
        notes.append("the sources have no sound, so the output is silent")
        qa["status"] = "issues" if qa["issues"] else "pass"
    cut_issues = qa_check.cuts_inside_speech(timeline)
    if cut_issues:
        qa["issues"] += cut_issues[:10]
        qa["status"] = "issues"
    total = time.time() - started
    manifest = {"tool": "video-edit-pro", "version": VERSION, "output": str(out), "sha256": sha256(out),
                "timeline": str(timeline_path), "preset": delivery["preset"], "caption_style": caption_style,
                "sources": before, "sources_unchanged": all(sha256(Path(f)) == h for f, h in before.items()),
                "stages": stages.log, "sidecars": copied, "notes": notes, "qa": qa,
                "metrics": {"seconds": round(total, 2), "peak_rss_mb": peak_rss_mb(),
                            "render_speed_x": round(qa["duration"] / total, 2) if total else None,
                            "cache_hits": sum(s["cached"] for s in stages.log),
                            "model_tokens": "unknown (rendering makes no LLM calls)"}}
    manifest_path = out.with_suffix(".manifest.json")
    if free(manifest_path):
        write_atomic(manifest_path, json.dumps(manifest, indent=1, ensure_ascii=False), [timeline_path, *files, out], overwrite)
    return manifest


def variants(timeline_path: Path, hooks: dict, out_dir: Path, seconds: float = 2.5, **kw) -> dict:
    """A/B files that differ only in the opening title, so edit, sound, length and payoff timing are identical."""
    protected = [timeline_path, *source_files(read_json(timeline_path)), *(kw.get("protected_files") or [])]
    guard_output(out_dir / "experiment.json", protected, bool(kw.get("overwrite")))
    if any(not isinstance(kind, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", kind) for kind in hooks):
        raise UserError("hook keys must contain only letters, numbers, underscores or hyphens (1..48)")
    if len(hooks) > 6 or any(not isinstance(text, str) for text in hooks.values()):
        raise UserError("expected two to six text hooks")
    if len(hooks) < 2:
        raise UserError('hooks file needs at least two entries, e.g. {"question": "...", "result_first": "..."}')
    items = []
    for letter, (kind, text) in zip("ABCDEF", hooks.items()):
        out = out_dir / f"variant_{letter}_{kind}.mp4"
        manifest = render_project(timeline_path, out, hook=text, hook_seconds=seconds, **kw)
        items.append({"id": letter, "hook_type": kind, "hook_text": text, "file": str(out),
                      "sha256": manifest["sha256"], "duration": manifest["qa"]["duration"]})
    experiment = {"schema": "vep-experiment/1", "consumer": "ShotLoop (field mapping not verified)",
                  "controlled": f"only the title in the first {seconds:g}s differs", "variants": items,
                  "platforms": ["instagram", "youtube"], "checkpoints": ["24h", "72h"],
                  "metrics_csv_columns": "variant,platform,checkpoint,views,avg_watch_time_s,retention_pct,"
                                         "completion_pct,rewatches,saves,shares,conversions"}
    write_atomic(out_dir / "experiment.json", json.dumps(experiment, indent=1, ensure_ascii=False), protected + [Path(i["file"]) for i in items], bool(kw.get("overwrite")))
    return experiment


def stems(timeline_path: Path, out_dir: Path, overwrite=False) -> list[str]:
    """voice.wav, music.wav and sfx.wav on the edited timeline (only the parts that exist)."""
    timeline = read_json(timeline_path)
    stages = Stages(Path(".vep-cache/stages"), [timeline_path, *source_files(timeline)])
    cut = {k: v for k, v in timeline.items() if k not in ("plan", "music", "music_mode", "sfx")}
    cut.update(captions_external=True, audio={"normalize": False})
    master = stages.run("stem", key_of(cut, source_files(timeline)),
                        lambda t: engine_render(tl_mod.build(cut), t, False) and None)
    duration = probe(master)["duration"]
    out_dir.mkdir(parents=True, exist_ok=True)
    jobs = []
    if probe(master)["has_audio"]:
        jobs.append(("voice.wav", ["-i", str(master), "-vn"]))
    if timeline.get("music"):
        jobs.append(("music.wav", ["-stream_loop", "-1", "-i", timeline["music"], "-t", f"{duration:.3f}"]))
    if timeline.get("sfx"):
        inputs, chains = [], []
        for i, fx in enumerate(timeline["sfx"]):
            inputs += ["-i", fx["file"]]
            chains.append(f"[{i}:a]aresample=48000,adelay={int(float(fx.get('t', 0)) * 1000)}:all=1,apad[s{i}]")
        mixed = "".join(f"[s{i}]" for i in range(len(chains)))
        graph = ";".join(chains) + f";{mixed}amix=inputs={len(chains)}:normalize=0,atrim=0:{duration:.3f}[a]"
        jobs.append(("sfx.wav", [*inputs, "-filter_complex", graph, "-map", "[a]"]))
    written = []
    for name, args in jobs:
        target = out_dir / name
        render_atomic(["ffmpeg", "-v", "error", "-y", *args, "-ar", "48000", str(target)],
                      target, overwrite, [timeline_path, *source_files(timeline), master])
        written.append(str(target))
    return written


def export_otio(timeline_path: Path, out: Path, overwrite=False) -> str:
    try:
        import opentimelineio as otio
    except ImportError:
        raise UserError("OpenTimelineIO export needs: pip install opentimelineio")
    timeline = read_json(timeline_path)
    guard_output(out, [timeline_path, *source_files(timeline)], overwrite)
    clips = timeline.get("clips") or []
    rate = probe(clips[0]["src"])["fps"] or 30
    doc = otio.schema.Timeline(name=out.stem)
    tracks = {"V1": otio.schema.Track(name="V1", kind=otio.schema.TrackKind.Video),
              "A1": otio.schema.Track(name="A1", kind=otio.schema.TrackKind.Audio)}
    at = lambda s: otio.opentime.RationalTime(round(s * rate), rate)
    offsets = [0.0]
    for c in clips[1:]:
        cut = c.get("cut") or {}
        offsets.append((-1 if str(cut.get("type", "")).upper() == "J" else 1) * float(cut.get("offset", 0.4)) if cut else 0.0)
    offsets.append(0.0)
    for i, c in enumerate(clips):
        info = probe(c["src"])
        start, end, speed = float(c.get("start", 0)), float(c.get("end") or info["duration"]), float(c.get("speed", 1))
        for name, track in tracks.items():
            a, b = (start, end) if name == "V1" else (start + offsets[i], end + offsets[i + 1])
            if name == "A1" and not info["has_audio"]:
                track.append(otio.schema.Gap(source_range=otio.opentime.TimeRange(at(0), at((end - start) / speed))))
                continue
            clip = otio.schema.Clip(name=Path(c["src"]).name,
                                    media_reference=otio.schema.ExternalReference(target_url=str(Path(c["src"]).resolve())),
                                    source_range=otio.opentime.TimeRange(at(a), at(b - a)))
            if speed != 1:
                clip.effects.append(otio.schema.LinearTimeWarp(time_scalar=speed))
            tr = timeline.get("transition") or {}
            if i and tr.get("type", "none") != "none":
                half = at(float(tr.get("duration", 0.4)) / 2)
                track.append(otio.schema.Transition(in_offset=half, out_offset=half, metadata={"vep": tr}))
            track.append(clip)
    doc.tracks.extend(tracks.values())
    partial = _temporary_output(out)
    try:
        otio.adapters.write_to_file(doc, str(partial))
        if not partial.stat().st_size:
            raise UserError("empty OTIO output")
        _publish_temp(partial, out, [timeline_path, *source_files(timeline)], overwrite)
    finally:
        _cleanup_temp(partial)
    return str(out)
