"""Local structure proposals and review markers, without changing source intervals."""
import hashlib
import json
import re
from pathlib import Path
from run_control import checkpoint
import xml.etree.ElementTree as ET
from analyse_ia import audit_batches,generer_ollama,normaliser,timecode
from strict_engine import read_timeline

TRANSITION = re.compile(r"\b(?:changement de programme|passons? (?:maintenant )?a|on passe (?:maintenant )?a|(?:bon )?maintenant (?:on va|je vais)|pour (?:commencer|terminer)|merci d'avoir|je vous retrouve|on se retrouve)\b")
MAX_CHAPTERS=5


def cap_chapters(candidates,byindex,limit=MAX_CHAPTERS):
    """Failure guard: choose only existing boundaries, keeping coverage and the start.

    This is NOT a replacement for semantic grouping; callers report a partial
    analysis when the model failed to respect its chapter budget.
    """
    ordered=sorted({c['i']:c for c in candidates}.values(),key=lambda c:byindex[c['i']]['timeline_frame'])
    if len(ordered)<=limit:return ordered
    selected=[ordered[0]];remaining=ordered[1:]
    while remaining and len(selected)<limit:
        candidate=max(remaining,key=lambda c:min(abs(byindex[c['i']]['timeline_frame']-byindex[s['i']]['timeline_frame']) for s in selected))
        selected.append(candidate);remaining.remove(candidate)
    return sorted(selected,key=lambda c:byindex[c['i']]['timeline_frame'])


def timeline_transcript(xml,infos,segments):
    tree,ranges,fps,duration=read_timeline(xml,infos)
    video=tree.findall('.//sequence/media/video/track/clipitem')
    result=[]
    for i,s in enumerate(segments):
        positions=[]
        for c,r in zip(video,ranges):
            if s['file_id']!=r['file_id']:continue
            lo,hi=max(s['start'],r['start']),min(s['end'],r['end'])
            if hi<=lo:continue
            a,b=int(c.findtext('start')),int(c.findtext('end'))
            scale=(b-a)/(r['end']-r['start'])
            start=max(a,min(b-1,a+round((lo-r['start'])*scale)))
            end=max(start+1,min(b,a+round((hi-r['start'])*scale)))
            positions.append((start,end))
        if positions:
            result.append(dict(**s,i=i,timeline_frame=min(a for a,b in positions),
                end_frame=max(b for a,b in positions)))
    return sorted(result,key=lambda s:(s['timeline_frame'],s['i'])),fps,duration


def _validate_candidates(obj,offered):
    if not isinstance(obj,dict):return []
    proposals=obj.get('chapters',[])
    if not isinstance(proposals,list):return []
    result=[]
    for item in proposals:
        if not isinstance(item,dict):continue
        idx=item.get('i')
        if type(idx) is not int or idx not in offered:continue
        s=offered[idx];quote=item.get('evidence','')
        valid=isinstance(quote,str) and bool(normaliser(quote)) and normaliser(quote) in normaliser(s['text'])
        title=item.get('title','')
        if not isinstance(title,str):title=''
        # Unknown chapter names are allowed. A made-up quote cannot justify a title.
        title=title.strip()[:80] if valid else ''
        reason=str(item.get('reason','Changement de sujet possible.'))[:300] if valid else 'Changement de sujet possible, à vérifier et à nommer.'
        result.append(dict(i=idx,title=title,reason=reason,evidence=quote if valid else '',
            certainty='possible' if not valid or not title or item.get('certainty')=='possible' else 'clear'))
    return result


def generate_structure(xml,infos,segments,model,url,cache,log,stop,force=False,video_context=None):
    from audit_semantique import contexte_video
    video_context=contexte_video(video_context)
    placed,fps,duration=timeline_transcript(xml,infos,segments)
    if not placed:return dict(chapters=[],status='aucune parole conservée')
    key=hashlib.sha256(json.dumps([placed,fps,duration,model,url,'structure-v4-editorial-context',video_context],sort_keys=True).encode()).hexdigest()[:24]
    cache=Path(cache)/(key+'_structure.json')
    if cache.exists() and not force:
        try:
            data=json.loads(cache.read_text(encoding='utf-8'))
            if isinstance(data.get('chapters'),list) and len(data['chapters'])<=MAX_CHAPTERS:
                log('Structure du montage : analyse en cache');return data
        except (ValueError,OSError,AttributeError):pass
    candidates=[];failed=False
    batches=audit_batches(placed,max_chars=9000)
    for n,(a,b) in enumerate(batches,1):
        checkpoint(stop)
        offered={s['i']:s for s in placed[a:b]}
        lines='\n'.join(f'{s["i"]} | timeline {timecode(s["timeline_frame"]/fps)} | rush {s["file_id"]+1} source {timecode(s["start"])} | {s["text"]}' for s in placed[a:b])
        prompt='''Tu proposes les GRANDES PARTIES d'un montage gaming francophone : généralement 3 ou 4 sur TOUTE la vidéo, JAMAIS PLUS DE 5 au total, début et fin compris. Ce bloc n'est qu'une portion du montage : n'y crée pas artificiellement 3 à 5 chapitres. Tu ne modifies pas les coupes et ne vois pas les images.
Repère seulement les changements majeurs et durables d'objectif ou d'activité. Regroupe les sous-sujets du même objectif. Une hésitation, une reprise, une digression de dix secondes, « maintenant » ou une petite action ne justifient pas un nouveau chapitre. Les suggestions de montage détaillées font partie d'un autre audit : ne les transforme pas en parties. Un titre de minage, base ou box doit être soutenu par les paroles.
Si la frontière semble utile mais que tu ne sais pas la nommer, mets title="" et certainty="possible" : le monteur préfère un repère à nommer plutôt qu'un oubli. Un titre proposé doit citer une phrase réelle comme evidence. Ne donne pas de timecode inventé : utilise uniquement un indice i fourni.
Réponds JSON {"chapters":[{"i":12,"title":"Recherche de la base","reason":"Changement d'objectif annoncé","evidence":"citation exacte","certainty":"clear"}]} ou {"chapters":[]} si aucune frontière utile. Ne marque pas le début de chaque bloc par principe.
PASSAGES :\n'''+lines
        prompt=prompt.replace('PASSAGES :\n','INTENTION DE L’AUTEUR :\n'+video_context+'\nCe contexte guide le choix des grandes parties, sans prouver un événement absent du texte.\nPASSAGES :\n',1)
        try:
            obj=generer_ollama(url,model,prompt,nombre=1800)
            if not isinstance(obj,dict) or not isinstance(obj.get('chapters'),list):raise ValueError('Réponse chapters absente ou invalide')
            candidates.extend(_validate_candidates(obj,offered))
        except Exception as ex:
            if isinstance(ex,InterruptedError):raise
            failed=True;log(f'Structure : échec bloc {n}/{len(batches)} : {ex}')
        log(f'Structure du montage : bloc {n}/{len(batches)} examiné')
    byindex={s['i']:s for s in placed}
    anchors=[dict(i=s['i'],title='',reason='Annonce textuelle de transition — repère à vérifier.',
        evidence=s['text'],certainty='possible',origin='regles') for s in placed if TRANSITION.search(normaliser(s['text']))]
    # Textual anchors are only candidates for the SAME global grouping. They
    # must never be appended again after it (the source of the 37-part montage).
    detected={c['i'] for c in candidates}
    candidates.extend(c for c in anchors if c['i'] not in detected)
    first=placed[0]
    if not any(c['i']==first['i'] for c in candidates):
        candidates.append(dict(i=first['i'],title='',reason='Début du montage — intitulé à choisir.',evidence='',certainty='possible'))
    # A bounded hierarchy compares candidates from the whole montage, not only a
    # rolling summary. It may merge nearby boundaries but cannot invent indices.
    candidates=list({c['i']:c for c in candidates}.values())
    if len(candidates)>1:
        for level in range(4):
            groups=[];current=[];size=0
            for c in sorted(candidates,key=lambda c:byindex[c['i']]['timeline_frame']):
                item=dict(c,timeline=timecode(byindex[c['i']]['timeline_frame']/fps),text=byindex[c['i']]['text'][:500])
                length=len(json.dumps(item,ensure_ascii=False))
                if current and size+length>10000:groups.append(current);current=[];size=0
                current.append(item);size+=length
            if current:groups.append(current)
            merged=[]
            for group in groups:
                checkpoint(stop)
                prompt=f'''Relecture globale de la structure du montage ({timecode(duration)}). Choisis les GRANDES PARTIES, généralement 3 ou 4 pour toute la vidéo, et AU MAXIMUM 5, début et fin compris. Moins est permis si le contenu ne change pas vraiment. Ne conserve pas chaque annonce « maintenant », digression, reprise ou micro-action. Regroupe les petits changements du même objectif dans une seule grande partie. Ne découpe pas à intervalles réguliers. Conserve le début (indice {first['i']}) s'il figure dans la liste. Les repères sans titre sont permis. Ne crée aucun nouvel indice. Réponds uniquement {{"keep":[indices i à conserver, 5 maximum]}}. Les frontières écartées restent incluses dans le chapitre précédent, aucun contenu n'est coupé.\n'''+json.dumps(group,ensure_ascii=False)
                heading,payload=prompt.split('\n',1)
                prompt=heading+' Intention de l’auteur : '+json.dumps(video_context,ensure_ascii=False)+'\n'+payload
                try:
                    obj=generer_ollama(url,model,prompt,nombre=900)
                    ids=obj.get('keep') if isinstance(obj,dict) else None
                    if not isinstance(ids,list):raise ValueError('Liste keep absente')
                    valid={i for i in ids if type(i) is int}
                    chosen=[c for c in candidates if c['i'] in valid and any(g['i']==c['i'] for g in group)]
                    if len(chosen)>MAX_CHAPTERS:
                        failed=True;log('Structure : trop de parties proposées, limitation aux grandes frontières.')
                    merged.extend(cap_chapters(chosen,byindex))
                except Exception as ex:
                    if isinstance(ex,InterruptedError):raise
                    failed=True;log('Structure : relecture globale partielle : '+str(ex))
                    merged.extend(cap_chapters([c for c in candidates if any(g['i']==c['i'] for g in group)],byindex))
            old=len(candidates);candidates=merged
            if len(groups)==1 or len(candidates)>=old:break
    # A neutral start reference is not a claimed "intro" or a forced topic.
    if not any(c['i']==first['i'] for c in candidates):
        candidates.append(dict(i=first['i'],title='',reason='Début du montage — intitulé à choisir.',evidence='',certainty='possible'))
    if len(candidates)>MAX_CHAPTERS:
        failed=True;log('Structure : garde-fou de 5 chapitres appliqué après regroupement.')
    candidates=cap_chapters(candidates,byindex)
    ordered=sorted(candidates,key=lambda c:(byindex[c['i']]['timeline_frame'],c['i']))
    chapters=[];seen=set()
    for c in ordered:
        s=byindex[c['i']];frame=s['timeline_frame']
        if frame in seen:continue
        seen.add(frame)
        chapters.append(dict(c,title=c['title'] or f'Partie {len(chapters)+1} — à nommer',
            file_id=s['file_id'],source_start=s['start'],timeline_frame=frame,timeline_sec=frame/fps))
    for j,c in enumerate(chapters):
        c['end_frame']=chapters[j+1]['timeline_frame'] if j+1<len(chapters) else round(duration*fps)
    data=dict(chapters=chapters,status='partielle' if failed else 'terminée')
    if not failed:
        temp=cache.with_suffix('.partial');temp.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8');temp.replace(cache)
    return data


def add_navigation_markers(source,dest,chapters,annotations,review=True):
    """Only append sequence markers. No clip, rate, media or label is changed."""
    tree=ET.parse(source);seq=tree.find('.//sequence')
    from strict_engine import fps_of
    fps=float(fps_of(seq));limit=int(seq.findtext('duration','0'))
    def marker(name,frame,comment):
        if not 0<=frame<limit:return
        el=ET.SubElement(seq,'marker')
        for key,val in [('name',name[:150]),('comment',comment[:1500]),('in',frame),('out',-1)]:ET.SubElement(el,key).text=str(val)
    for c in chapters:
        marker('[CHAPITRE] '+c['title'],c['timeline_frame'],
            f'Intitulé proposé, à vérifier. {c["reason"]} | Rush {c["file_id"]+1}, source {timecode(c["source_start"])}')
    if review:
        for a in annotations:
            if a.get('certainty')!='possible' or a.get('timeline_sec') is None:continue
            marker('[À VÉRIFIER] ['+a['couleur']+'] '+a['text'][:80],round(a['timeline_sec']*fps),
                a['raison']+' | Indice textuel : '+a.get('preuve','')+' | Suggestion incertaine, aucune coupe automatique.')
    tree.write(dest,encoding='utf-8',xml_declaration=True)
