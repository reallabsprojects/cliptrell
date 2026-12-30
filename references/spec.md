# edit_spec.json and timeline.json

Paths are relative to the folder you run from. Command-line flags override the file. Unknown keys are rejected.

## edit_spec.json (render_style.py)

| Field | Meaning |
|---|---|
| `style_id`, `input`, `output` | required |
| `secondary_input` / `secondary_inputs` | styles 10, 24, 30 (several cameras) |
| `depth_input` | style 29: grayscale, white = near |
| `params` | the style's own settings (`--describe N`) |
| `aspect` | `source`, `9:16`, `16:9`, `1:1`, `4:5`, `4:3` |
| `fit` | `cover` (crop), `contain` (bars), `blur` |
| `focus_x`, `focus_y` | manual crop position 0..1 (turns face following off) |
| `reframe` | `auto` (default), `center` |
| `captions` | SRT/VTT/JSON timed on the input |
| `caption_preset` | `hormozi`, `clean`, `boxed`, `doc` |
| `caption_highlight` | colour the spoken word |
| `caption_position` | `bottom`, `middle`, `top` |
| `subtitles_ass` | ready .ass; must match the output aspect, timed on the output |
| `music`, `music_mode` | `duck` (under speech) or `lead` (over it) |
| `audio.loudness_i` | LUFS target |
| `audio.denoise` | dialogue cleanup |
| `audio.music_db`, `audio.source_db` | levels |
| `lut`, `fade`, `letterbox`, `fps`, `preview_seconds` | finishing |

## timeline.json (timeline.py)

```json
{
  "aspect": "9:16",
  "transition": {"type": "fade", "duration": 0.3},
  "captions": {"raw/a.mp4": "corrected.json"},
  "caption_preset": "hormozi",
  "caption_highlight": true,
  "clips": [
    {"src": "raw/a.mp4", "start": 2.0, "end": 6.5},
    {"src": "raw/b.mp4", "start": 0, "end": 4, "speed": 1.5, "zoom": 1.12, "focus_x": 0.4}
  ]
}
```

`captions` is one file (for the first source) or a `{source: file}` map; times are those of the source and follow the cuts. Transitions: `none`, `fade`, `dissolve`, `fadeblack`, `fadewhite`, `wipeleft`, `wiperight`, `slideleft`, `slideright`, `smoothleft`, `smoothright`, `circleopen`, `zoomin`. Up to 200 clips.

## Version 2 additions

| Field | Meaning |
|---|---|
| `proxy` | render scale for previews, e.g. 0.33 |
| `crf`, `encoder` | quality; `libx264` (default), `auto`, `h264_nvenc`, `h264_videotoolbox`, `h264_qsv` |
| `intensity` | `clean`, `dynamic`, `high` (scales motion and cut rate) |
| `grade`, `motion`, `sound` | profiles from `presets/profiles.json` |
| `sfx` | `[{"file": "hit.wav", "t": 3.2, "gain_db": -6}]` (user-supplied) |
| `audio.normalize` | `false` keeps the original level |
| `audio.deess` | de-esser |
| clip `cut` | `{"type": "J"|"L", "offset": 0.4}` (timeline only, hard picture cuts) |
| `plan` | written by `vep.py plan`: preset, caption_style, platform, params, `inputs` (secondary_input etc.), notes |

Not available: de-echo / dereverberation (no filter or bundled model for it).
