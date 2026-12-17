import json,sys,tempfile,threading,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from analyse_ia import transcrire
from strict_engine import official
from pipeline import courir
from audio_tracks import speech_ranges

class Regenerate(unittest.TestCase):
    def test_old_audit_cache_cannot_erase_new_local_rules(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);src=root/'rush.mp4';src.write_bytes(b'source')
            meta=dict(path=str(src),duration=10,fps=30,width=64,height=64,channels=1,audio_count=1)
            segs=[dict(start=1,end=2,text='Donc on va peut-être'),dict(start=3,end=4,text='Donc je vais peut-être'),dict(start=5,end=6,text="Donc je vais arrêter pour aujourd'hui")]
            def old_audit(segments,marks,*args,**kwargs):
                for group in marks:group.clear()
                return 'ancienne analyse sans ces reprises'
            with patch('pipeline.inspecter_video',return_value=meta),patch('pipeline.analyse_son_locale',return_value=[(0,10)]),patch('pipeline.transcrire',return_value=segs),patch('analyse_ia.lire_modeles',return_value=['test']),patch('pipeline.enrichir_ia',side_effect=old_audit) as ai:
                first=courir([src],'',root,method='local',ollama='test',log=lambda _:None)
                second=courir([src],'',root,method='local',ollama='test',log=lambda _:None)
            self.assertEqual(first['marqueurs'],0)
            self.assertEqual(second['marqueurs'],2)
            self.assertEqual(ai.call_count,1)

    def test_force_transcription_replaces_cache_but_normal_run_reuses_it(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td);src=p/'rush.mp4';src.write_bytes(b'source')
            cache=p/'transcription.json';cache.write_text(json.dumps([dict(start=0,end=1,text='ancien')]),encoding='utf-8')
            model=Mock();model.transcribe.return_value=([SimpleNamespace(start=0,end=1,text='nouveau')],None)
            args=(src,cache,'small',model,lambda _:None,threading.Event())
            self.assertEqual(transcrire(*args)[0]['text'],'ancien');model.transcribe.assert_not_called()
            self.assertEqual(transcrire(*args,force=True)[0]['text'],'nouveau');model.transcribe.assert_called_once()
            self.assertEqual(json.loads(cache.read_text(encoding='utf-8'))[0]['text'],'nouveau')
            self.assertEqual(src.read_bytes(),b'source')

    def test_force_autoeditor_skips_app_and_autoeditor_caches(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);src=root/'rush.mp4';src.write_bytes(b'source');exe=root/'autoeditor.exe';exe.write_bytes(b'exe')
            def run(args,*unused):Path(args[args.index('--output')+1]).write_text('<xmeml/>',encoding='utf-8')
            with patch('strict_engine.run_process',side_effect=run) as process:
                args=([src],exe,root,.07,.15,lambda _:None,threading.Event())
                first=official(*args);official(*args);self.assertEqual(process.call_count,1)
                self.assertEqual(official(*args,force=True),first);self.assertEqual(process.call_count,2)
                self.assertIn('--no-cache',process.call_args.args[0])

    def test_force_reruns_ollama_and_passes_flag_to_whisper(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);src=root/'rush.mp4';src.write_bytes(b'source')
            meta=dict(path=str(src),duration=5,fps=30,width=64,height=64,channels=1,audio_count=1)
            segs=[dict(start=1,end=2,text='Une phrase ordinaire')]
            unrelated=root/'notes_perso.txt';unrelated.write_text('notes',encoding='utf-8')
            with patch('pipeline.inspecter_video',return_value=meta),patch('pipeline.analyse_son_locale',return_value=[(0,5)]),patch('pipeline.transcrire',return_value=segs) as whisper,patch('analyse_ia.lire_modeles',return_value=['test']),patch('pipeline.enrichir_ia',side_effect=['premier audit','nouvel audit']) as ai:
                args=([src],'',root)
                courir(*args,method='local',ollama='test',log=lambda _:None)
                courir(*args,method='local',ollama='test',log=lambda _:None)
                self.assertEqual(ai.call_count,1)
                result=courir(*args,method='local',ollama='test',force_recompute=True,log=lambda _:None)
                self.assertEqual(ai.call_count,2);self.assertTrue(whisper.call_args.kwargs['force'])
                self.assertTrue(result['force_recompute'])
            self.assertEqual((root/'memoire_narrative.txt').read_text(encoding='utf-8'),'nouvel audit')
            self.assertEqual(unrelated.read_text(encoding='utf-8'),'notes');self.assertEqual(src.read_bytes(),b'source')

    def test_force_speech_detection_bypasses_existing_cache(self):
        import numpy as np
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);wav=root/'mic.wav';wav.write_bytes(b'fake')
            with patch('faster_whisper.audio.decode_audio',return_value=np.zeros(48000,dtype=np.float32)) as decode,patch('faster_whisper.vad.get_speech_timestamps',side_effect=[[dict(start=0,end=16000)],[dict(start=16000,end=32000)]]) as vad:
                args=(wav,root,lambda _:None,threading.Event())
                self.assertEqual(speech_ranges(*args),[(0,1)])
                self.assertEqual(speech_ranges(*args),[[0,1]])
                self.assertEqual(vad.call_count,1)
                self.assertEqual(speech_ranges(*args,force=True),[(1,2)])
                self.assertEqual(vad.call_count,2);self.assertEqual(decode.call_count,2)

if __name__=='__main__':unittest.main()
