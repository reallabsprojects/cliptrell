# ClipTrell v2.0.0-rc.6 — source-only CLI prerelease

## Verified scope
- Native Windows Python 3.12 and project-local FFmpeg with libass/libx264: 49 cases, 46 passed, 3 skipped because the host could not create symlink fixtures; 26.030 seconds.
- Local Linux RC6: 49/49 passed, including symlink fixtures, 54.645 seconds.
- Hosted Ubuntu RC6 runtime: [workflow #1](https://github.com/reallabsprojects/cliptrell/actions/runs/52759841051), commit [4a1e8c0](https://github.com/reallabsprojects/cliptrell/commit/4a1e8c052c1d50c4863571073aa31e2ed4dbbb1b), Python 3.12.16 and FFmpeg 8.0.1. 49/49 passed in 40.896 seconds, doctor ok, required filters present. This release-readiness documentation revision does not change scripts, tests, assets, or workflow. Exact final release validation is linked in release notes.
- Synthetic evidence: 20 rendered caption styles and 50 preset dry-run builders. No real speech-model accuracy, long/high-resolution footage, macOS/agent-host integration, production deployment, editor interoperability, or accessibility claims.
- Breaking immutable outputs: legacy --overwrite accepted only for CLI compatibility; no existing output/source/sidecars are replaced. New filenames required, concurrent contenders preserved, verified stage cache read checks separated from write guard. Trusted local project dirs only, not shared/hostile mutable directories. Not a sandbox or broad security assurance.
- Original authorized silent caption GIF: 56 frames, 720×405, 6.72 s; no private/raw test media, personal paths, internal prompts, keys, executable or model weights in the source package.
- Four official caption font byte-pins verified in prior safety revisions; code MIT, brand reserved, separate SIL OFL fonts. Optional archive-model install/loading deliberately unavailable; formal trademark clearance not asserted.

## Release evidence
Source-only archive and SHA-256, not a signed binary; final tag/commit and download checksum are verified in the release read-back. One manually dispatched minimal-permission CI job by design, with free included quota checked first; no automatic private Actions runs. The full canonical standard includes additional P1/P2 quality/community/website and host qualification tasks that are explicitly not completed by this limited preview.
