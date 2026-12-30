# Compatibility with version 1

| Item | Status | Evidence |
|---|---|---|
| Style IDs 1–30 | kept, same names | version-1 self test: 30/30 passed on the v2 code |
| Accuracy checks and timeline | kept | version-1 self test passed |
| `render_style.py`, `timeline.py`, `captions.py`, `qa_check.py`, `analyze_ref.py`, `transcribe.py`, `probe.py` | kept | same flags; `vep.py` is an added front end |
| v1 spec keys | accepted | unknown keys are still rejected |

Behaviour changes: face framing also uses the subject mask when the model is installed; QA now also reports flashes above 3 per second and cuts inside speech; `references/styles-30.md` is replaced by `references/presets.md`; `transcribe.py` can use a local sherpa-onnx model; hardware encoders are opt-in. Pixel output is not guaranteed identical to v1.
