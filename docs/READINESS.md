# ClipTrell RC6 scoped regression and release status

This is a candidate for a **local CLI prerelease**, not a production guarantee.

## Evidence
- Windows Python 3.12, project-local FFmpeg with libass/libx264: 49 cases, 46 passed and 3 skipped because the host could not create symlink fixtures; 26.030 seconds. All 20 rendered caption styles and 50 preset builders tested with synthetic media.
- Earlier exact RC5 Linux: 49/49 passed, including symlink cases. Exact RC6 Linux 49/49 passed (54.645 seconds), including symlink cases; hosted CI pending. No remote release published.
- Immutable output behavior: legacy --overwrite accepted only for compatibility; existing target and sidecars are never replaced. Verified concurrent competing output, hardlink guards, source protection, cache resume to a new filename, and staged identity cleanup. Known symbolic links/reparse points rejected; trusted local project dirs required. Not an OS sandbox and not a guarantee against hostile directories with concurrent changes.
- Local original silent synthetic caption GIF: 56 frames, 720×405, 6.72 s. No private/raw test footage or personal paths included in this candidate.
- Four official caption font byte-pins verified in earlier RC3; code MIT, brand rights reserved, fonts separate SIL OFL. No model weights or FFmpeg executable bundled. Name searches preliminary only; legal trademark clearance not asserted.

## Limitations / release gates
- Optional archive-model installation/loading is deliberately disabled until verified safe extraction; other model execution and human speech accuracy not qualified. SRT-based local synthetic output only verified. Long/high-res real footage, editor interoperability, accessibility and macOS/host integration are not qualified.
- Hosted CI, exact publication/tag and artifact read-back, canonical independent review remain open. Never infer full security or account approval from these tests.
- Local raw QA logs, internal prompt history and private test/demo media are preserved separately, excluded.

- Final local Linux RC6: 49/49 before documentation/CLI-help-only refresh; Windows 46/3 skips before same refresh. Exact hosted CI for corrected commit pending.
