# Third-party components

Project code: MIT, approved by the owner. Brand assets: reserved under docs/brand/BRAND-RIGHTS.md. Fonts retain SIL OFL. Optional model and footage redistribution rights are not implied; no model or externally sourced footage is included in the release payload.

| Component | Licence | How it is used |
|---|---|---|
| Vazirmatn 33.0.3 | SIL OFL 1.1 (`assets/fonts/OFL.txt`) | bundled |
| Noto Naskh Arabic | SIL OFL 1.1 (`assets/fonts/OFL-NotoNaskhArabic.txt`) | bundled |
| FFmpeg / libass | LGPL or GPL depending on build | system dependency, not bundled |
| OpenCV | Apache-2.0 | optional pip package |
| ONNX Runtime | MIT | optional pip package |
| sherpa-onnx | Apache-2.0 | optional pip package |
| Whisper models (sherpa-onnx export) | MIT | archive-based installation and loading disabled pending verified safe extraction |
| U-2-Net `u2netp.onnx` (rembg release) | Apache-2.0 | downloaded only on request |
| MiDaS v2.1 small | MIT | downloaded only on request |
| faster-whisper, OpenTimelineIO | MIT, Apache-2.0 | optional |
| Test clips: intel-iot-devkit/sample-videos | CC BY 4.0 | fetched by `tests/real_clips.py`; demos derived from them need this attribution |
| `jfk.flac` from openai/whisper tests | repository MIT; US government recording | fetched by the same script |

Kalameh is proprietary and is not included.

Upstream font license sources: https://github.com/rastikerdar/vazirmatn and https://github.com/notofonts/arabic. Embedded versions inspected: Vazirmatn 33.003, Noto Naskh Arabic 2.021. RC3: three bundled Vazirmatn v33.003 TTFs independently byte-matched to pinned official sources. Noto Naskh Arabic replaced with v2.021 official hinted static Regular (SHA256 6f0a92031367b2f5a2078fe9d24f3433122b61a0bad57c423aad8f3c39aa2e6e); OFL.txt from that verified release retained. No other font modified. This is provenance evidence, not broader rights/trademark clearance.
