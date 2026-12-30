# Finding and reverse-engineering references

**Finding.** Use files or folders the user gives, or links found with a search tool you really have. Report only links you saw. Download only when the user has the right, and verify the file on disk. "Performing well" claims need a source.

**Measuring.** `analyze_ref.py --ref a.mp4 b.mp4 --sheets qa/ref --out edit_spec.json --input raw.mp4` records hard cuts, dissolves, shot length, first cut, tempo and share of cuts on the beat, pause share, brightness, saturation and LUFS.

**Candidates.** `style_candidates` are rules of thumb from those numbers, not a classifier. Confirm against the sheet.

**Observing.** Open the sheets and fill `reference_blueprint.observe`: hook, transitions, typography placement, color mood, SFX/music cues. A sheet shows no sound or motion; ask the user rather than guess.

**Mapping.** Pick the style, then tune: its `shot`/rhythm setting, `timeline.json` clips for cut structure and hook, `transition`, `lut` or grade strength, caption preset and position.

Cut detection rejects camera pans and single flashes. A very soft or very long dissolve between similar pictures can still be missed: compare with the sheet.
