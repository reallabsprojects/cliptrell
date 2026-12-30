<p align="center"><img src="docs/brand/ClipTrell-Social-Preview.png" alt="ClipTrell | Real Labs" width="100%"></p>

# ClipTrell

**Cut with intent.** A local-first Agent Skill for editing and captioning video with Python and FFmpeg.

[فارسی](README.fa.md) · [Quickstart](docs/QUICKSTART.md) · [Readiness](docs/READINESS.md) · [Security](SECURITY.md)

[Project website](https://reallabsprojects.github.io/cliptrell/) · [Exact RC6 source release and checksum](https://github.com/reallabsprojects/cliptrell/releases/tag/v2.0.0-rc.6)

The release manifest and QA apply to the immutable RC6 tag; this main-branch README adds the project website link.

![Synthetic original footage processed with the local caption pipeline](docs/brand/ClipTrell-Launch.gif)

[Approved V4 symbol identity](docs/brand/ClipTrell-Identity.png) · [Geometry evidence](docs/brand/ClipTrell-Symbol-Geometry.png) · [Release checklist](docs/RELEASE_CHECKLIST.md)

## What it offers
- 50 editing presets and 20 Persian, English and bilingual caption styles. Some presets require optional local models, extra inputs or fallbacks.
- Transcript-based planning, J/L cuts, silence removal, framing and an editable QA workflow.
- Local SRT/VTT/ASS and rendered video, with explicit review for Persian speech and translations.

## Try the CLI
Install Python (3.9+ declared; this revision tested on Python 3.12) and FFmpeg/ffprobe with libass through your own trusted package manager. No binaries or model weights are included. Use local copies of footage you own or are licensed to edit.

```sh
python scripts/vep.py doctor
python scripts/vep.py list-presets
python scripts/vep.py style --style 3 --input input.mp4 --output edited.mp4 --dry-run
python scripts/vep.py style --style 3 --input input.mp4 --output edited.mp4
```

With a reviewed local SRT:

```sh
python scripts/vep.py captions apply edited.mp4 captions.srt --style 7 --out captioned.mp4
python scripts/vep.py qa --input captioned.mp4
```

Keep footage local. Archive-based Sherpa model download/loading is temporarily disabled until verified member extraction is complete. Optional models are not automatically downloaded by the faster-whisper backend; obtain separate consent before downloading any model or installing optional packages. Do not overwrite source material.

The stable technical skill id and folder remain `video-edit-pro` for compatibility. Extract the source archive into that folder, or clone with `git clone https://github.com/reallabsprojects/cliptrell.git video-edit-pro` for local CLI use. The `video-edit-pro/` folder is structured according to [Agent Skills specification](https://agentskills.io/specification). Native RC6 Linux and Windows CLI were tested; hosted Linux passed on the same runtime. Live Claude/Codex installation, optional-model quality and macOS are not qualified. **RC6 source-only prerelease**, not production readiness. See [QA](docs/RELEASE-QA.md) and [known limitations](docs/READINESS.md).

## Participate
Report reproducible issues using a minimal synthetic fixture, without uploading private footage, credentials or unlicensed media. See [Contributing](CONTRIBUTING.md), [Roadmap](ROADMAP.md) and [third-party notices](THIRD_PARTY_NOTICES.md).

Code: MIT. Original brand: rights reserved to Real Labs ([brand policy](docs/brand/BRAND-RIGHTS.md)). Bundled fonts: OFL. Built by Amir Mirbagheri / Real Labs.

### RC4 safe output scope
Use only a trusted project directory you control, not a shared/malicious concurrently mutable directory. The output guard rejects known links/reparse points and detects identity changes during staging. All outputs are immutable, even with --overwrite. Use a new filename. It is not an operating-system sandbox. Trend catalogs are immutable snapshots; adding to an existing catalog requires --out with a NEW path. Maximum 1 MiB, 500 rows, 2048 characters each field. Existing catalog and concurrent results remain untouched; list/validate require a real existing catalog.
[Site-ready vector lockups](docs/brand/cliptrell-lockup-dark.svg) · [Light-surface version](docs/brand/cliptrell-lockup-light.svg) · Original silent synthetic GIF above.

### RC6 immutable outputs
Existing outputs are never replaced, including with the deprecated --overwrite flag. The flag is accepted only for CLI compatibility; choose a NEW filename. Use a trusted local directory, not a shared/untrusted writable tree. No sandbox, hostile-directory race guarantee or broad security claim. The public package contains the authorized synthetic launch GIF only; raw test footage, local test logs and internal prompts stay private.
