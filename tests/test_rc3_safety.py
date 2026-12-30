"""Synthetic focused safety checks: no actual model/network dependency."""
import hashlib,json,os,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent.parent/'scripts'))
import analyze,common,models,project

class RC3Safety(unittest.TestCase):
    def test_analysis_source_alias_not_clobbered(self):
        with tempfile.TemporaryDirectory() as d:
            r=Path(d);src=r/'src.mp4';src.write_bytes(b'original input')
            digest=models.sha256(src);extra=hashlib.sha256(b'none').hexdigest()[:16]
            alias=r/'cache'/f'{digest[:16]}-v{analyze.VERSION}-{extra}'/'analysis.json';alias.parent.mkdir(parents=True);os.link(src,alias)
            with patch.object(analyze,'probe',return_value={}),self.assertRaises(common.UserError):
                analyze.analyze(str(src),r/'cache',fresh=True)
            self.assertEqual(src.read_bytes(),b'original input')

    def test_analysis_cli_output_race_kept(self):
        with tempfile.TemporaryDirectory() as d:
            r=Path(d);src=r/'src';src.write_bytes(b'original');out=r/'full.json'
            def compute(*a,**kw):
                out.write_bytes(b'concurrent writer')
                return {}
            with patch.object(analyze,'analyze',side_effect=compute),patch.object(sys,'argv',['analyze',str(src),'--out',str(out)]):
                with self.assertRaises(common.UserError):analyze.main()
            self.assertEqual(out.read_bytes(),b'concurrent writer')

    def test_stage_preexisting_partial_metadata_kept(self):
        with tempfile.TemporaryDirectory() as d:
            r=Path(d);k='a'*20;side=r/f'cut-{k}.json';side.write_bytes(b'keep')
            with self.assertRaises(common.UserError):project.Stages(r).run('cut',k,lambda _:self.fail('render should not run'))
            self.assertEqual(side.read_bytes(),b'keep')

    def test_stage_cache_digest_and_foreign_sidecar(self):
        with tempfile.TemporaryDirectory() as d:
            r=Path(d);key='b'*20;st=project.Stages(r)
            def make(t):t.write_bytes(b'fixture');return {}
            tgt=st.run('cut',key,make)
            self.assertEqual(st.run('cut',key,lambda _:self.fail('expected cache hit')),tgt)
            meta=tgt.with_suffix('.json');value=json.loads(meta.read_text());value['data']['files']=[str(r/'unrelated.txt')]
            meta.write_text(json.dumps(value))
            with self.assertRaises(common.UserError):st.run('cut',key,make)

    def test_hook_never_touches_legacy_fixed_sidecar(self):
        with tempfile.TemporaryDirectory() as d:
            r=Path(d);src=r/'source.mp4';src.write_bytes(b'fixture');out=r/'out.mp4';old=out.with_suffix('.hook.ass');old.write_bytes(b'owned by user')
            def fake(*a,**kw):out.write_bytes(b'fixture output');return ''
            with patch.object(project,'probe',return_value={'width':320,'height':240}),patch.object(project,'render_atomic',side_effect=fake):
                project.add_hook(src,'title',out,1)
            self.assertEqual(old.read_bytes(),b'owned by user')
            self.assertFalse(list(r.glob('vep-hook-*')))

    def test_variant_key_rejected_before_any_render(self):
        with tempfile.TemporaryDirectory() as d:
            r=Path(d);tl=r/'t.json';tl.write_text('{"clips": []}')
            with patch.object(project,'render_project') as render,self.assertRaises(common.UserError):project.variants(tl,{'../../escape':'a','safe':'b'},r/'out')
            render.assert_not_called()

    def test_experiment_cannot_overwrite_protected_hook_file(self):
        with tempfile.TemporaryDirectory() as d:
            r=Path(d);tl=r/'t.json';tl.write_text('{"clips": []}')
            hooks=r/'experiment.json';hooks.write_text('{"a":"title","b":"next"}')
            with patch.object(project,'render_project') as render,self.assertRaises(common.UserError):
                project.variants(tl,{"a":"title","b":"next"},r,overwrite=True,protected_files=[hooks])
            render.assert_not_called()
            self.assertEqual(json.loads(hooks.read_text()),{"a":"title","b":"next"})

    def test_unverified_models_and_archive_not_used(self):
        with tempfile.TemporaryDirectory() as d:
            r=Path(d)
            with patch.object(models,'folder',return_value=r):
                (r/models.MODELS['matte']['file']).write_bytes(b'unverified')
                (r/models.MODELS['whisper-base']['file']).mkdir()
                self.assertIsNone(models.path('matte'));self.assertIsNone(models.path('whisper-base'))
                with patch.object(models.urllib.request,'urlretrieve') as retrieve,self.assertRaises(common.UserError):models.download('whisper-base',True)
                retrieve.assert_not_called()

    def test_model_unique_partial_and_no_clobber(self):
        with tempfile.TemporaryDirectory() as d:
            r=Path(d);model={'file':'test.onnx','sha':hashlib.sha256(b'good').hexdigest(),'url':'https://example.invalid','mb':1,'license':'fixture'}
            target=r/'test.onnx';old=r/'test.onnx.partial';old.write_bytes(b'legacy')
            def fake(url,temp):Path(temp).write_bytes(b'good');target.write_bytes(b'concurrent writer')
            with patch.dict(models.MODELS,{'test':model}),patch.object(models,'folder',return_value=r),patch.object(models.urllib.request,'urlretrieve',side_effect=fake),self.assertRaises(common.UserError):models.download('test',True)
            self.assertEqual(target.read_bytes(),b'concurrent writer');self.assertEqual(old.read_bytes(),b'legacy')

    def test_media_output_alias_rejected_before_optional_model(self):
        with tempfile.TemporaryDirectory() as d:
            src=Path(d)/'media.mp4';src.write_bytes(b'original');alias=Path(d)/'alias.mp4';os.link(src,alias)
            with patch.object(models,'_session') as session:
                with self.assertRaises(common.UserError):models.matte_video(str(src),alias)
                with self.assertRaises(common.UserError):models.depth_image(str(src),alias)
                session.assert_not_called()
            self.assertEqual(src.read_bytes(),b'original')

if __name__=='__main__':unittest.main()
