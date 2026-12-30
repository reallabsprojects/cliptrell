# Social copy (FA / EN)

1. `vep.py social brief transcript.json --platform instagram --lang fa --style question` gives the facts allowed: sentences, numbers, names.
2. Write a JSON draft with `hook, caption, cta, hashtags, title_options, cover_text, pinned_comment`.
3. `vep.py social check transcript.json --draft draft.json --platform instagram` flags numbers or quotes not in the video, hype words and too many hashtags. Fix, then let the user review. Nothing is published.

Styles: `question` (opens on the viewer's question), `result-first` (the outcome, then how), `educational` (one lesson, plain steps), `storytelling` (situation, turn, outcome from the video), `curiosity-gap` (hold one real detail back; the video must answer it), `comparison` (only comparisons the video makes), `verified-quote` (exact words from the transcript, in «»), `humor` (light, never at a person's expense), `behind-the-scenes` (how it was made, only if the video shows it), `product-introduction` (what it does as shown; no new features).

No invented features, testimonials, statistics or "viral" claims. Platform hashtag limits here are editable defaults, not platform rules.
