import json,sys,tempfile,threading,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from analyse_ia import enrichir_ia
from audit_semantique import contexte_video,DEFAULT_VIDEO_CONTEXT,verifier_propositions
from pipeline import courir


class EditorialContext(unittest.TestCase):
    def test_gameplay_default_and_custom_intent_are_preserved(self):
        self.assertEqual(contexte_video(' '),DEFAULT_VIDEO_CONTEXT)
        self.assertEqual(contexte_video(None),DEFAULT_VIDEO_CONTEXT)
        self.assertEqual(contexte_video('  Découverte sans connaître les recettes.  '),'Découverte sans connaître les recettes.')
        with self.assertRaises(ValueError):contexte_video('x'*6001)

    def test_intent_is_in_every_prompt_and_changes_comparison_cache(self):
        segments=[dict(file_id=0,start=i*3,end=i*3+2,text=f'Une phrase de gameplay numéro {i}') for i in range(81)]
        with tempfile.TemporaryDirectory() as td:
            def run(context):
                enrichir_ia(segments,[[] for _ in segments],'m','local',lambda _:None,threading.Event(),video_context=context,cache_dir=td)
            with patch('analyse_ia.generer_ollama',return_value=dict(marks=[],pairs=[])) as model:
                run('Gameplay découverte, garder mes essais de recettes.')
                first_count=model.call_count
                self.assertGreater(first_count,0)
                self.assertTrue(all('Gameplay découverte, garder mes essais de recettes.' in c.args[2] for c in model.call_args_list))
                run('Gameplay découverte, garder mes essais de recettes.')
                self.assertEqual(model.call_count,first_count)
                run('Tutoriel condensé, retirer les essais inutiles.')
                self.assertEqual(model.call_count,first_count*2)

    def test_neighbors_are_visible_but_not_annotated_outside_target_window(self):
        segments=[dict(file_id=0,start=i*3,end=i*3+2,text=f'Un contexte de jeu numéro {i}') for i in range(81)]
        marks=[[] for _ in segments]
        response=dict(marks=[dict(i=80,evidence=segments[80]['text'],reason='voisin seulement',certainty='clear')])
        with patch('analyse_ia.generer_ollama',side_effect=[response,dict(marks=[]),dict(marks=[])]) as model:
            enrichir_ia(segments,marks,'m','local',lambda _:None,threading.Event(),detailed=True)
        self.assertIn(segments[80]['text'],model.call_args_list[0].args[2])
        self.assertEqual(marks[80],[])

    def test_pipeline_context_change_reaudits_without_forcing_audio_or_whisper(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);src=root/'rush.mp4';src.write_bytes(b'source')
            meta=dict(path=str(src),duration=5,fps=30,width=64,height=64,channels=1,audio_count=1)
            segs=[dict(start=1,end=2,text='Je teste cette recette pour la découvrir')]
            with patch('pipeline.inspecter_video',return_value=meta),patch('pipeline.analyse_son_locale',return_value=[(0,5)]),patch('pipeline.transcrire',return_value=segs) as whisper,patch('analyse_ia.lire_modeles',return_value=['test']),patch('pipeline.enrichir_ia',return_value='mémoire') as audit:
                args=([src],'',root/'out')
                courir(*args,method='local',ollama='test',video_context='Gameplay découverte',log=lambda _:None)
                courir(*args,method='local',ollama='test',video_context='Gameplay découverte',log=lambda _:None)
                result=courir(*args,method='local',ollama='test',video_context='Tutoriel condensé',log=lambda _:None)
            self.assertEqual(audit.call_count,2)
            self.assertEqual(audit.call_args.kwargs['video_context'],'Tutoriel condensé')
            self.assertTrue(all(not c.kwargs['force'] for c in whisper.call_args_list))
            self.assertEqual(result['video_context'],'Tutoriel condensé')
            self.assertEqual(result['strict'],result['final'])
            inputs=json.loads((root/'out'/'audit_entrees_ia.json').read_text(encoding='utf-8'))
            self.assertEqual(inputs['video_context'],'Tutoriel condensé')

    def test_contradictory_review_preserves_gameplay_and_keeps_real_retakes_flagged(self):
        segments=[dict(file_id=0,start=0,end=8,text='Tout a fini de cuire je vais drop les petits'),
                  dict(file_id=0,start=8,end=12,text='trucs et on peut repartir miner'),
                  dict(file_id=0,start=12,end=15,text='Attends je recommence ma phrase')]
        marks=[[dict(origine='ollama',couleur='ROUGE',raison='mauvaise transition')],[],
               [dict(origine='ollama',couleur='ROUGE',raison='reprise explicite')]]
        response=dict(reviews=[dict(i=0,decision='conserver_passage',reason='Progression et phrase continue',evidence='Tout a fini de cuire'),
                               dict(i=2,decision='signaler_defaut',reason='Prise explicitement recommencée',evidence=segments[2]['text'])])
        stop=threading.Event()
        with patch('analyse_ia.generer_ollama',return_value=response) as model:
            verifier_propositions(segments,marks,'m','local',lambda _:None,stop,DEFAULT_VIDEO_CONTEXT)
        self.assertFalse(marks[0]);self.assertEqual(len(marks[2]),1)
        self.assertIn('verification_contextuelle',marks[2][0])
        self.assertIn(segments[1]['text'],model.call_args.args[2])
        self.assertFalse(getattr(stop,'ai_failed',False))

    def test_unproven_discard_cannot_erase_a_suggestion_and_reports_partial(self):
        segments=[dict(file_id=0,start=0,end=4,text='Attends je recommence cette phrase')]
        marks=[[dict(origine='ollama',couleur='ROUGE',raison='reprise')]]
        response=dict(reviews=[dict(i=0,decision='conserver_passage',reason='inventé',evidence='citation absente du rush')])
        stop=threading.Event()
        with patch('analyse_ia.generer_ollama',return_value=response):
            verifier_propositions(segments,marks,'m','local',lambda _:None,stop,DEFAULT_VIDEO_CONTEXT)
        self.assertEqual(len(marks[0]),1);self.assertTrue(stop.ai_failed)


if __name__=='__main__':unittest.main()
