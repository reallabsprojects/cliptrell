# Persian / RTL captions

- Text stays in typing order; libass shapes and orders it. Never use `arabic_reshaper`, `get_display` or reversed strings. Avoid `drawtext` for Persian.
- Automatic: Arabic ي/ك → Persian ی/ک; half-space in «می‌روم», «کتاب‌ها», «‌ترین»; «? , ;» → «؟ ، ؛»; direction by the sentence's majority language (so a Persian line starting with an English brand stays right-to-left); cue and line breaks that avoid orphan words and endings on «از/به/که»; font shrinks if a line would leave the frame (measured, not estimated).
- Not automatic: spelling, «میخوام» typed with no space, names, recognition errors. The user proofreads.

## Round-trip

```bash
python SKILL_DIR/scripts/transcribe.py raw.mp4 --names "Real Labs, امیر" --out transcript.json
# the user edits transcript.proofread.srt (text only, keep numbers and times)
python SKILL_DIR/scripts/captions.py merge transcript.json transcript.proofread.srt --out corrected.json
python SKILL_DIR/scripts/render_style.py --style 6 --input raw.mp4 --captions corrected.json --output out/final.mp4
```

Standalone: `captions.py make corrected.json --aspect 9:16 --highlight --digits fa`, then `captions.py preview captions.ass --video raw.mp4 --time 2.5` and `captions.py check captions.ass`.

Presets: `hormozi` (3 words, very large), `clean`, `boxed`, `doc`. SRT input has no word timings, so highlighting is estimated; word-timed JSON is exact.

In the preview check: letters joined, sentence reads right to left, punctuation on the left end, one line mixing Persian with English or numbers.
