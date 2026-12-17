import sys,threading,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from analyse_ia import detection_regles,enrichir_ia,reprise_proche

def segment(text,start,file_id=0):return dict(text=text,start=start,end=start+2,file_id=file_id)

class Reprises(unittest.TestCase):
    def test_user_reported_short_restart_on_va_je_vais_and_complete_ending(self):
        segs=[segment('Donc on va peut-être',1145.67),
              segment('Donc heuuu jvais peut-être...',1147.83),
              segment("Donc je vais arrêter pour aujourd'hui",1151.85)]
        marks=detection_regles(segs)
        for i in (0,1):
            found=[m for m in marks[i] if m.get('type')=='debut_inacheve']
            self.assertEqual(len(found),1)
            self.assertEqual(found[0]['certainty'],'possible')
            self.assertEqual(found[0]['couleur'],'BLEU')
        self.assertFalse(marks[2])

    def test_incomplete_start_then_expansion_but_not_two_complete_sentences(self):
        marks=detection_regles([segment('Vous verrez sur la',0),segment('Vous verrez sur la chaîne bientôt',3)])
        self.assertTrue(any(m.get('type')=='debut_inacheve' for m in marks[0]))
        marks=detection_regles([segment('Donc on va peut-être rentrer',0),segment('Donc je vais peut-être farmer',4)])
        self.assertFalse(any(m.get('type')=='debut_inacheve' for group in marks for m in group))
        marks=detection_regles([segment('Donc on va peut-être',0),segment('Donc je vais partir',30)])
        self.assertFalse(any(m.get('type')=='debut_inacheve' for group in marks for m in group))

    def test_three_interrupted_attempts_and_aside_before_complaint(self):
        segs=[segment('Aujourd’hui on va tester Paladium Bedrock...',0),
              segment('Attendez le chat traverse mon bureau',4),
              segment('Aujourd’hui on va tester Paladium...',12),
              segment('Aujourd’hui on va tester Paladium Bedrock une deuxième fois',25),
              segment("C'est une dinguerie j'arrive pas à parler",29)]
        marks=detection_regles(segs)
        for i in (0,2,3,4):self.assertTrue(any(m['couleur']=='ROUGE' for m in marks[i]))
        self.assertFalse(marks[1])
        self.assertEqual(marks[0][-1]['apparentement'],4)

    def test_interrupted_attempts_without_complaint_are_blue_not_deleted(self):
        segs=[segment('Aujourd’hui on va tester Paladium...',0),segment('Un autre sujet sans rapport',4),
              segment('Aujourd’hui on va tester Paladium Bedrock',12),segment('Aujourd’hui on va tester Paladium Bedrock encore',25)]
        marks=detection_regles(segs)
        for i in (0,2):self.assertTrue(any(m['couleur']=='BLEU' for m in marks[i]))
        self.assertFalse(marks[1]);self.assertFalse(any(m['couleur']=='ROUGE' for g in marks for m in g))

    def test_generic_prefix_or_same_topic_is_not_a_retaken_sentence(self):
        self.assertFalse(reprise_proche('On va chercher la base sous la montagne','On va chercher des ressources pour fabriquer une épée'))
        marks=detection_regles([segment('Non bon je rigole je suis sur Paladium',0),segment("J'en peux plus de marcher",4)])
        self.assertEqual(marks,[[],[]])

    def test_no_evidence_and_same_rush_cyan_are_rejected(self):
        segs=[segment('On cherche la base sous la montagne',0),segment('On retrouve la base sous la montagne',10)]
        marks=[[],[]]
        response=dict(marks=[dict(i=0,color='VERT',reason='banalité'),dict(i=1,color='CYAN',related_index=0,evidence='la base sous la montagne',reason='rappel')])
        with patch('analyse_ia.generer_ollama',return_value=response):
            enrichir_ia(segs,marks,'m','http://127.0.0.1',lambda _:None,threading.Event())
        self.assertEqual(marks,[[],[]])

    def test_cited_cross_rush_reference_is_accepted(self):
        segs=[segment('On cherche la base sous la montagne',0),segment('On retrouve la base sous la montagne',0,1)]
        marks=[[],[]]
        response=dict(marks=[dict(i=1,color='CYAN',related_index=0,evidence='la base sous la montagne',reason='objectif précédent')])
        with patch('analyse_ia.generer_ollama',return_value=response):
            enrichir_ia(segs,marks,'m','http://127.0.0.1',lambda _:None,threading.Event())
        self.assertEqual(marks[1][0]['couleur'],'ROUGE')
        self.assertEqual(marks[1][0]['categorie_origine'],'CYAN')

if __name__=='__main__':unittest.main()
