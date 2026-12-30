# RC6 source-only prerelease — canonical P0 scope review

[Real Labs standard v2 (95 controls)](https://github.com/reallabsprojects/reallabsprojects/blob/main/RELEASE_STANDARD_V2.md) · [QA evidence](RELEASE-QA.md)

**Scope:** local CLI source-only prerelease, trusted project directories. Not 95/95 production qualification. The following controls are assessed within this scope; post-release controls are executed at publication.

| Control | Status and evidence |
|---|---|
| G01.07–08 | PASS scoped: actual synthetic outputs, 50 preset builders, 20 real caption render styles, clean hosted Linux CLI checkout/doctor/tests; native Windows test and skips disclosed. |
| G02.07 / G03.05 / G03.09 | PASS scoped: owner-authorized MIT code/docs, brand reserved, four byte-verified OFL fonts, no models/binaries. No formal trademark clearance claimed. |
| G03.04 / G08.01 | PASS: exact staged ZIP/source scan; private logs, raw demo/test media, internal prompts, personal paths and secrets excluded; authorized GIF only. |
| G05.02–03 | PASS scoped: source-only CLI exact runtime tests; Linux 49/49, Windows 46 pass/3 symlink skips; hosted run #1 49/49. |
| G05.07 | PASS scoped exception: manual-only CI prevents automatic private quota consumption, pinned actions, contents read, no persisted checkout credentials, 12-minute timeout; actual run verified. |
| G05.11 | PASS claim boundary: no unsupported performance/security guarantees. |
| G07.01–04 | RC6 SemVer source prerelease; exact commit/tag/ZIP SHA and readback are recorded in Release. Source archive CRC and manifest validated. |
| G07.05 | N/A: source-only ZIP; no executable requiring code signing; checksum is not a signature. |
| G07.07 | PASS: breaking immutable outputs, migration, tests, limitations, credits and checksum in release notes. |
| G07.08 | PASS scoped CLI: clean hosted source checkout and native synthetic run; installer/upgrade/agent-host activation N/A to source-only package and not claimed. |
| G07.10 / G10.04 | Owner-approved public ClipTrell source prerelease; publication readback required; no force-tag/historical alteration. |
| G07.12 | Post-public verification: exact tag/commit, files, downloadable checksum and signed-out repository/release access. |
| G08.02 | PASS: minimal CI read access, no leaked secrets. |
| G08.05–07 | PASS within trusted-local scope: source/alias/concurrent write regressions, immutable outputs, no implicit cloud/media upload; archive models fail closed. Hostile parent-directory races and separate security audit not claimed. |
| G08.10 | N/A: creative CLI not an agent-security runtime/sandbox or security certification. |
| G09.02 | PASS scoped: actual core CLI flow, source and prior output preserved, cache reuse with fresh name. |
| G10.01 / G10.03 | Scoped checklist and actual evidence; unqualified environments, models and broader production controls remain explicitly open. |

Open P1/P2 preview work: mobile README render, broader lint/coverage/SBOM/dependency audits, security/branch policy settings subject to owner approval, external testers, community discussion participation and external feedback, macOS/actual agent host activation, real speech/long media/editor/accessibility. No unsupported claim; review at 24/72 hours after public release.

## Post-publication update - 2026-12-30

Public RC6 source archive and SHA-256 file were independently downloaded and verified; tagged commit 11cf9b05041de0d04c5aea30296f573960c47bbe remains immutable. The project site, README website link, Real Labs profile and Linktree, and repository Topics/Discussions are now live. Website desktop/mobile rendering and exact static assets were checked. Remaining macOS, optional-model, agent-host, production and broader security gates are unchanged.
