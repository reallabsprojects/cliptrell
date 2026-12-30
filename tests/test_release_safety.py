"""Focused regressions for release hardening. No network or personal media."""
import os, sys, unittest, tempfile
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent.parent/'scripts'))
import common, captions, transcribe
class ReleaseSafety(unittest.TestCase):
    def test_existing_partial_untouched_and_output_exclusive(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);out=root/'result.mp4';old=root/'result.partial.mp4';old.write_bytes(b'keep')
            def fake(cmd):
                Path(cmd[-1]).write_bytes(b'new');out.write_bytes(b'created during render')
                return type('P',(),{'stderr':'','returncode':0})()
            with patch.object(common,'run',fake), self.assertRaises(common.UserError):common.render_atomic(['ffmpeg',str(out)],out)
            self.assertEqual(old.read_bytes(),b'keep');self.assertEqual(out.read_bytes(),b'created during render')
            self.assertFalse(list(root.glob('.vep-*')))
    def test_hardlink_and_symlink_protected(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);src=root/'source';src.write_bytes(b'original');h=root/'hard';os.link(src,h)
            with self.assertRaises(common.UserError):common.write_atomic(h,'bad',[src],True)
            self.assertEqual(src.read_bytes(),b'original')
            link=root/'link'
            try:
                link.symlink_to(src)
            except OSError as exc:
                self.skipTest(f"hardlink checks passed; symlink fixture unavailable: {exc}")
            with self.assertRaises(common.UserError):common.write_atomic(link,'bad',[],True)
            self.assertEqual(src.read_bytes(),b'original')
    def test_caption_source_not_overwritten(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'a.srt';p.write_bytes(b'original')
            with self.assertRaises(common.UserError):captions.write(p,'new', True,[p])
            self.assertEqual(p.read_bytes(),b'original')
    def test_offline_faster_whisper_explicit(self):
        from types import SimpleNamespace
        with patch.dict(sys.modules, {'faster_whisper':SimpleNamespace(WhisperModel=lambda *a,**kw: self.fake_model(**kw))}):
            self.assertEqual(transcribe.faster(Path('fake.wav'),'fa','small',''),[])
    def fake_model(self,**kw):
        self.assertTrue(kw['local_files_only']);return type('M',(),{'transcribe':lambda *a,**kw:([],None)})()
if __name__=='__main__':unittest.main()
