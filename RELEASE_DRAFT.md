# ClipTrell v2.0.0-rc.6 — source-only prerelease notes

Local-first editing and bilingual captions for AI agents. Technical skill ID remains video-edit-pro.

- **Added:** 50 editing presets, 20 caption styles, source planning/QA, original ClipTrell identity and silent synthetic GIF.
- **Breaking / safety:** existing outputs never replaced even with legacy --overwrite; new filenames required. Cache reuse is read-only; source and prior results preserved.
- **Verified:** local Linux 49/49, Windows 46 passed and 3 symlink-fixture skips; hosted Linux RC6 runtime 49/49, doctor success. Exact release validation and artifact SHA are linked in Release.
- **Limitations:** trusted local folders only; no sandbox/security certification, optional archive models disabled, no human speech quality, macOS, host activation or production claims. No bundled FFmpeg or model weights.
- MIT code/docs; brand reserved; caption fonts separate OFL. No legal trademark clearance claimed.
- Source-only ZIP plus SHA-256, not a signed executable. Built by Amir Mirbagheri / Real Labs.
