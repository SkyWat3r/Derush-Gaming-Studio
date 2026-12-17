import json, sys, tempfile, threading, unittest
from pathlib import Path
from unittest.mock import patch
import xml.etree.ElementTree as ET
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from analyse_ia import enrichir_ia
from audit_semantique import contexte_coupes, sans_transcription, appliquer_rouge
from pipeline import courir


def seg(text,start=0,file_id=0):return dict(text=text,start=start,end=start+2,file_id=file_id)


class SemanticAudit(unittest.TestCase):
    def test_distant_ideas_without_shared_words_are_present_together(self):
        texts=[seg('La montagne abrite notre futur logement',0)]
        texts += [seg('Phrase de contexte '+('x'*420),i*3+3) for i in range(75)]
        texts += [seg('Je vais installer mon habitation sous ce sommet',300,1)]
        calls=[]
        def model(url,name,prompt,**kwargs):
            calls.append(prompt)
            if prompt.startswith('Plan sémantique global'):
                from analyse_ia import audit_batches
                windows=audit_batches(texts,max_chars=4800,max_segments=24)
                return dict(pairs=[[0,len(windows)-1]])
            if prompt.startswith('Contrôle contradictoire'):
                return dict(reviews=[dict(i=76,decision='signaler_defaut',reason='Même idée',evidence=texts[-1]['text'])])
            if texts[0]['text'] in prompt and texts[-1]['text'] in prompt:
                return dict(marks=[dict(i=76,color='ROUGE',type='repetition_idee',
                    evidence=texts[-1]['text'],related_index=0,related_evidence=texts[0]['text'],
                    certainty='possible',reason='Même projet de logement sous le relief, sans détail nouveau')])
            return dict(marks=[])
        marks=[[] for _ in texts]
        with patch('analyse_ia.generer_ollama',side_effect=model):
            enrichir_ia(texts,marks,'m','local',lambda _:None,threading.Event(),detailed=True)
        self.assertEqual(marks[-1][0]['couleur'],'ROUGE')
        self.assertEqual(marks[-1][0]['apparentement'],0)
        self.assertTrue(marks[-1][0]['audit_red'])
        for s in texts:self.assertTrue(any(s['text'] in p for p in calls))
        self.assertTrue(any(texts[0]['text'] in p and texts[-1]['text'] in p for p in calls))

    def test_semantic_repeat_requires_both_real_quotes_and_all_ai_colors_become_red(self):
        texts=[seg('On choisit cette montagne pour notre maison'),seg('Cette colline sera notre lieu de vie',4)]
        response=dict(marks=[
            dict(i=1,color='ROUGE',type='repetition_idee',related_index=0,evidence=texts[1]['text'],related_evidence='une citation inventée'),
            dict(i=0,color='VERT',evidence=texts[0]['text'],certainty='possible',reason='à revoir')])
        marks=[[],[]]
        with patch('analyse_ia.generer_ollama',return_value=response):
            enrichir_ia(texts,marks,'m','local',lambda _:None,threading.Event(),detailed=True)
        self.assertFalse(marks[1]);self.assertEqual(marks[0][0]['couleur'],'ROUGE')

    def test_empty_clip_check_uses_interval_overlap_not_partial_gaps(self):
        infos=[dict(path='source.mp4',duration=20)]
        kept=[dict(file_id=0,start=1,end=4),dict(file_id=0,start=5,end=7),dict(file_id=0,start=10,end=12)]
        texts=[seg('Une phrase chevauche le premier clip',3.5),seg('Une phrase déjà coupée',8)]
        texts[0]['end']=4.5
        context=contexte_coupes(kept,kept,[],texts,infos)
        empty=sans_transcription(context)
        self.assertEqual([a['start'] for a in empty],[5,10])
        self.assertEqual([(a['start'],a['end']) for a in context['removed']],[(0,1),(4,5),(7,10),(12,20)])
        self.assertTrue(all(a['audit_red'] and a['couleur']=='ROUGE' for a in empty))

    def test_all_editorial_defects_and_possible_ai_suggestions_are_red(self):
        annotations=[dict(couleur='BLEU',origine='regles',certainty='possible'),
                     dict(couleur='ORANGE',origine='regles'),dict(couleur='VERT',origine='ollama'),
                     dict(couleur='VIOLET',origine='regles')]
        appliquer_rouge(annotations)
        self.assertEqual([a['couleur'] for a in annotations],['ROUGE','ROUGE','ROUGE','VIOLET'])
        self.assertEqual(annotations[0]['categorie_origine'],'BLEU')

    def test_pipeline_sends_cuts_and_colors_empty_and_uncertain_clips_av_in_sync(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);src=root/'fake.mp4';src.write_bytes(b'unchanged')
            meta=dict(path=str(src),duration=10,fps=30,width=64,height=64,channels=2,audio_count=3)
            texts=[dict(start=1,end=2,text='La première tentative est inachevée')]
            captured=[]
            def audit(segments,marks,*args,**kwargs):
                captured.append(kwargs['cut_context'])
                marks[0].append(dict(couleur='ORANGE',raison='Aparté possible',origine='ollama',certainty='possible'))
                return 'audit'
            with patch('pipeline.inspecter_video',return_value=meta),patch('pipeline.analyse_son_locale',return_value=[(0,3),(5,7)]),patch('pipeline.transcrire',return_value=texts),patch('analyse_ia.lire_modeles',return_value=['test']),patch('pipeline.enrichir_ia',side_effect=audit):
                result=courir([src],'',root/'out',method='local',ollama='test',high_recall=True,log=lambda _:None)
            tree=ET.parse(result['xml'])
            self.assertEqual(result['final'],5)
            self.assertEqual(result['empty_transcript_clips'],1)
            self.assertEqual(result['categories'],{'ROUGE':2})
            for track in tree.findall('.//sequence/media/video/track')+tree.findall('.//sequence/media/audio/track'):
                self.assertEqual([c.findtext('labels/label2') for c in track.findall('clipitem')],['Iris','Rose','Iris','Rose'])
                self.assertEqual(sum(int(c.findtext('out'))-int(c.findtext('in')) for c in track.findall('clipitem')),150)
            self.assertEqual(len(captured[0]['kept']),2)
            self.assertTrue(captured[0]['removed'])
            self.assertTrue((root/'out'/'audit_entrees_ia.json').exists())
            self.assertEqual(src.read_bytes(),b'unchanged')
            self.assertEqual(len((root/'out'/'propositions_de_coupes.csv').read_text(encoding='utf-8-sig').splitlines()),3)

    def test_removed_text_is_context_only_and_failed_read_reports_partial(self):
        texts=[seg('Une phrase déjà retirée du montage')]
        context=dict(kept=[],removed=[dict(file_id=0,start=0,end=2)])
        marks=[[]]
        with patch('analyse_ia.generer_ollama',return_value=dict(marks=[dict(i=0,evidence=texts[0]['text'],certainty='clear')])):
            enrichir_ia(texts,marks,'m','local',lambda _:None,threading.Event(),cut_context=context)
        self.assertEqual(marks,[[]])
        stop=threading.Event()
        with patch('analyse_ia.generer_ollama',side_effect=ConnectionError('offline')):
            enrichir_ia(texts,marks,'m','local',lambda _:None,stop)
        self.assertTrue(stop.ai_failed)

    def test_source_heads_tails_and_rush_without_text_are_sent_to_ollama(self):
        texts=[seg('Une phrase au milieu du premier rush',10)]
        infos=[dict(path='rush1.mp4',duration=30),dict(path='rush2.mp4',duration=20)]
        ranges=[dict(file_id=0,start=0,end=1),dict(file_id=0,start=10,end=12),
                dict(file_id=0,start=25,end=26),dict(file_id=1,start=4,end=6)]
        context=contexte_coupes(ranges,ranges,[],texts,infos)
        with patch('analyse_ia.generer_ollama',return_value=dict(marks=[])) as model:
            enrichir_ia(texts,[[]],'m','local',lambda _:None,threading.Event(),cut_context=context)
        prompt=model.call_args.args[2]
        sent=json.loads(prompt.split('COUPES SOURCE (kept = conservé, removed = déjà retiré) :\n',1)[1])
        self.assertEqual(sent['kept'],context['kept'])
        self.assertEqual(sent['removed'],context['removed'])

    def test_an_earlier_attempt_can_reference_the_later_complete_take(self):
        texts=[seg('Donc on va peut-être'),seg('Donc je vais arrêter pour aujourd’hui',4)]
        marks=[[],[]]
        response=dict(marks=[dict(i=0,type='reprise_incomplete',evidence=texts[0]['text'],
                                 related_index=1,related_evidence=texts[1]['text'],certainty='possible')])
        with patch('analyse_ia.generer_ollama',return_value=response):
            enrichir_ia(texts,marks,'m','local',lambda _:None,threading.Event(),detailed=True)
        self.assertEqual(marks[0][0]['apparentement'],1)
        self.assertFalse(marks[1])

    def test_truncated_response_is_retried_and_completed_comparison_is_cached(self):
        texts=[seg('Donc on va peut-être')]
        with tempfile.TemporaryDirectory() as td:
            with patch('analyse_ia.generer_ollama',side_effect=[ValueError('réponse tronquée'),dict(marks=[])]) as model:
                stop=threading.Event()
                enrichir_ia(texts,[[]],'m','local',lambda _:None,stop,cache_dir=td)
                self.assertEqual([c.kwargs['nombre'] for c in model.call_args_list],[2400,3200])
                self.assertFalse(getattr(stop,'ai_failed',False))
            with patch('analyse_ia.generer_ollama',side_effect=AssertionError('cache expected')):
                enrichir_ia(texts,[[]],'m','local',lambda _:None,threading.Event(),cache_dir=td)
            with patch('analyse_ia.generer_ollama',return_value=dict(marks=[])) as model:
                enrichir_ia(texts,[[]],'m','local',lambda _:None,threading.Event(),cache_dir=td,force=True)
                model.assert_called_once()

    def test_fixed_plan_covers_all_text_and_still_compares_routed_distant_ideas(self):
        import re
        texts=[seg(f'Une phrase complète numéro {i}',i*3) for i in range(41)]
        successful=[]
        def model(url,name,prompt,**kwargs):
            if prompt.startswith('Plan sémantique global'):return dict(pairs=[[0,1]])
            indices=[int(x) for x in re.findall(r'(?m)^(\d+) \| RUSH',prompt)]
            successful.append(set(indices));return dict(marks=[])
        stop=threading.Event()
        with patch('analyse_ia.generer_ollama',side_effect=model):
            enrichir_ia(texts,[[] for _ in texts],'m','local',lambda _:None,stop)
        self.assertFalse(getattr(stop,'ai_failed',False))
        self.assertEqual(set().union(*successful),set(range(41)))
        self.assertTrue(any(0 in indices and 40 in indices for indices in successful))

    def test_transport_rejects_incomplete_json_but_accepts_closed_json_with_padding(self):
        import io
        from analyse_ia import generer_ollama
        for raw,expected in [('{"marks": [',False),('{"marks": []}\n   ',True)]:
            response=io.BytesIO(json.dumps(dict(response=raw,done_reason='length')).encode())
            with patch('urllib.request.urlopen',return_value=response):
                if expected:self.assertEqual(generer_ollama('http://local','m','audit'),dict(marks=[]))
                else:
                    with self.assertRaisesRegex(ValueError,'tronquée'):generer_ollama('http://local','m','audit')


if __name__=='__main__':unittest.main()
