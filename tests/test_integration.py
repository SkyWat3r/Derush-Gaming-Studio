import sys
import tempfile
import threading
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from pipeline import courir

class Integration(unittest.TestCase):
    def test_two_rushes_with_local_ai_and_xml(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)
            files=[p/'1.mp4',p/'2.mp4']
            for f in files:f.write_bytes(b'fake-file-for-testing')
            def meta(f):
                return {'path':str(f.resolve()),'duration':20,'fps':30.,'width':1920,'height':1080,
                        'channels':2,'audio_count':1}
            def trans(f,cache,mod,wm,log,stop,force=False):
                if f.name=='1.mp4':return [{'start':2,'end':4,'text':'Les gars regardez ça !'}]
                return [{'start':6,'end':9,'text':'Je vais refaire cette scène parce que je me suis trompé.'}]
            with patch('pipeline.inspecter_video',side_effect=meta),\
                 patch('pipeline.analyse_son_locale',return_value=[(0,10)]),\
                 patch('pipeline.transcrire',side_effect=trans),\
                 patch('analyse_ia.lire_modeles',return_value=['qwen2.5:3b']),\
                 patch('analyse_ia.generer_ollama',return_value={'marks':[{'i':1,'color':'ORANGE','reason':'contexte incertain','evidence':'Je vais refaire cette scène','type':'meta_narration'}],
                                                              'memory':'Suite au rush précédent.'}),\
                 patch.dict(sys.modules,{'faster_whisper':SimpleNamespace(WhisperModel=lambda *a,**k:object())}):
                res=courir(files,'',p/'out',threshold=.07,margin=.15,ollama='qwen2.5:3b',method='local',
                           protective=True,markers=True,log=lambda _:None,stop=threading.Event())
            self.assertEqual(res['marqueurs'],3)
            self.assertTrue(Path(res['strict_xml']).exists())
            self.assertEqual([f.name for f in (p/'out').glob('*.xml')],['DERUSH_FINAL.xml'])
            root=ET.parse(res['xml']).getroot()
            self.assertGreaterEqual(len(root.findall('.//media/video/track/clipitem')),2)
            self.assertGreaterEqual(len(root.findall('.//sequence/marker')),2)
            self.assertEqual((p/'out'/'memoire_narrative.txt').read_text(encoding='utf-8'), 'Suite au rush précédent.')
            self.assertEqual(res['mode'],'strict + audit')
            self.assertEqual(res['extra'],0)
            self.assertEqual(res['strict'],res['final'])

if __name__=='__main__':unittest.main()
