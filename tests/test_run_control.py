import json,sys,tempfile,threading,unittest,time
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from run_control import RunControl,checkpoint
from audit_semantique import demander_json,planifier_comparaisons,coupes_pertinentes,auditer,DEFAULT_VIDEO_CONTEXT
from analyse_ia import audit_batches


class RunControls(unittest.TestCase):
    def test_pause_resume_acknowledges_at_a_safe_boundary(self):
        stop=threading.Event();pause=threading.Event();paused=threading.Event();notifications=[];done=threading.Event()
        control=RunControl(stop,pause,paused,notifications.append);pause.set()
        thread=threading.Thread(target=lambda:(checkpoint(control),done.set()));thread.start()
        try:
            self.assertTrue(paused.wait(2));self.assertFalse(done.is_set())
            pause.clear();thread.join(2)
            self.assertTrue(done.is_set());self.assertFalse(paused.is_set());self.assertEqual(notifications,['paused','resumed'])
        finally:stop.set();pause.clear();thread.join(2)

    def test_cancel_while_paused_does_not_require_resume(self):
        stop=threading.Event();pause=threading.Event();paused=threading.Event();cancelled=threading.Event()
        control=RunControl(stop,pause,paused);pause.set()
        def work():
            try:checkpoint(control)
            except InterruptedError:cancelled.set()
        thread=threading.Thread(target=work);thread.start()
        self.assertTrue(paused.wait(2));stop.set();thread.join(2)
        self.assertTrue(cancelled.is_set());self.assertFalse(paused.is_set())

    def test_pause_waits_for_current_request_and_keeps_its_cache_on_cancel(self):
        with tempfile.TemporaryDirectory() as td:
            stop=threading.Event();pause=threading.Event();paused=threading.Event();entered=threading.Event();release=threading.Event();cancelled=threading.Event()
            control=RunControl(stop,pause,paused)
            def model(*a,**kw):entered.set();release.wait(3);return dict(marks=[])
            def work():
                try:demander_json('m','local','texte','marks',control,lambda _:None,td)
                except InterruptedError:cancelled.set()
            with patch('analyse_ia.generer_ollama',side_effect=model) as request:
                thread=threading.Thread(target=work);thread.start()
                try:
                    self.assertTrue(entered.wait(2));pause.set();self.assertFalse(paused.is_set())
                    release.set();self.assertTrue(paused.wait(2))
                    self.assertEqual(len(list((Path(td)/'audit_semantique').glob('*.json'))),1)
                    stop.set();thread.join(2);self.assertTrue(cancelled.is_set())
                    result=demander_json('m','local','texte','marks',threading.Event(),lambda _:None,td)
                    self.assertEqual(result,dict(marks=[]));self.assertEqual(request.call_count,1)
                finally:release.set();stop.set();pause.clear();thread.join(3)

    def test_routing_is_linear_bounded_deduplicated_and_uses_semantics(self):
        segments=[dict(file_id=0,start=i*3,end=i*3+2,text=f'Une idée de gameplay numéro {i}') for i in range(240)]
        windows=audit_batches(segments,max_chars=4800,max_segments=24)
        candidates=[[a,b] for a in range(len(windows)) for b in range(a+1,len(windows))]
        candidates += [[0,0],[0,999],[True,2],['1',2]]
        with patch('analyse_ia.generer_ollama',return_value=dict(pairs=candidates)):
            pairs=planifier_comparaisons(segments,windows,'m','local',lambda _:None,threading.Event(),DEFAULT_VIDEO_CONTEXT)
        self.assertLessEqual(len(pairs),(len(windows)+1)//2)
        self.assertEqual(len(set(pairs)),len(pairs))

    def test_invalid_json_cannot_expand_work_queue(self):
        segments=[dict(file_id=0,start=i*3,end=i*3+2,text=f'Une phrase complète numéro {i}') for i in range(72)]
        count=0
        def model(url,model,prompt,**kw):
            nonlocal count
            if prompt.startswith('Plan sémantique global'):return dict(pairs=[])
            count+=1;raise ValueError('JSON tronqué')
        stop=threading.Event();logs=[]
        with patch('analyse_ia.generer_ollama',side_effect=model):auditer(segments,[[] for _ in segments],'m','local',logs.append,stop)
        self.assertEqual(count,6);self.assertTrue(stop.ai_failed)
        self.assertFalse(any('subdivision et comparaison' in s for s in logs))

    def test_far_comparison_does_not_include_all_intervening_cuts(self):
        segments=[dict(file_id=0,start=i*3,end=i*3+2,text='Une phrase') for i in range(100)]
        context=dict(kept=[dict(file_id=0,start=i*3,end=i*3+2) for i in range(100)],removed=[])
        selected=coupes_pertinentes(context,segments,((0,5),(95,100)))
        self.assertEqual(len(selected['kept']),10)


if __name__=='__main__':unittest.main()
