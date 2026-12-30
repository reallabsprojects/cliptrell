# Benchmark (measured)

One machine: Linux x86_64, **1 CPU**, FFmpeg 6.1. Same 9 s edit (three cuts + preset 5), version 1 vs version 2. Raw numbers: `benchmark.json`. Reproduce: `python tests/benchmark.py video.mp4 --baseline <v1 folder>`.

| Run | v1 | v2 |
|---|---|---|
| First | 12.86 s | 13.95 s (8.5 % slower) |
| Repeat, nothing changed | 13.76 s | 3.08 s (77.6 % less, 2 cache hits) |
| Peak RSS | not measured | 110.6 MB |

The repeat gain comes from the stage cache; it does not apply to a changed edit. In this run v2's QA reported "issues" correctly: the benchmark's arbitrary cut points fall inside speech. Model token use: not measured (rendering makes no LLM calls). One run per case, so expect some noise.
