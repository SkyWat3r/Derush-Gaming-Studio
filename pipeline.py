"""Moteur du dérushage, accessible depuis la GUI ou les tests."""
from __future__ import annotations
import csv
import hashlib
import json
import math
import os
import re
import subprocess
import threading
from pathlib import Path
from fractions import Fraction
from run_control import checkpoint
from analyse_ia import detection_regles, enrichir_ia, transcrire, COULEURS, timecode
from premiere_xml import export_xml
from strict_engine import official, read_timeline, annotate_official

VIDEO_EXTS = {'.mp4','.mov','.mkv','.m4v','.avi','.webm'}


def courir(rushes, autoeditor, output, threshold=.07, margin=.15, whisper='small',
           ollama='', method='autoeditor', protective=False, cautious=False, log=print,
           stop=None, ollama_url='http://127.0.0.1:11434', colors=True, markers=False,
           analyze=True, progress=None, remove_nonspeech=False, pause_min=1.5,
           mic_track=1, audio_sidecars=False, force_recompute=False,
           high_recall=False, chapters=False, review_markers=True, video_context=None):
    from collections import Counter
    import shutil
    from analyse_ia import lire_modeles
    from audit_semantique import contexte_video
    video_context=contexte_video(video_context)
    stop=stop or threading.Event()
    output=Path(output).resolve(); output.mkdir(parents=True,exist_ok=True)
    cache=output/'_cache'; cache.mkdir(exist_ok=True)
    exports=cache/'exports';exports.mkdir(exist_ok=True)
    sink=log
    def log(line):
        with (output/'diagnostic.log').open('a',encoding='utf-8') as fh: fh.write(str(line)+'\n')
        sink(line)
    def stage(value,name):
        checkpoint(stop)
        log(name)
        if progress: progress(value,name)
    if force_recompute:
        log('Régénération complète : caches ignorés, résultats et analyses remplacés après recalcul. Sources et modèles conservés.')
    rushes=[Path(p).resolve() for p in rushes]
    if not rushes: raise ValueError('Ajoutez un rush.')
    if not 0<threshold<1 or not 0<=margin<=5: raise ValueError('Seuil ou marge hors limites')
    if protective or cautious:
        log('Audit seul : les anciennes options de restauration et suppression IA sont ignorées.')
    protective=False; cautious=False
    if not 1<=int(mic_track)<=32: raise ValueError('Piste micro invalide')
    if not .2<=pause_min<=30: raise ValueError('Durée de pause hors limites')
    infos=[]
    for src in rushes:
        if not src.is_file(): raise FileNotFoundError(src)
        infos.append(inspecter_video(src))
    isolated=[]
    if audio_sidecars or remove_nonspeech or mic_track!=1:
        from audio_tracks import extract_tracks
        stage(2,'Préparation des pistes audio séparées')
        for src,meta in zip(rushes,infos):
            group=extract_tracks(src,output/'medias_audio',meta['duration'],log,stop,force=force_recompute)
            if (remove_nonspeech or analyze) and len(group)<mic_track:
                raise ValueError(f'{src.name} : piste micro {mic_track} absente')
            isolated.append(group)
    stage(5,'Auto-Editor · export officiel')
    strict=exports/'01_derush_silences.xml'
    if method=='autoeditor':
        reference=official(rushes,autoeditor,cache,threshold,margin,log,stop,force=force_recompute)
        shutil.copy2(reference,strict)
        _,base,fps,strict_duration=read_timeline(strict,infos)
    elif method=='local':
        base=[]
        for i,src in enumerate(rushes):
            base.extend(dict(file_id=i,start=a,end=b) for a,b in analyse_son_locale(src,threshold,margin,infos[i]['duration'],log,stop))
        strict_duration=export_xml(strict,infos,base,[],markers=False)
        reference=strict; fps=infos[0]['fps']
        log('ATTENTION : mode historique local approximatif, sans garantie Auto-Editor.')
    else: raise ValueError('Méthode inconnue')
    segments=[]; marks=[]; memory=''; ai_status='désactivée'
    if analyze:
        stage(30,'Whisper · transcription')
        class LazyWhisper:
            model=None
            def transcribe(self,*args,**kwargs):
                if self.model is None:
                    from faster_whisper import WhisperModel
                    self.model=WhisperModel(whisper,device='cpu',compute_type='int8')
                return self.model.transcribe(*args,**kwargs)
        wm=LazyWhisper()
        for i,src in enumerate(rushes):
            cc=cache/(cache_key(src,whisper if mic_track==1 else f'{whisper}:piste{mic_track}')+'_transcription.json')
            # Preserve existing Hugging Face models and old transcription cache keys.
            audio_input=Path(isolated[i][mic_track-1]['path']) if isolated else src
            seq=transcrire(audio_input,cc,whisper,wm,log,stop,force=force_recompute)
            segments.extend({**s,'file_id':i} for s in seq)
        marks=detection_regles(segments)
    # The canonical strict file is NEVER split, rounded or modified by the AI.
    selected=strict; final_duration=strict_duration
    speech_removed=0.;pause_report=[]
    if remove_nonspeech:
        from audio_tracks import speech_ranges,pause_cuts
        stage(50,'Suppression des pauses sans parole — indépendante de l’audit IA')
        filtered=[]
        for fi,meta in enumerate(infos):
            speech=speech_ranges(isolated[fi][mic_track-1]['path'],cache,log,stop,force=force_recompute)
            cuts=pause_cuts(speech,meta['duration'],pause_min,margin)
            rr=[(c['start'],c['end']) for c in base if c['file_id']==fi]
            filtered.extend(dict(file_id=fi,start=a,end=b) for a,b in soustraire(rr,cuts))
            pause_report.extend(dict(file_id=fi,start=a,end=b,reason='Absence de parole détectée sur la piste micro') for a,b in cuts)
        if not filtered:raise ValueError('Aucun passage gardé après la détection de parole. Vérifiez la piste micro.')
        selected=exports/'02_pauses_sans_parole.xml'
        final_duration=export_xml(selected,infos,filtered,[],markers=False)
        speech_removed=max(0,strict_duration-final_duration)
    from audit_semantique import contexte_coupes,sans_transcription,appliquer_rouge,VERSION
    _,selected_ranges,_,_=read_timeline(selected,infos)
    cut_context=contexte_coupes(base,selected_ranges,pause_report,segments,infos)
    if analyze:
        stage(60,'Ollama · analyse globale locale')
        try:
            available=lire_modeles(ollama_url)
            if ollama not in available: raise ValueError(f'Modèle absent : {ollama}. Disponibles : {available}')
            ai_key=hashlib.sha256(json.dumps([segments,cut_context,ollama,ollama_url,high_recall,VERSION,video_context],sort_keys=True).encode()).hexdigest()[:24]
            ac=cache/(ai_key+'_ia.json')
            if ac.exists() and not force_recompute:
                data=json.loads(ac.read_text(encoding='utf-8')); memory=data['memory']
                # Local rules are re-evaluated on every run; an old combined
                # cache must not erase a newly detected restart.
                from analyse_ia import marque
                for idx,group in enumerate(data['marks'][:len(marks)]):
                    for cached in group:
                        if cached.get('origine')!='ollama':continue
                        extra={k:v for k,v in cached.items() if k not in ('couleur','raison','origine')}
                        marque(marks,idx,cached['couleur'],cached['raison'],'ollama',**extra)
                log('Ollama : analyse en cache')
            else:
                memory=enrichir_ia(segments,marks,ollama,ollama_url,log,stop,detailed=high_recall,cut_context=cut_context,cache_dir=cache,force=force_recompute,video_context=video_context)
                if not getattr(stop,'ai_failed',False):
                    tmp=ac.with_suffix('.partial')
                    tmp.write_text(json.dumps(dict(marks=marks,memory=memory),ensure_ascii=False),encoding='utf-8')
                    tmp.replace(ac)
            ai_status='partielle' if getattr(stop,'ai_failed',False) else 'terminée'
        except InterruptedError: raise
        except Exception as ex:
            ai_status='indisponible'; log('Ollama indisponible : '+str(ex)+' · découpage strict conservé.')
    annotations=appliquer_rouge([{**s,**m,'timeline_sec':None} for s,group in zip(segments,marks) for m in group])
    if analyze:
        annotations.extend(sans_transcription(cut_context))
        (output/'audit_entrees_ia.json').write_text(json.dumps(dict(version=VERSION,video_context=video_context,transcription=segments,coupes=cut_context),ensure_ascii=False,indent=2),encoding='utf-8')
    stage(90,'Export des libellés et rapports')
    annotated=exports/('02_parole_annote.xml' if remove_nonspeech else '01_strict_annote.xml')
    annotate_official(selected,annotated,infos,annotations,colors,markers)
    if colors or markers or chapters or (high_recall and review_markers):selected=annotated
    if audio_sidecars:
        from audio_tracks import route_audio
        routed=exports/'03_audit_audio_separe.xml'
        route_audio(selected,routed,infos,isolated)
        selected=routed
    structure=dict(chapters=[],status='désactivée')
    if chapters and analyze and segments:
        if ai_status=='indisponible':
            structure['status']='Ollama indisponible'
        else:
            stage(92,'Structure du montage · chapitres et transitions proposés')
            from structure_ia import generate_structure
            structure=generate_structure(selected,infos,segments,ollama,ollama_url,cache,log,stop,force=force_recompute,video_context=video_context)
    if structure['chapters'] or (high_recall and review_markers and not markers):
        from structure_ia import add_navigation_markers
        navigation=exports/'04_navigation.xml'
        add_navigation_markers(selected,navigation,structure['chapters'],annotations,review=high_recall and review_markers and not markers)
        selected=navigation
    (output/'structure.json').write_text(json.dumps(structure,ensure_ascii=False,indent=2),encoding='utf-8')
    (output/'pauses_sans_parole.json').write_text(json.dumps(pause_report,ensure_ascii=False,indent=2),encoding='utf-8')
    proposed=[dict(file_id=a['file_id'],start=a['start'],end=a['end'],reason=a['raison']) for a in annotations if a['couleur']=='ROUGE']
    with (output/'propositions_de_coupes.csv').open('w',encoding='utf-8-sig',newline='') as fh:
        wr=csv.DictWriter(fh,fieldnames=['file_id','start','end','reason'],delimiter=';'); wr.writeheader();wr.writerows(proposed)
    for name,data in [('transcription_complete.json',segments),('annotations.json',annotations)]:
        (output/name).write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
    (output/'memoire_narrative.txt').write_text(memory,encoding='utf-8')
    with (output/'marqueurs_tous_rushs.csv').open('w',newline='',encoding='utf-8-sig') as fh:
        fields=['rush','nom_fichier','timecode_source','timecode_timeline','couleur','phrase','raison','origine']
        wr=csv.DictWriter(fh,fieldnames=fields,delimiter=';');wr.writeheader()
        for a in annotations:
            wr.writerow(dict(rush=a['file_id']+1,nom_fichier=rushes[a['file_id']].name,
                timecode_source=timecode(a['start']),timecode_timeline=timecode(a['timeline_sec']) if a.get('timeline_sec') is not None else 'COUPÉ',
                couleur=a['couleur'],phrase=a['text'],raison=a['raison'],origine=a['origine']))
    from result_files import publish_xml,archive_legacy_xml
    checkpoint(stop)
    selected=publish_xml(selected,output)
    archive_legacy_xml(output)
    import xml.etree.ElementTree as ET
    from strict_engine import NEUTRAL_LABEL
    final_video=ET.parse(selected).findall('.//sequence/media/video/track/clipitem')
    neutral_clips=sum(c.findtext('labels/label2')==NEUTRAL_LABEL for c in final_video)
    original=sum(m['duration'] for m in infos)
    result=dict(output=str(output),xml=str(selected),strict_xml=str(strict),original=original,
        strict=strict_duration,final=final_duration,extra=0.,speech_removed=speech_removed,mic_track=mic_track,pause_min=pause_min,
        audio_tracks=isolated,remove_nonspeech=remove_nonspeech,audit_only=True,force_recompute=force_recompute,
        removed=original-final_duration,segments=len(base),marqueurs=len(annotations),
        categories=dict(Counter(a['couleur'] for a in annotations)),neutral_clips=neutral_clips,propositions=len(proposed),
        high_recall=high_recall,review_suggestions=sum(a.get('certainty')=='possible' for a in annotations),
        empty_transcript_clips=sum(a.get('type')=='sans_transcription' for a in annotations),audit_version=VERSION,video_context=video_context,
        chapter_count=len(structure['chapters']),chapter_status=structure['status'],
        mode='pauses sans parole + audit' if remove_nonspeech else 'strict + audit',ai_status=ai_status,
        media=infos,timeline_fps=fps)
    (output/'rapport.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    stage(100,'Terminé')
    return result


def inspecter_video(file):
    try:
        import av
    except ImportError as e:
        raise RuntimeError('Module PyAV absent : double-clique INSTALLER.cmd') from e
    with av.open(str(file)) as cont:
        videos = list(cont.streams.video)
        audios = list(cont.streams.audio)
        if not videos:
            raise ValueError(f'{file.name} ne contient pas de piste vidéo.')
        stream = videos[0]
        fps = float(stream.average_rate) if stream.average_rate else 30.
        dur = (float(cont.duration)/av.time_base if cont.duration else None)
        if not dur and stream.duration and stream.time_base:
            dur=float(stream.duration*stream.time_base)
        if not dur:
            raise ValueError(f'Durée vidéo non déterminable pour {file.name}.')
        return {'path': str(file.resolve()), 'duration': dur, 'fps':fps, 'width':stream.width,
                'height':stream.height,'channels': (audios[0].channels if audios else 0), 'audio_count':len(audios)}


def extraire_v1(path, dest, autoeditor, threshold, margin, log, stop):
    args=[str(autoeditor),str(path),'--edit',f'audio:threshold={threshold}',
          '--margin',f'{margin}s','--export','v1','--output',str(dest)]
    log('Auto-Editor : génération des coupes V1 pour ' + Path(path).name)
    process = subprocess.Popen(args,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                               text=True,encoding='utf-8',errors='replace',bufsize=1)
    try:
        for line in process.stdout:
            if stop.is_set():
                process.kill();raise InterruptedError('Annulé')
            if line.strip():
                log('  '+line.strip()[:180])
        code=process.wait()
    finally:
        if process.poll() is None:
            process.kill()
    if code or not dest.exists():
        raise RuntimeError(f'Auto-Editor n’a pas exporté la timeline v1 (code {code}). Essaie le mode « Audio local » (indépendant d’Auto-Editor) ou consulte les restrictions de licence.')
    data=json.loads(dest.read_text(encoding='utf-8'))
    return parser_v1(data)


def parser_v1(data):
    if str(data.get('version')) != '1':
        raise ValueError('Fichier Auto-Editor non conforme au format v1.')
    num,den=(int(p) for p in data.get('timebase','30/1').split('/'))
    scale=den/num
    intervals=[]
    for start, end, speed in data.get('chunks', []):
        if float(speed) != 0 and float(speed) != 99999 and end > start:
            intervals.append((float(start)*scale,float(end)*scale))
    return intervals


def fusionner(ranges, epsilon=0):
    result=[]
    for a,b in sorted(ranges):
        if b<=a:
            continue
        if result and a<=result[-1][1]+epsilon:
            result[-1]=(result[-1][0],max(result[-1][1],b))
        else:
            result.append((a,b))
    return result


def soustraire(ranges, cuts):
    for a,b in cuts:
        nxt=[]
        for x,y in ranges:
            if b<=x or a>=y:
                nxt.append((x,y));continue
            if a>x: nxt.append((x, min(a,y)))
            if b<y: nxt.append((max(b,x),y))
        ranges=nxt
    return [(a,b) for a,b in ranges if b>a]


def analyse_son_locale(video, threshold, margin, duration, log, stop):
    """Analyse audio indépendante, approximative par rapport à Auto-Editor.
    Décodage PyAV mono 16k, amplitude maximale par fenêtres 40 ms.
    """
    import av
    import numpy as np
    log('Analyse audio locale : '+Path(video).name)
    loud=[];samples_acc=[];sr=16000;window=640
    def consume(chunk):
        nonlocal samples_acc
        samples_acc.extend(chunk)
        n=(len(samples_acc)//window)*window
        if n:
            x=np.asarray(samples_acc[:n],dtype=np.float32).reshape(-1,window)
            # L'audio est normalisé entre -1 et +1.
            peaks=np.max(np.abs(x),axis=1)
            loud.extend((peaks>=threshold).tolist())
            samples_acc=samples_acc[n:]
    with av.open(str(video)) as c:
        if not c.streams.audio:
            log('Aucune piste audio : totalité du rush conservée.')
            return [(0,duration)]
        rs=av.audio.resampler.AudioResampler(format='s16',layout='mono',rate=sr)
        for f in c.decode(audio=0):
            checkpoint(stop)
            for fr in rs.resample(f):
                consume((fr.to_ndarray().flatten().astype(np.float32)/32768).tolist())
        for fr in rs.resample(None):
            consume((fr.to_ndarray().flatten().astype(np.float32)/32768).tolist())
    if samples_acc:
        loud.append(max(abs(v) for v in samples_acc) >=threshold)
    length = len(loud)
    if not length:
        return [(0,duration)]
    pad=math.ceil(margin/.04)
    expanded=[False]*length
    for i,yes in enumerate(loud):
        if yes:
            for k in range(max(0,i-pad), min(length,i+pad+1)):
                expanded[k]=True
    ranges=[];start=None
    for i,active in enumerate(expanded+[False]):
        if active and start is None:start=i*.04
        elif not active and start is not None:
            e=min(duration,i*.04)
            if e-start>=.1:ranges.append((start,e))
            start=None
    # Fusion des coupes < .2s, proche d'Auto-Editor sans prétendre l'égaler.
    return fusionner(ranges, .2)


def cache_key(path, transcription_model):
    p=Path(path);s=p.stat()
    return hashlib.sha256(f'{p.resolve()}|{s.st_size}|{s.st_mtime_ns}|{transcription_model}'.encode()).hexdigest()[:20]


def candidates(segs, flags):
    result=[]
    for idx, group in enumerate(flags):
        for flag in group:
            if flag['couleur']=='ROUGE' and flag['origine']=='regles':
                s=segs[idx]
                result.append({'file_id':s['file_id'],'start':s['start'],'end':s['end'],
                               'reason':'Annonce explicite de reprise : '+s['text'][:150]})
    return result
