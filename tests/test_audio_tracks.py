import sys,tempfile,threading,unittest,wave
from pathlib import Path
from unittest.mock import patch
import xml.etree.ElementTree as ET
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from audio_tracks import extract_tracks,route_audio,pause_cuts,speech_ranges
from premiere_xml import export_xml
from pipeline import inspecter_video

class AudioTracks(unittest.TestCase):
    def test_pause_cut_is_independent_of_ollama_and_protective_flags(self):
        from pipeline import courir
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);p=root/'fake.mp4';p.write_bytes(b'fake')
            meta=dict(path=str(p),duration=10,fps=30,width=64,height=64,channels=2,audio_count=1)
            with patch('pipeline.inspecter_video',return_value=meta),patch('pipeline.analyse_son_locale',return_value=[(0,10)]),patch('audio_tracks.extract_tracks',return_value=[dict(path=str(root/'mic.wav'))]),patch('audio_tracks.speech_ranges',return_value=[(0,2),(4,10)]):
                r=courir([p],'',root/'out',method='local',analyze=False,protective=True,cautious=True,remove_nonspeech=True,pause_min=1.5,colors=False,log=lambda _:None)
            self.assertTrue(r['audit_only']);self.assertEqual(r['extra'],0)
            self.assertAlmostEqual(r['speech_removed'],1.7,delta=1/30)
            self.assertAlmostEqual(r['final'],8.3,delta=1/30)
            self.assertFalse((root/'out/02_derush_avec_contexte.xml').exists())

    def test_pauses_respect_threshold_and_preserve_word_edges(self):
        self.assertEqual(pause_cuts([(0,1),(3,4)],4,1.5,.15),[(1.15,2.85)])
        self.assertEqual(pause_cuts([(0,1),(2,4)],4,1.5,.15),[])
        self.assertEqual(pause_cuts([(2,4)],6,1.5,.15),[(0,1.85),(4.15,6)])
        self.assertEqual(pause_cuts([(0,2),(1,4)],4),[])

    def test_no_speech_fails_instead_of_removing_entire_video(self):
        import numpy as np
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/'mic.wav';p.write_bytes(b'placeholder')
            with patch('faster_whisper.audio.decode_audio',return_value=np.zeros(16000,dtype=np.float32)),patch('faster_whisper.vad.get_speech_timestamps',return_value=[]):
                with self.assertRaisesRegex(ValueError,'Aucune parole'):speech_ranges(p,td,lambda _:None,threading.Event())

    def test_distinct_streams_survive_extraction_and_xml_routing(self):
        import av,numpy as np
        from fractions import Fraction
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);src=root/'voice-empty-game.mp4'
            with av.open(str(src),'w') as c:
                v=c.add_stream('mpeg4',rate=30);v.width=64;v.height=64;v.pix_fmt='yuv420p'
                audios=[c.add_stream('aac',rate=48000) for _ in range(3)]
                for a in audios:a.layout='stereo'
                for i in range(60):
                    f=av.VideoFrame.from_ndarray(np.zeros((64,64,3),dtype=np.uint8),format='rgb24')
                    for p in v.encode(f):c.mux(p)
                for p in v.encode():c.mux(p)
                for a,freq,gain in zip(audios,[440,0,880],[.3,0,.1]):
                    samples=(gain*np.sin(2*np.pi*freq*np.arange(96000)/48000)).astype(np.float32)
                    f=av.AudioFrame.from_ndarray(np.stack([samples,samples]),format='fltp',layout='stereo');f.sample_rate=48000;f.pts=0;f.time_base=Fraction(1,48000)
                    for p in a.encode(f):c.mux(p)
                    for p in a.encode():c.mux(p)
            stop=threading.Event();tracks=extract_tracks(src,root/'audio',2,lambda _:None,stop)
            self.assertEqual(len(tracks),3)
            peaks=[]
            for track in tracks:
                with wave.open(track['path'],'rb') as w:
                    self.assertEqual(w.getnchannels(),2);self.assertEqual(w.getnframes(),96000)
                    samples=np.frombuffer(w.readframes(w.getnframes()),dtype='<i2').reshape(-1,2)[:,0]
                    peaks.append(float(np.max(np.abs(samples.astype(np.float64)))))
                    if np.max(np.abs(samples))>100:
                        dominant=np.argmax(np.abs(np.fft.rfft(samples[4800:52800])));
                        self.assertAlmostEqual(dominant,440 if track['track']==1 else 880,delta=2)
            self.assertGreater(peaks[0],peaks[2]);self.assertEqual(peaks[1],0)
            with patch('av.open',side_effect=AssertionError('must use cache')):
                self.assertEqual(tracks,extract_tracks(src,root/'audio',2,lambda _:None,stop))
            with patch('av.open',wraps=av.open) as decoder:
                self.assertEqual(tracks,extract_tracks(src,root/'audio',2,lambda _:None,stop,force=True))
                self.assertGreater(decoder.call_count,0)
            meta=inspecter_video(src);base=root/'base.xml';dest=root/'routed.xml'
            export_xml(base,[meta],[dict(file_id=0,start=0,end=.5),dict(file_id=0,start=1,end=1.5)],[])
            route_audio(base,dest,[meta],[tracks]);tree=ET.parse(dest)
            audio=tree.findall('.//sequence/media/audio/track');self.assertEqual(len(audio),6)
            self.assertEqual(tree.find('.//sequence').get('explodedTracks'),'true')
            self.assertEqual(tree.findtext('.//sequence/media/audio/format/samplecharacteristics/samplerate'),'48000')
            self.assertEqual(tree.findtext('.//sequence/media/audio/numOutputChannels'),'2')
            paths=[]
            definitions={f.get('id'):f.findtext('pathurl') for f in tree.findall('.//file') if f.find('pathurl') is not None}
            for ti,tr in enumerate(audio):
                self.assertEqual(len(tr.findall('clipitem')),2)
                first=tr.find('clipitem');self.assertEqual(first.findtext('sourcetrack/trackindex'),str(ti%2+1))
                self.assertEqual(first.get('premiereChannelType'),'stereo')
                self.assertEqual(tr.get('totalExplodedTrackCount'),'2')
                self.assertEqual(tr.get('currentExplodedTrackIndex'),str(ti%2))
                self.assertEqual(tr.findtext('enabled'),'TRUE')
                for c in tr.findall('clipitem'):
                    self.assertEqual(c.findtext('duration'),'60')
                    self.assertIsNotNone(c.find('rate'))
                paths.append(definitions[first.find('file').get('id')])
            self.assertEqual(len(set(paths)),3)
            self.assertEqual(paths[0],paths[1]);self.assertEqual(paths[2],paths[3]);self.assertEqual(paths[4],paths[5])
            self.assertEqual([c.findtext('start') for c in audio[0].findall('clipitem')],['0','15'])
            ids={c.get('id'):c for c in tree.findall('.//clipitem')}
            for clip in ids.values():
                for link in clip.findall('link'):
                    other=ids[link.findtext('linkclipref')]
                    for key in ('start','end','in','out'):self.assertEqual(clip.findtext(key),other.findtext(key))
            # Compare the actual importer-specific stereo layout to an XML
            # generated by the installed Auto-Editor, rather than our own assumptions.
            exe=Path(__file__).resolve().parents[1]/'autoeditor.exe'
            if exe.exists():
                import subprocess
                reference=root/'reference.xml'
                subprocess.run([str(exe),tracks[0]['path'],'--edit','audio:threshold=0.01','--export','premiere','--output',str(reference),'--no-cache'],check=True,capture_output=True)
                official=ET.parse(reference)
                self.assertEqual(tree.getroot().get('version'),official.getroot().get('version'))
                refseq=official.find('.//sequence')
                self.assertEqual(tree.find('.//sequence').get('explodedTracks'),refseq.get('explodedTracks'))
                reftracks=refseq.findall('./media/audio/track')
                self.assertEqual(len(reftracks),2)
                for ours,ref in zip(audio[:2],reftracks):
                    self.assertEqual(ours.attrib,ref.attrib)
                    self.assertEqual(ours.find('clipitem').get('premiereChannelType'),ref.find('clipitem').get('premiereChannelType'))
                    self.assertEqual(ours.findtext('clipitem/sourcetrack/trackindex'),ref.findtext('clipitem/sourcetrack/trackindex'))

if __name__=='__main__':unittest.main()
