## 2.0.0-rc.6 — scoped source prerelease

### Breaking / Security
- Immutable outputs even with legacy --overwrite; require fresh output names.
- Read-only validated cache reuse; private logs, prompt history and raw test media excluded.
- Trusted local project directories only; no sandbox guarantee.
### Verified
- Actual synthetic local caption render and 49 hosted Linux tests.
- Windows 46 passed, 3 host-specific symlink fixture skips; local Linux 49/49.

# Changelog

## 2.0.0-rc.2 (private candidate)
- MIT code license selected; reserved original brand, third-party fonts retain their own license.
- Unique temporary output and exclusive commit for selected media and text outputs; source collision guards; optional faster-whisper no implicit download.
- Four focused safety tests plus original 23 regression tests passed locally. Remaining safety, native Windows/macOS, hosted CI and rights gates stay open.

## 2.0.0-rc1
Added: presets 31–50; 20 caption styles (FA/EN/bilingual, glass, behind-subject, data counter, brand fonts); `vep.py` CLI; analysis cache; deterministic planner with duration fitting and hooks; cached render pipeline with manifests; J/L cuts; SFX and stems; colour/motion/sound profiles; platform targets; OTIO export; A/B hook variants and result comparison; social-copy brief and checks; manual trend catalog; optional local models (speech, matting, depth); unit tests, demos and benchmark scripts.

Fixed: framing lost tilted heads; mask black level leaking 6% through cut-outs; preset-40 style stitching dropped video frames; atempo below 0.5 crashed; ezafe half-space; Latin names split across cues; loudness measurement with an audio visualiser.

## 1.x
30 styles, Persian captions, timeline, reference analysis, QA.

### RC.2 private packaging refresh — approved V4 symbol (2026-12-30)
Approved original identity assets and synthetic caption demo updated; no runtime code change. Fresh local 27/27 regression suite passed. Public gate remains HOLD.

### 2.0.0-rc.3 — private safety hardening candidate
- Analysis, stage/segment cache, preview, stems, hooks, variants and OTIO outputs protected by unique staging and no-clobber publication where appropriate.
- Stage metadata and allowed caption sidecar identities/hashes verified; refuse incomplete or mismatched caches instead of overwriting.
- Strict hook keys and explicit hook/brand inputs protected. Model files checked against pins; model download partials privately owned, archive installation/loading disabled until trustworthy member verification.
- Original approved approved V4 symbol unchanged. Official pinned Noto v2.021 hinted Regular replaces unverified prior copy; upstream OFL included.
- Public readiness remains HOLD; no native or remote claims.

## 2.0.0-rc.4 (private candidate)
- Trend catalog now uses bounded, validated immutable snapshots with exclusive output publication and strict duplicate-key/schema checks.
- General output staging checks parent and temporary-file identities, rejects linked/reparse paths and detects changes to an existing target before immutable new output publication.
- All write paths assume a trusted local project directory; no atomic hostile-directory CAS guarantee.
## RC5 — ClipTrell display identity (private)
- New public-facing name and wordmark; stable technical skill id remains video-edit-pro.
- Approved V4 symbol polygon data, palette, and transparent raster geometry preserved. Site-ready vector wordmark and lockup variants, social preview, geometry proof and original silent GIF supplied.
- Actual locally rendered synthetic Magazine Layout captions; no speech-model accuracy claim. Earlier RC4 Linux 49/49 and Windows 46 pass/3 host-specific skips are historical technical evidence; final RC5 checks recorded separately.
- No legal clearance or public publication claimed. Trusted local-project output scope remains required; hosted CI, live client activation, optional models, accessibility, and remaining release controls stay open.
