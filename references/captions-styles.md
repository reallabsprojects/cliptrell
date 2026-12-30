# 20 caption styles

`vep.py captions apply video.mp4 captions.json --style N --out out.mp4 [--lang fa|en|bilingual] [--brand brand.json]`
or `"caption_style": N` in a plan (`vep.py plan ... --caption-style N`). Styles are a separate pass, so any editing preset mixes with any caption style. Each render also writes SRT, VTT, ASS and `.captions.json`.

| # | Style | Needs / fallback |
|---|---|---|
| 1 | Word Pop |  |
| 2 | Kinetic Typography |  |
| 3 | Karaoke Highlight |  |
| 4 | Editorial Serif |  |
| 5 | Glass Capsule |  |
| 6 | Liquid Glass |  |
| 7 | Native Minimal |  |
| 8 | Comic Bubble |  |
| 9 | Speaker Colors | speaker labels in the transcript (otherwise one colour) |
| 10 | Behind Subject | matte model (falls back to normal top captions) |
| 11 | Spatial Text | face tracking for placement (else sides) |
| 12 | Marker Highlight |  |
| 13 | Typewriter |  |
| 14 | Paper Cutout |  |
| 15 | Neon Outline |  |
| 16 | Magazine Layout |  |
| 17 | Floating Labels | face tracking for placement (else sides) |
| 18 | Data Captions |  |
| 19 | Bilingual Glass | translations in the transcript |
| 20 | Adaptive Captions |  |

**Languages.** `fa` and `en` show one language; `bilingual` shows the source plus a supplied translation. Translations are never invented: `vep.py captions template transcript.json --lang en --out tr.json`, fill `translations.en`, have the user review it, then render from `tr.json`.

**Brand kit** (`brand.json`): `{"font_dir": "/path/to/fonts", "font": "kalameh", "accent_ass": "&H0000E5FF"}`. Kalameh is used only from the user's own licensed files; otherwise the bundled Vazirmatn (OFL). `accent_ass` is ASS BGR order.

Check after rendering: letters joined, right-to-left order, nothing clipped, face not covered. The renderer's `notes` list cues it could not keep off the face.
