import sys,json,tempfile,threading,unittest
from pathlib import Path
from unittest.mock import patch
import xml.etree.ElementTree as ET
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from analyse_ia import audit_batches,enrichir_ia
from structure_ia import timeline_transcript,generate_structure,add_navigation_markers
from premiere_xml import export_xml
from strict_engine import annotate_official

class Structure(unittest.TestCase):
    def test_large_montage_has_at_most_five_parts_even_if_model_oversegments(self):
        import re
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);meta=dict(path=str(root/'rush.mp4'),duration=600,fps=30,width=64,height=64,channels=1,audio_count=1)
            src=root/'base.xml';export_xml(src,[meta],[dict(file_id=0,start=0,end=600)],[])
            seq=[dict(file_id=0,start=i*15,end=i*15+10,text=f'Maintenant on va examiner le petit sujet numéro {i}') for i in range(40)]
            def model(url,name,prompt,**kwargs):
                if prompt.startswith('Relecture globale'):
                    group=json.loads(prompt.split('\n',1)[1])
                    return dict(keep=[c['i'] for c in group])
                indices=[int(i) for i in re.findall(r'(?m)^(\d+) \| timeline',prompt)]
                return dict(chapters=[dict(i=i,title='',certainty='possible') for i in indices])
            with patch('structure_ia.generer_ollama',side_effect=model):
                result=generate_structure(src,[meta],seq,'m','local',root,lambda _:None,threading.Event())
            self.assertLessEqual(len(result['chapters']),5)
            self.assertEqual(result['chapters'][0]['i'],0)
            self.assertEqual(result['status'],'partielle')
            self.assertTrue(all(c['i'] in range(40) for c in result['chapters']))

    def test_explicit_transition_is_only_a_candidate_for_global_selection(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);meta,src,segs=self.fixture(root)
            with patch('structure_ia.generer_ollama',side_effect=[dict(chapters=[]),dict(keep=[0,2])]):
                result=generate_structure(src,[meta],segs,'m','local',root,lambda _:None,threading.Event())
            self.assertEqual([c['i'] for c in result['chapters']],[0,2])
            self.assertEqual(result['chapters'][1]['origin'],'regles')
            self.assertEqual(result['chapters'][1]['certainty'],'possible')
            with patch('structure_ia.generer_ollama',side_effect=[dict(chapters=[]),dict(keep=[0])]):
                result=generate_structure(src,[meta],segs,'m','local',root,lambda _:None,threading.Event(),force=True)
            self.assertEqual([c['i'] for c in result['chapters']],[0])

    def test_pipeline_publishes_chapters_and_suggestions_without_altering_cuts(self):
        from pipeline import courir
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);src=root/'fake.mp4';src.write_bytes(b'fake')
            meta=dict(path=str(src),duration=5,fps=30,width=64,height=64,channels=1,audio_count=1)
            segs=[dict(start=.5,end=1,text='On va voir la suite de cette aventure'),dict(start=3,end=4,text='Passons maintenant à autre chose')]
            def audit(segments,marks,*args,**kwargs):
                marks[0].append(dict(couleur='ORANGE',raison='aparté possible',origine='ollama',certainty='possible',preuve='voir la suite'))
                return 'mémoire'
            with patch('pipeline.inspecter_video',return_value=meta),patch('pipeline.analyse_son_locale',return_value=[(0,2),(3,5)]),patch('pipeline.transcrire',return_value=segs),patch('analyse_ia.lire_modeles',return_value=['test']),patch('pipeline.enrichir_ia',side_effect=audit),patch('structure_ia.generer_ollama',side_effect=[dict(chapters=[]),dict(keep=[0,1])]):
                result=courir([src],'',root/'out',method='local',ollama='test',high_recall=True,chapters=True,markers=False,log=lambda _:None)
            tree=ET.parse(result['xml'])
            self.assertEqual(result['strict'],result['final'])
            self.assertEqual(result['review_suggestions'],1)
            self.assertEqual(result['chapter_count'],2)
            self.assertEqual([p.name for p in (root/'out').glob('*.xml')],['DERUSH_FINAL.xml'])
            markers=tree.findall('.//sequence/marker')
            self.assertEqual(len(markers),3)
            self.assertEqual(sum(m.findtext('name').startswith('[À VÉRIFIER]') for m in markers),1)
            clips=tree.findall('.//sequence/media/video/track/clipitem')
            self.assertEqual([c.findtext('labels/label2') for c in clips],['Iris','Rose','Iris','Iris'])
            self.assertEqual([(c.findtext('in'),c.findtext('out')) for c in clips],[('0','15'),('15','30'),('30','60'),('90','150')])

    def fixture(self,root):
        meta=dict(path=str(root/'rush.mp4'),duration=30,fps=30,width=64,height=64,channels=2,audio_count=1)
        src=root/'base.xml'
        export_xml(src,[meta],[dict(file_id=0,start=10,end=12),dict(file_id=0,start=17,end=19)],[])
        segments=[dict(file_id=0,start=10,end=11,text='Nous commençons cette aventure ensemble'),
            dict(file_id=0,start=13,end=15,text='Cette phrase a été coupée'),
            dict(file_id=0,start=17,end=18,text='Passons maintenant à autre chose')]
        return meta,src,segments

    def test_batches_cover_every_character_without_truncating_sentences(self):
        seq=[dict(text='x'*2000) for _ in range(12)]
        batches=audit_batches(seq,max_chars=5000)
        self.assertEqual([i for a,b in batches for i in range(a,b)],list(range(12)))
        self.assertEqual(len(batches),6)
        text=('Une phrase ordinaire assez longue. '*15)+"Je n'arrive pas à parler"
        seq=[dict(text=text,start=0,end=10,file_id=0)];marks=[[]]
        response=dict(marks=[dict(i=0,color='ROUGE',evidence="Je n'arrive pas à parler",certainty='possible',reason='reprise possible')])
        with patch('analyse_ia.generer_ollama',return_value=response) as model:
            enrichir_ia(seq,marks,'model','local',lambda _:None,threading.Event(),detailed=True)
        self.assertIn(text,model.call_args.args[2])
        self.assertEqual(marks[0][0]['certainty'],'possible')
        with patch('analyse_ia.generer_ollama',return_value=response):
            conservative=[[]];enrichir_ia(seq,conservative,'model','local',lambda _:None,threading.Event(),detailed=False)
        self.assertEqual(conservative,[[]])

    def test_structure_uses_final_timeline_unknown_titles_and_cached_analysis(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);meta,src,segs=self.fixture(root)
            rows,fps,duration=timeline_transcript(src,[meta],segs)
            self.assertEqual([r['i'] for r in rows],[0,2])
            self.assertEqual(rows[1]['timeline_frame'],60)
            response=dict(chapters=[dict(i=2,title='',reason='transition possible',certainty='possible'),dict(i=1,title='Coupé',evidence='Cette phrase a été coupée'),dict(i=999,title='inventé')])
            with patch('structure_ia.generer_ollama',side_effect=[response,dict(keep=[0,2])]) as model:
                result=generate_structure(src,[meta],segs,'m','local',root,lambda _:None,threading.Event())
                self.assertEqual(model.call_count,2)
                self.assertNotIn(segs[1]['text'],model.call_args.args[2])
            self.assertEqual([c['i'] for c in result['chapters']],[0,2])
            self.assertEqual(result['chapters'][1]['title'],'Partie 2 — à nommer')
            self.assertEqual(result['chapters'][1]['timeline_frame'],60)
            with patch('structure_ia.generer_ollama',side_effect=AssertionError('cache expected')):
                self.assertEqual(generate_structure(src,[meta],segs,'m','local',root,lambda _:None,threading.Event()),result)

    def test_possible_signal_keeps_iris_and_adds_marker_without_changing_cuts(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);meta,src,segs=self.fixture(root);ann=root/'annotated.xml';dest=root/'nav.xml'
            annotations=[dict(file_id=0,start=17,end=18,text=segs[2]['text'],couleur='ROUGE',raison='possible reprise',preuve='Passons maintenant',certainty='possible')]
            annotate_official(src,ann,[meta],annotations,colors=True,markers=False)
            self.assertAlmostEqual(annotations[0]['timeline_sec'],2)
            self.assertTrue(all(c.findtext('labels/label2')=='Iris' for c in ET.parse(ann).findall('.//clipitem')))
            chapters=[dict(title='Partie 2 — à nommer',timeline_frame=60,file_id=0,source_start=17,reason='transition possible')]
            add_navigation_markers(ann,dest,chapters,annotations,review=True)
            before=ET.parse(ann);after=ET.parse(dest)
            self.assertEqual(ET.tostring(before.find('.//sequence/media')),ET.tostring(after.find('.//sequence/media')))
            markers=after.findall('.//sequence/marker');self.assertEqual(len(markers),2)
            self.assertEqual([m.findtext('in') for m in markers],['60','60'])
            self.assertTrue(markers[0].findtext('name').startswith('[CHAPITRE]'))
            self.assertTrue(markers[1].findtext('name').startswith('[À VÉRIFIER]'))

    def test_hierarchical_pass_compares_whole_montage_and_rejects_invented_indices(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);meta,src,_=self.fixture(root)
            seq=[dict(file_id=0,start=10+i*.02,end=10+i*.02+.01,text=f'Phrase numéro {i} : un objectif de survie à revoir') for i in range(27)]
            responses=[dict(chapters=[dict(i=5,title='',certainty='possible')]),dict(chapters=[dict(i=26,title='',certainty='possible')]),dict(keep=[5,26,999])]
            with patch('structure_ia.generer_ollama',side_effect=responses) as model:
                result=generate_structure(src,[meta],seq,'m','local',root,lambda _:None,threading.Event())
            self.assertEqual(model.call_count,3)
            self.assertIn('Relecture globale',model.call_args.args[2])
            self.assertEqual([c['i'] for c in result['chapters']],[0,5,26])

    def test_structure_failure_does_not_invent_a_named_chapter(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);meta,src,segs=self.fixture(root)
            with patch('structure_ia.generer_ollama',side_effect=ConnectionError('offline')):
                result=generate_structure(src,[meta],segs,'m','local',root,lambda _:None,threading.Event())
            self.assertEqual(result['status'],'partielle')
            self.assertEqual(result['chapters'][0]['title'],'Partie 1 — à nommer')
            self.assertFalse(list(root.glob('*_structure.json')))

if __name__=='__main__':unittest.main()
