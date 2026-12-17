import json, os, sys, tempfile, threading, unittest
from pathlib import Path
from fractions import Fraction
from unittest.mock import patch
import xml.etree.ElementTree as ET
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from pipeline import courir, parser_v1, inspecter_video
from strict_engine import official,read_timeline,annotate_official,run_process
from analyse_ia import retrouver,enrichir_ia

ROOT=Path(__file__).resolve().parents[1]
EXE=ROOT/'autoeditor.exe' if (ROOT/'autoeditor.exe').exists() else ROOT.parent/'autoeditor.exe'

def spans(path):
    return [tuple(int(c.findtext(k)) for k in ('in','out')) for c in ET.parse(path).findall('.//sequence/media/video/track/clipitem')]

def union(ranges):
    result=[]
    for a,b in ranges:
        if result and result[-1][1]==a:result[-1]=(result[-1][0],b)
        else:result.append((a,b))
    return result

class V2(unittest.TestCase):
    def test_cancel_silent_subprocess(self):
        import time
        stop=threading.Event();timer=threading.Timer(.3,stop.set);timer.start();start=time.monotonic()
        with self.assertRaises(InterruptedError):
            run_process([sys.executable,'-c','import time; time.sleep(30)'],lambda _:None,stop)
        timer.join();self.assertLess(time.monotonic()-start,3)

    def test_no_short_gap_fusion(self):
        self.assertEqual(parser_v1(dict(version='1',timebase='60/1',chunks=[[0,60,1],[60,61,99999],[61,120,1]])),[(0,1),(61/60,2)])

    def test_retrieval_distant(self):
        seg=[dict(text='On cherche une base sous la montagne')]+[dict(text='Je marche tranquillement dans ce village') for _ in range(250)]+[dict(text="La base sous la montagne dont je parlais")]
        self.assertIn(0,retrouver(seg,251,252))

    def test_reject_unverified_reference(self):
        s=[dict(text='Oh regardez',file_id=0,start=0,end=1)]
        marks=[[]]
        with patch('analyse_ia.generer_ollama',return_value=dict(marks=[dict(i=0,color='CYAN',related_index=900,reason='inventé')])):
            enrichir_ia(s,marks,'m','http://127.0.0.1',lambda _:None,threading.Event())
        self.assertEqual(marks,[[]])

    @unittest.skipUnless(EXE.exists(),'Auto-Editor absent')
    def test_official_real_source(self):
        cfg=json.loads((ROOT/'config_local.json').read_text(encoding='utf-8')) if (ROOT/'config_local.json').exists() else {}
        src=Path(os.environ.get('DERUSH_TEST_VIDEO',next(iter(cfg.get('rushes',[])),'')))
        if not src.is_file():self.skipTest('MP4 réel absent')
        with tempfile.TemporaryDirectory() as td:
            # Independent official CLI invocation, no app cache.
            import subprocess
            expected=Path(td)/'official.xml'
            subprocess.run([str(EXE),str(src),'--edit','audio:threshold=0.07','--margin','0.15s','--export','premiere','--output',str(expected)],check=True,capture_output=True)
            res=courir([src],EXE,Path(td)/'app',analyze=False,colors=False,log=lambda _:None)
            self.assertEqual(spans(expected),spans(res['xml']))
            self.assertEqual(expected.read_bytes(),Path(res['xml']).read_bytes())
            self.assertEqual(res['extra'],0)
            infos=[inspecter_video(src)]
            annotated=Path(td)/'annotated.xml'
            _,rr,_,_=read_timeline(expected,infos)
            a=rr[0]['start'];b=rr[0]['end']
            annotate_official(expected,annotated,infos,[dict(file_id=0,start=a+.1,end=b-.1,couleur='VERT')],True,False)
            self.assertEqual(union(spans(expected)),union(spans(annotated)))
            tree=ET.parse(annotated);ids={e.get('id') for e in tree.findall('.//clipitem')}
            self.assertTrue(all(x.text in ids for x in tree.findall('.//linkclipref')))
            self.assertFalse(tree.findall('.//marker'))
            self.assertEqual(len(tree.findall('.//sequence/media/audio/track')),len(ET.parse(expected).findall('.//sequence/media/audio/track')))

    @unittest.skipUnless(EXE.exists(),'Auto-Editor absent')
    def test_generated_rates_and_multirush(self):
        import av,numpy as np
        with tempfile.TemporaryDirectory() as td:
            files=[]
            for rate in (Fraction(25),Fraction(30),Fraction(30000,1001),Fraction(60)):
                p=Path(td)/f'rush espace é {rate.numerator}.mp4';files.append(p)
                with av.open(str(p),'w') as out:
                    video=out.add_stream('mpeg4',rate=rate);video.width=64;video.height=64;video.pix_fmt='yuv420p'
                    audio=out.add_stream('aac',rate=48000);audio.layout='mono'
                    for i in range(round(float(rate)*3)):
                        f=av.VideoFrame.from_ndarray(np.zeros((64,64,3),dtype=np.uint8),format='rgb24')
                        for pkt in video.encode(f):out.mux(pkt)
                    for pkt in video.encode():out.mux(pkt)
                    samples=np.zeros((1,144000),dtype=np.float32);samples[:,24000:48000]=.5; samples[:,96000:120000]=.5
                    f=av.AudioFrame.from_ndarray(samples,format='flt',layout='mono');f.sample_rate=48000
                    for pkt in audio.encode(f):out.mux(pkt)
                    for pkt in audio.encode():out.mux(pkt)
                result=courir([p],EXE,Path(td)/str(rate.numerator),analyze=False,colors=False,log=lambda _:None)
                ref=official([p],EXE,Path(td),.07,.15,lambda _:None,threading.Event())
                self.assertEqual(spans(ref),spans(result['xml']))
            result=courir(files,EXE,Path(td)/'multi',analyze=False,colors=False,log=lambda _:None)
            tree,clips,fps,duration=read_timeline(result['xml'],[inspecter_video(p) for p in files])
            self.assertEqual(set(c['file_id'] for c in clips),set(range(4)))
            for fi,p in enumerate(files):
                ref=official([p],EXE,Path(td),.07,.15,lambda _:None,threading.Event())
                _,expected,_,_=read_timeline(ref,[inspecter_video(p)])
                self.assertEqual([(c['start'],c['end']) for c in clips if c['file_id']==fi],[(c['start'],c['end']) for c in expected])

    def test_ollama_unavailable_still_exports_strict(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/'fake.mp4';p.write_bytes(b'fake')
            meta=dict(path=str(p),duration=10,fps=30,width=64,height=64,channels=1,audio_count=1)
            with patch('pipeline.inspecter_video',return_value=meta),patch('pipeline.analyse_son_locale',return_value=[(1,2)]),patch('pipeline.transcrire',return_value=[]),patch('analyse_ia.lire_modeles',side_effect=ConnectionError('offline')):
                res=courir([p],'',Path(td)/'out',method='local',log=lambda _:None)
                self.assertEqual(res['extra'],0)
                self.assertEqual(res['ai_status'],'indisponible')
                self.assertTrue(Path(res['strict_xml']).exists())

if __name__=='__main__':unittest.main()
