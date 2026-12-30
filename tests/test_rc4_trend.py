import json, os, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import trend, common

ENTRY = {"name":"fixture","platform":"test","observed_date":"2026-01-01","status":"hypothesis","visual_pattern":"safe"}

class TrendSafety(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.catalog=self.root/"catalog.json"

    def add(self, *extra):
        command=["trend","add","--catalog",str(self.catalog)]
        for k,v in ENTRY.items(): command.extend(["--"+k.replace("_","-"),v])
        with patch.object(sys,"argv",command+list(extra)): return trend.main()

    def test_new_and_versioned_snapshot(self):
        self.assertEqual(self.add(),0)
        original=self.catalog.read_bytes()
        with self.assertRaises(common.UserError): self.add()
        self.assertEqual(self.catalog.read_bytes(),original)
        out=self.root/"next.json"
        self.assertEqual(self.add("--out",str(out)),0)
        self.assertEqual(len(trend.load(out)["trends"]),2)
        self.assertEqual(self.catalog.read_bytes(),original)

    def test_existing_out_and_source_alias_preserved(self):
        self.add()
        data=self.catalog.read_bytes()
        out=self.root/"new.json";out.write_bytes(b"foreign")
        with self.assertRaises(common.UserError):self.add("--out",str(out))
        self.assertEqual(out.read_bytes(),b"foreign")
        with self.assertRaises(common.UserError):self.add("--out",str(self.catalog))
        self.assertEqual(self.catalog.read_bytes(),data)

    def test_concurrent_publish_never_overwrites(self):
        original=os.link
        def contender(src,dst):
            Path(dst).write_bytes(b"concurrent result")
            return original(src,dst)
        with patch.object(trend.os,"link",side_effect=contender):
            with self.assertRaises(common.UserError):self.add()
        self.assertEqual(self.catalog.read_bytes(),b"concurrent result")

    def test_hardlinked_source_rejected(self):
        self.add()
        alias=self.root/"alias.json";os.link(self.catalog,alias)
        with self.assertRaises(common.UserError):trend.load(alias)
        with self.assertRaises(common.UserError):self.add("--out",str(self.root/"new.json"))

    def test_symlink_parent_rejected(self):
        actual=self.root/"actual";actual.mkdir()
        alias=self.root/"alias"
        try:alias.symlink_to(actual,target_is_directory=True)
        except OSError:self.skipTest("symlink fixture unavailable")
        with self.assertRaises(common.UserError):trend.save_snapshot(alias/"blocked.json",{"schema":1,"trends":[]})
        self.assertFalse((actual/"blocked.json").exists())

    def test_invalid_schema_and_duplicate_keys(self):
        for data in ['{"schema":1,"schema":1,"trends":[]}', '{"schema":true,"trends":[]}', '{"schema":2,"trends":[]}', '{"schema":1,"trends":{}}']:
            self.catalog.write_text(data)
            with self.assertRaises(common.UserError):trend.load(self.catalog)

    def test_bounded_catalog_and_entry(self):
        self.catalog.write_bytes(b" "* (trend.MAX_BYTES+1))
        with self.assertRaises(common.UserError):trend.load(self.catalog)
        self.catalog.write_text(json.dumps({"schema":1,"trends":[ENTRY]*(trend.MAX_ENTRIES+1)}))
        with self.assertRaises(common.UserError):trend.load(self.catalog)
        self.assertTrue(trend.validate({**ENTRY,"name":"x"*(trend.MAX_FIELD+1)}))
        self.assertTrue(trend.validate({**ENTRY,"name":42}))
        self.assertTrue(trend.validate({**ENTRY,"source_url":"x\n"}))

    def test_invalid_rows_do_not_extend_or_list(self):
        self.catalog.write_text(json.dumps({"schema":1,"trends":[42]})); old=self.catalog.read_bytes()
        with self.assertRaises(common.UserError):self.add("--out",str(self.root/"out.json"))
        self.assertEqual(old,self.catalog.read_bytes())
        with patch.object(sys,"argv",["trend","validate","--catalog",str(self.catalog)]):
            self.assertEqual(trend.main(),2)


class OutputSafety(unittest.TestCase):
    def test_overwrite_contender_stays_untouched(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"out.txt"; p.write_bytes(b"approved original")
            with self.assertRaises(common.UserError):
                common.write_atomic(p,"candidate",overwrite=True)
            self.assertEqual(p.read_bytes(),b"approved original")

    def test_overwrite_flag_does_not_replace_new_contender(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"out.txt"
            temp=common._temporary_output(p)
            try:
                temp.write_bytes(b"candidate")
                p.write_bytes(b"newer unrelated content")
                with self.assertRaises(common.UserError):common._publish_temp(temp,p,[],True)
                self.assertEqual(p.read_bytes(),b"newer unrelated content")
            finally:
                common._cleanup_temp(temp)

    def test_unrelated_hardlink_output_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            original=Path(d)/"original"; original.write_bytes(b"keep")
            alias=Path(d)/"alias"; os.link(original,alias)
            with self.assertRaises(common.UserError): common.write_atomic(alias,"wrong",overwrite=True)
            self.assertEqual(original.read_bytes(),b"keep")

    def test_replaced_temp_is_not_deleted(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"out.txt"; temp=common._temporary_output(p)
            original=temp.with_suffix(".kept")
            temp.rename(original); temp.write_bytes(b"foreign")
            common._cleanup_temp(temp)
            self.assertEqual(temp.read_bytes(),b"foreign")
            self.assertTrue(original.exists())

if __name__=="__main__":unittest.main()
