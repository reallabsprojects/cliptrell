# Planned pipeline (analyze → plan → preview → render → QA)

```bash
V="python SKILL_DIR/scripts/vep.py"
$V doctor
$V transcribe raw.mp4 --out transcript.json        # or use the user's SRT; user proofreads
$V plan raw.mp4 --transcript transcript.json --content interview --platform instagram_reels \
   --intensity dynamic --duration 45 --preset 5 --caption-style 3 --out timeline.json
$V preview timeline.json                           # low-resolution proxy
$V render timeline.json --out out/final.mp4        # cached stages; writes manifest + QA
```

**One planning pass.** `$V analyze raw.mp4 --transcript transcript.json` prints a compact `brief` (units with ids, times, short text). Reply once with `{"drop": [ids], "keep_only": [ids], "hook": id}` in a file and pass `--decisions file.json` to `plan`. Do not paste whole transcripts or logs into the chat.

**Manual control.** Edit `timeline.json` (clips, `speed`, `zoom`, `focus_x`, `"cut": {"type": "J", "offset": 0.5}`), or `plan --keep 3-9 --remove 12-14 --hook 20-23 --remove-fillers`. `--intensity clean|dynamic|high`. A hook is only moved to the front when asked, and is noted.

**Profiles** (mix with any preset): `--grade warm|cool|teal_orange|mono|faded|punchy`, `--motion drift|push|breathe|handheld`, `--sound dialogue|podcast|natural|warm|bright|broadcast`.

**Caching.** Stage outputs are keyed by source hashes, settings and code version in `.vep-cache/`; repeats and interrupted runs resume.

**Other.** `variants timeline.json --hooks hooks.json` (A/B files differing only in the first 2.5 s title), `compare metrics.csv`, `export-timeline timeline.json` (OTIO), `stems timeline.json` (voice/music/sfx), `trend add|list|validate` (manual, evidence-labelled notes).

**Models** (optional, offline after download): `$V models list`; `$V models download matte|depth|whisper-base|whisper-small --yes` only after the user agrees to the size and licence.

### RC4 safe output scope
Use only a trusted project directory you control, not a shared/malicious concurrently mutable directory. The output guard rejects known links/reparse points and detects identity changes during staging. All outputs are immutable, even with --overwrite. Use a new filename. It is not an operating-system sandbox. Trend catalogs are immutable snapshots; adding to an existing catalog requires --out with a NEW path. Maximum 1 MiB, 500 rows, 2048 characters each field. Existing catalog and concurrent results remain untouched; list/validate require a real existing catalog.
### RC6 immutable outputs
Existing outputs are never replaced, including with the deprecated --overwrite flag. The flag is accepted only for CLI compatibility; choose a NEW filename. Use a trusted local directory, not a shared/untrusted writable tree. No sandbox, hostile-directory race guarantee or broad security claim. The public package contains the authorized synthetic launch GIF only; raw test footage, local test logs and internal prompts stay private.
