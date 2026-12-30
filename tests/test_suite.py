"""Functional regression tests on synthetic media. Run: python -m unittest discover -s tests -v"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import analyze
import captionfx
import captions
import common
import engine
import experiment
import planner
import project
import qa_check
import social
import trend
from render_style import STYLES, build


def ff(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True)


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = Path(tempfile.mkdtemp(prefix="vep-unit-"))
        cls.old = os.getcwd()
        os.chdir(cls.dir)
        beeps = "sine=f=300:d=8,volume='if(lt(mod(t,2),1.2),0.8,0)':eval=frame"
        ff("-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=8", "-f", "lavfi", "-i", beeps, "-pix_fmt", "yuv420p",
           "-shortest", "a.mp4")
        ff("-f", "lavfi", "-i", "smptebars=s=360x640:r=25:d=3", "-pix_fmt", "yuv420p", "silent_portrait.mp4")
        (cls.dir / "c.srt").write_text("1\n00:00:00,100 --> 00:00:01,100\nسلام به همه\n\n2\n00:00:02,000 --> "
                                       "00:00:03,200\nپروژه ی Real Labs آماده شد\n", "utf-8")

    @classmethod
    def tearDownClass(cls):
        os.chdir(cls.old)
        shutil.rmtree(cls.dir, ignore_errors=True)


class Inputs(Base):
    def test_probe_orientation_and_no_audio(self):
        self.assertFalse(common.probe("silent_portrait.mp4")["has_audio"])
        self.assertGreater(common.probe("a.mp4")["width"], common.probe("a.mp4")["height"])

    def test_corrupt_input_is_a_clear_error(self):
        Path("broken.mp4").write_bytes(Path("a.mp4").read_bytes()[:2000])
        with self.assertRaises(common.UserError):
            build(3, {"input": "broken.mp4", "output": "x.mp4"})

    def test_variable_frame_rate_is_made_constant(self):
        ff("-i", "a.mp4", "-vf", "select='not(mod(n,3))+lt(n,60)',setpts=PTS", "-fps_mode", "vfr", "-an", "vfr.mp4")
        job = build(3, {"input": "vfr.mp4", "output": "v.mp4", "proxy": 0.25})
        engine.render(job, Path("v.mp4"), True)
        self.assertFalse(common.probe("v.mp4")["vfr"])


class Safety(Base):
    def test_never_overwrites_source_or_existing_or_symlink(self):
        for out, overwrite in (("a.mp4", True), ("./a.mp4", True)):
            with self.assertRaises(common.UserError):
                common.guard_output(Path(out), ["a.mp4"], overwrite)
        Path("there.mp4").write_text("x")
        with self.assertRaises(common.UserError):
            common.guard_output(Path("there.mp4"), ["a.mp4"], False)
        try:
            os.symlink("a.mp4", "link.mp4")
        except OSError as exc:
            self.skipTest(f"symlink fixture unavailable on this host: {exc}")
        with self.assertRaises(common.UserError):
            common.guard_output(Path("link.mp4"), [], True)

    def test_side_files_never_replace_the_users_captions(self):
        original = Path("c.srt").read_bytes()
        shutil.copy("c.srt", "mine.srt")
        ff("-i", "a.mp4", "-t", "3", "-c", "copy", "short.mp4")
        result = captionfx.apply("short.mp4", captions.load_segments(Path("mine.srt")), 7, Path("mine.mp4"),
                                 protected=["mine.srt"])
        self.assertEqual(Path("mine.srt").read_bytes(), original)
        self.assertTrue(any("not overwritten" in n for n in result["notes"]))

    def test_hostile_file_names_are_data(self):
        name = "پوشه it's [x]; $(touch pwned)," + ("" if os.name == "nt" else ":") + ".mp4"
        shutil.copy("a.mp4", name)
        job = build(3, {"input": name, "output": "h.mp4", "captions": "c.srt", "proxy": 0.25})
        engine.render(job, Path("h.mp4"), True)
        self.assertTrue(Path("h.mp4").exists())
        self.assertFalse(Path("pwned").exists())


class Planning(Base):
    def test_cache_hit_and_invalidation(self):
        first = analyze.analyze("a.mp4", Path("cache"))
        second = analyze.analyze("a.mp4", Path("cache"))
        other = analyze.analyze("a.mp4", Path("cache"), transcript="c.srt")
        self.assertEqual([first["metrics"]["cache"], second["metrics"]["cache"], other["metrics"]["cache"]],
                         ["miss", "hit", "miss"])

    def test_planner_is_deterministic_and_respects_locks(self):
        data = analyze.analyze("a.mp4", Path("cache"))
        args = dict(duration=3, keep=[[4.0, 5.0]], remove=[[0, 1]])
        one, two = planner.plan(data, **args), planner.plan(data, **args)
        self.assertEqual(one, two)
        self.assertTrue(any(c.get("locked") for c in one["clips"]))
        self.assertLessEqual(one["plan"]["duration"], 3.3)
        self.assertFalse(any(c["start"] < 0.9 and not c.get("locked") for c in one["clips"]))

    def test_pipeline_leaves_sources_untouched_and_resumes(self):
        data = analyze.analyze("a.mp4", Path("cache"), transcript="c.srt")
        Path("t.json").write_text(json.dumps(planner.plan(data, captions="c.srt", preset=3)), "utf-8")
        before = Path("a.mp4").read_bytes()
        first = project.render_project(Path("t.json"), Path("p.mp4"), caption_style=7, proxy=0.25)
        original_output = Path("p.mp4").read_bytes()
        with self.assertRaises(common.UserError):
            project.render_project(Path("t.json"), Path("p.mp4"), caption_style=7, proxy=0.25, overwrite=True)
        self.assertEqual(original_output, Path("p.mp4").read_bytes())
        # Reuse the same cached stages, but every output is a fresh immutable file.
        again = project.render_project(Path("t.json"), Path("p2.mp4"), caption_style=7, proxy=0.25, overwrite=True)
        self.assertEqual(before, Path("a.mp4").read_bytes())
        self.assertTrue(first["sources_unchanged"])
        self.assertEqual(again["metrics"]["cache_hits"], 3)
        self.assertTrue(Path("p.srt").exists() and Path("p.vtt").exists() and Path("p.ass").exists())

    def test_ab_variants_keep_timing(self):
        Path("v.json").write_text(json.dumps({"clips": [{"src": "a.mp4", "start": 0, "end": 3}]}), "utf-8")
        result = project.variants(Path("v.json"), {"question": "چرا؟", "result_first": "نتیجه"}, Path("ab"), proxy=0.25)
        self.assertEqual(len({v["duration"] for v in result["variants"]}), 1)

    def test_invisible_edit_keeps_picture_and_sound_together(self):
        job = build(40, {"input": "a.mp4", "output": "i.mp4", "proxy": 0.25, "params": {"max_pause": 0.5}})
        engine.render(job, Path("i.mp4"), True)
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=duration", "-of", "csv=p=0", "i.mp4"],
                             capture_output=True, text=True).stdout.split()
        self.assertLess(job.duration, 7.5)  # pauses were really removed
        self.assertAlmostEqual(float(out[0]), float(out[1]), delta=0.15)

    def test_j_cut_moves_sound_not_picture(self):
        ff("-f", "lavfi", "-i", "sine=f=300:d=4", "-f", "lavfi", "-i", "color=red:s=320x180:r=30:d=4", "-shortest", "r.mp4")
        ff("-f", "lavfi", "-i", "sine=f=1200:d=4", "-f", "lavfi", "-i", "color=blue:s=320x180:r=30:d=4", "-shortest", "b.mp4")
        import detect
        import timeline
        job = timeline.build({"clips": [{"src": "r.mp4", "start": 0.5, "end": 2.5},
                                        {"src": "b.mp4", "start": 1, "end": 3, "cut": {"type": "J", "offset": 0.5}}],
                              "audio": {"normalize": False}})
        engine.render(job, Path("j.mp4"), True)
        x = detect.pcm("j.mp4", 8000)
        freq = lambda t: sum((x[i - 1] < 0) != (x[i] < 0) for i in range(int(t * 8000), int(t * 8000) + 400)) * 10
        switch = next(t / 100 for t in range(100, 300) if freq(t / 100) > 800)
        self.assertAlmostEqual(switch, 1.5, delta=0.08)


class Captions(Base):
    def test_persian_rules(self):
        self.assertEqual(captions.normalize("پروژه ی ما می رود?"), "پروژه\u200cی ما می\u200cرود؟")
        self.assertTrue(captions.is_rtl("Claude Code خیلی خوب کار می‌کنه"))
        words = "پروژه‌ی Real Labs خیلی خوب".split()
        for chunk in captions.split_phrase([{"w": w, "s": i, "e": i + 1} for i, w in enumerate(words)], 3, 14):
            self.assertNotEqual(chunk[-1]["w"], "Real")

    def test_all_twenty_styles_render_and_export(self):
        segments = captions.load_segments(Path("c.srt"))
        for segment, translation in zip(segments, ["Hello everyone", "Real Labs is ready"]):
            segment["translations"] = {"en": translation}
        ff("-i", "a.mp4", "-t", "3.4", "-vf", "scale=360:640:force_original_aspect_ratio=increase,crop=360:640",
           "-c:a", "aac", "tall.mp4")
        for style in captionfx.STYLES:
            with self.subTest(style=style):
                result = captionfx.apply("tall.mp4", segments, style, Path(f"s{style}.mp4"), sidecars=style == 1)
                self.assertGreater(result["cues"], 0)
        self.assertTrue(Path("s1.captions.json").exists())

    def test_translation_is_never_invented(self):
        with self.assertRaises(common.UserError):
            captionfx.localised(captions.load_segments(Path("c.srt")), "en")


class Presets(Base):
    def test_catalog_matches_builders(self):
        meta = json.loads((ROOT / "presets" / "editing.json").read_text("utf-8"))["presets"]
        self.assertEqual([m["id"] for m in meta], list(range(1, 51)))
        self.assertEqual(set(STYLES), set(range(1, 51)))
        for m in meta:
            self.assertEqual(m["name"], STYLES[m["id"]]["name"])
            self.assertTrue(m["category"] and m["content_types"] and m["aspects_supported"])

    def test_settings_are_validated(self):
        for params in ({"punsh": 1}, {"punch": 9}):
            with self.assertRaises(common.UserError):
                build(1, {"input": "a.mp4", "output": "x.mp4", "params": params}, dry=True)

    def test_missing_assets_fall_back_or_fail_honestly(self):
        for sid in (39, 24):
            with self.assertRaises(common.UserError):
                build(sid, {"input": "a.mp4", "output": "x.mp4"})
        job = build(38, {"input": "a.mp4", "output": "x.mp4"})
        self.assertTrue(any("never invented" in w for w in job.warnings))

    def test_dry_run_builds_every_preset(self):
        for sid in STYLES:
            spec = {"input": "a.mp4", "output": "x.mp4"}
            if sid in (10, 24, 30, 36, 37, 39, 47):
                spec["secondary_input"] = "a.mp4"
            if sid == 29:
                spec.update(input="still.png")
                if not Path("still.png").exists():
                    ff("-i", "a.mp4", "-frames:v", "1", "still.png")
            if sid == 6:
                spec["captions"] = "c.srt"
            with self.subTest(preset=sid):
                job = build(sid, spec, dry=True)
                self.assertTrue(engine.command(job, Path("x.mp4")))
                if job.tmp:
                    shutil.rmtree(job.tmp, ignore_errors=True)


class Helpers(Base):
    def test_flash_limit_is_detected(self):
        ff("-f", "lavfi", "-i", "color=black:s=160x90:r=30:d=2,drawbox=w=iw:h=ih:color=white:t=fill:"
           "enable='lt(mod(t,0.2),0.1)'", "-pix_fmt", "yuv420p", "strobe.mp4")
        self.assertGreater(qa_check.flash_rate(Path("strobe.mp4")), 3)

    def test_social_copy_check(self):
        draft = {"hook": "۹۰٪ مردم", "caption": "وایرال", "cta": "ببین", "hashtags": ["#a"]}
        result = social.check(draft, Path("c.srt"), "instagram")
        self.assertEqual(len(result["issues"]), 2)

    def test_trend_needs_evidence(self):
        entry = dict(name="x", platform="instagram", observed_date="2026-01-01", status="observed", visual_pattern="y")
        self.assertTrue(any("source_url" in i for i in trend.validate(entry)))

    def test_compare_flags_small_samples(self):
        Path("m.csv").write_text("variant,platform,checkpoint,views,completion_pct\nA,youtube,24h,100,30\nB,youtube,24h,120,60\n")
        self.assertTrue(experiment.compare(Path("m.csv"))[0]["flags"])


if __name__ == "__main__":
    unittest.main()
