import sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from result_files import publish_xml,archive_legacy_xml,LEGACY_XMLS

class ResultFiles(unittest.TestCase):
    def test_single_final_and_legacy_migration_preserve_files(self):
        with tempfile.TemporaryDirectory() as td:
            out=Path(td)
            for name in LEGACY_XMLS:(out/name).write_text('<xmeml/>',encoding='utf-8')
            src=out/LEGACY_XMLS[-1]
            final=publish_xml(src,out);moves=archive_legacy_xml(out)
            self.assertEqual([p.name for p in out.glob('*.xml')],['DERUSH_FINAL.xml'])
            self.assertEqual(len(moves),len(LEGACY_XMLS))
            self.assertEqual(final.read_text(encoding='utf-8'),'<xmeml/>')
            custom=out/'montage_personnel.xml';custom.write_text('personal',encoding='utf-8')
            old=out/LEGACY_XMLS[0];old.write_text('new legacy',encoding='utf-8')
            mapping=archive_legacy_xml(out)
            self.assertEqual(Path(mapping[str(old)]).read_text(encoding='utf-8'),'new legacy')
            self.assertTrue(custom.exists())

    def test_publish_failure_keeps_previous_final(self):
        with tempfile.TemporaryDirectory() as td:
            out=Path(td);final=out/'DERUSH_FINAL.xml';final.write_text('previous',encoding='utf-8')
            src=out/'stage';src.write_text('new',encoding='utf-8')
            with patch('result_files.shutil.copy2',side_effect=OSError('disk error')):
                with self.assertRaises(OSError):publish_xml(src,out)
            self.assertEqual(final.read_text(encoding='utf-8'),'previous')

if __name__=='__main__':unittest.main()
