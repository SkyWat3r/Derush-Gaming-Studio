"""Transcription et classification locale. Ne supprime jamais de fichiers source."""
from __future__ import annotations
import difflib
import json
import re
import unicodedata
import urllib.request
from pathlib import Path
from run_control import checkpoint

COULEURS = {
    'ROUGE': ('#e45656', 'Reprise / raté'),
    'BLEU': ('#4789de', 'Reformulation / doublon'),
    'JAUNE': ('#e3bb35', 'Revoir avant la réaction'),
    'VERT': ('#37aa73', 'Moment fort possible'),
    'VIOLET': ('#aa7fe2', 'Humour / rire'),
    'ORANGE': ('#e68d44', 'Contexte à vérifier'),
    'CYAN': ('#38aebf', 'Rappel d’un autre rush'),
}
PRIORITE = list(COULEURS)
CONTEXTE_WHISPER = (
    'Vidéo Minecraft francophone : Paladium, Bedrock, SMP, PvP, PvE, ' 
    'spawn, Nether, Ender, loot, stuff, farm, craft, warp, chunk, seed, ' 
    'base, coords, grief, Netherite, Redstone, stream, Discord, serveur, ' 
    'rank, shop, ah, tuto, speedrun, Warden, Enderman, Elytra.'
)
REGLES = {
    'ROUGE': [r"\b(attends? je (?:re)?fais|attends? (?:je )?recommence|je recommence|je refais|on recommence|je vais refaire|on la refait|nouvelle prise|coupe (?:ca|cette partie)|j'ai rate ma phrase|je me suis trompe)\b"],
    'JAUNE': [r'\b(?:oh )?(?:les gars )?regardez\b', r'\bvous avez vu\b', r'\bregardez? (?:ca|ce truc|la|ici)\b', r'\bvous avez entendu ca\b'],
    'VERT': [r"\b(let's go|incroyable|on a gagne|j'ai gagne|on a reussi|j'ai reussi|on l'a trouve|j'ai trouve|on l'a eu|je l'ai eu|on vient de trouver|on est les premiers)\b"],
    'VIOLET': [r'\b(mdr|ptdr|je suis mort de rire|c.est trop drole)\b'],
    'ORANGE': [r"\b(j'ai oublie|je sais plus|j'ai pas compris|je comprends rien|qu'est ce qui s'est passe|c'est quoi ce bug)\b"],
}
META_PAROLE = r"\b(?:j'arrive (?:vraiment )?(?:pas|plus) a parler|je n'arrive (?:pas|plus) a parler|j'arrive pas a (?:finir|dire) (?:ma|cette) phrase|je begai[ey]|je begaie|je begaye|je bafouille|j'ai (?:encore )?rate ma phrase|je (?:vais )?recommence(?:r)? (?:ma|cette) phrase)\b"
HORS_VIDEO = r"\b(?:je (?:vais|dois) couper (?:ca|ce passage) au montage|c'est pas pour la video|ca c'est hors video|attends? je reponds au telephone)\b"


def fragments(text):
    return [normaliser(t).split() for t in re.split(r'[,.!?;…]+',text) if len(normaliser(t).split())>=3]


def reprise_proche(a,b):
    """Similar utterance or repeated partial start; never just the same topic word."""
    ignored={'bon','bref','alors','euh','bah','ben','voila'}
    for x in fragments(a):
        x=[w for w in x if w not in ignored]
        for y in fragments(b):
            y=[w for w in y if w not in ignored]
            if min(len(x),len(y))<3:continue
            prefix=0
            for u,v in zip(x,y):
                if u!=v:break
                prefix+=1
            meaningful={'je','j','on','va','vais','vous','nous','les','des','une','un','le','la','de','du','et','est','que','qui','ce','cette','il','a','pour','cest'}
            if prefix>=min(5,len(x),len(y)) and any(w not in meaningful for w in x[:prefix]):return True
            if min(len(x),len(y))>=5 and difflib.SequenceMatcher(None,x,y).ratio()>=.82:return True
    return False


def nettoyer_debut(text):
    text=normaliser(text)
    text=re.sub(r"\bj'?v(?:ais)?\b",'je vais',text)
    text=re.sub(r'\b(?:heu+|euh+|hum+)\b',' ',text)
    text=re.sub(r'\s+',' ',text).strip()
    text=re.sub(r'^(?:(?:donc|alors|bon|bah|ben|mais|du coup|en fait)\s+)+','',text)
    return text


def detecter_debuts_inacheves(segments,marks):
    """Short starts may switch from 'on va' to 'je vais'. Suggestions only."""
    intention=re.compile(r'^(?:on va|je vais)(?:\s|$)')
    suspended=re.compile(r'^(?:on va|je vais)(?: peut(?: etre)?)?$')
    endings={'le','la','les','un','une','des','du','de','sur','pour','dans','avec','a','que'}
    for i,s in enumerate(segments):
        start=nettoyer_debut(s['text']);words=start.split()
        modal=bool(suspended.fullmatch(start))
        partial=3<=len(words)<=10 and words[-1] in endings
        if not (modal or partial):continue
        if any(m['couleur']=='VIOLET' for m in marks[i]):continue
        for j in range(i+1,min(len(segments),i+4)):
            following=segments[j]
            if following['file_id']!=s['file_id']:break
            gap=following['start']-s['end']
            if gap>15:break
            if gap<-.05:continue
            end=nettoyer_debut(following['text'])
            if (modal and intention.match(end)) or (partial and end.startswith(start+' ')):
                marque(marks,i,'BLEU',f'Début de phrase possiblement abandonné puis repris à {timecode(following["start"])}. Comparer les essais ; garder la formulation complète.',
                    type='debut_inacheve',certainty='possible',preuve=s['text'],apparentement=j)
                break


def detecter_reprises(segments,marks):
    """Find interrupted attempts across intervening asides, without marking the aside."""
    for i,s in enumerate(segments):
        text=normaliser(s['text'])
        meta=bool(re.search(META_PAROLE,text))
        if meta:
            marque(marks,i,'ROUGE','Remarque explicite sur une difficulté à parler / prise ratée. À vérifier au montage.',type='meta_narration')
        if re.search(HORS_VIDEO,text):
            marque(marks,i,'ORANGE','Aparté explicitement annoncé hors vidéo ou à retirer au montage.',type='hors_video')
        recent=[j for j in range(i) if segments[j]['file_id']==s['file_id'] and 0<=s['start']-segments[j]['end']<=90]
        if meta:
            # The complaint is evidence of trouble, but only matching attempts
            # are related: do not paint an arbitrary preceding 90-second window.
            for j in recent:
                if any(reprise_proche(segments[j]['text'],segments[k]['text']) for k in recent if k!=j):
                    marque(marks,j,'ROUGE',f'Tentative répétée avant la remarque à {timecode(s["start"])}. Comparer les prises.',type='reprise_incomplete',apparentement=i)
        else:
            matches=[j for j in recent if reprise_proche(segments[j]['text'],s['text'])]
            if len(matches)>=2:
                if any(m['couleur']=='VIOLET' for j in matches+[i] for m in marks[j]):continue
                for j in matches:
                    marque(marks,j,'BLEU',f'Début de phrase repris plusieurs fois, dernière tentative à {timecode(s["start"])}. Répétition volontaire possible.',type='tentatives_multiples',apparentement=i)


def normaliser(s):
    s = s.lower().replace('’', "'")
    s = ''.join(c for c in unicodedata.normalize('NFKD', s) if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9' ]+", ' ', s).strip()


def timecode(sec):
    s = max(0, int(float(sec)))
    return f'{s // 3600:02d}:{(s // 60) % 60:02d}:{s % 60:02d}'


def marque(marks, idx, couleur, raison, origine='regles', **extra):
    if idx < 0 or idx >= len(marks) or couleur not in COULEURS:
        return False
    for n,old in enumerate(marks[idx]):
        if old['couleur']!=couleur:continue
        if old.get('origine')!=origine:continue
        if old.get('certainty')=='possible' and extra.get('certainty','clear')!='possible':
            marks[idx][n]={'couleur':couleur,'raison':str(raison)[:380],'origine':origine,**extra}
            return True
        return False
    marks[idx].append({'couleur': couleur, 'raison': str(raison)[:380], 'origine': origine, **extra})
    return True


def detection_regles(segments):
    """Indices par heuristiques, y compris répétitions sur plusieurs rushs."""
    marks = [[] for _ in segments]
    seen = []
    for i, seg in enumerate(segments):
        sent = normaliser(seg['text'])
        if not sent:
            continue
        for c, rs in REGLES.items():
            if any(re.search(r, sent) for r in rs):
                msgs = {
                    'ROUGE':'Reprise annoncée. Vérifier le contexte avant de retirer.',
                    'JAUNE':'Réaction potentiellement tardive : vérifier 10 s avant dans ce rush.',
                    'VERT':'Moment fort possible, à confirmer à l’image.',
                    'VIOLET':'Moment drôle possible, à vérifier à l’écoute.',
                    'ORANGE':'Information/contexte à contrôler.'
                }
                marque(marks, i, c, msgs[c])
        if len(sent) >= 36 and len(sent.split()) >= 7:
            prior_best = (-1, 0)
            # Limite de candidats pour éviter O(n²) sur les longs rushs.
            for j, old in seen:
                if abs(len(old) - len(sent)) > max(18, len(sent) * .4):
                    continue
                ratio = difflib.SequenceMatcher(None, sent, old).ratio()
                if ratio > prior_best[1]:
                    prior_best = (j, ratio)
            j, sim = prior_best
            if j >= 0 and sim >= .87 and not any(m['couleur']=='VIOLET' for m in marks[i]+marks[j]):
                prev = segments[j]
                label = 'dans un autre rush' if prev['file_id'] != seg['file_id'] else f'à {timecode(prev["start"])}'
                marque(marks, i, 'BLEU', f'Phrase proche de celle {label} (sim. {sim:.0%}). Comparer avant de couper.',
                       apparentement=j, similarite=round(sim, 3))
            seen.append((i, sent))
    detecter_reprises(segments,marks)
    detecter_debuts_inacheves(segments,marks)
    return marks


def lire_modeles(url='http://127.0.0.1:11434'):
    with urllib.request.urlopen(url.rstrip('/') + '/api/tags', timeout=5) as res:
        result = json.load(res)
    return [m['name'] for m in result.get('models', []) if 'name' in m]


def generer_ollama(url, modele, prompt, nombre=1200, timeout=360, context=8192):
    req = urllib.request.Request(url.rstrip('/') + '/api/generate',
        data=json.dumps({'model': modele, 'prompt': prompt, 'format':'json', 'stream': False,
            'think': False, 'options': {'temperature': 0.1, 'num_ctx': context, 'num_predict': nombre}}).encode('utf-8'),
        headers={'Content-Type': 'application/json'}, method='POST')
    with urllib.request.urlopen(req, timeout=timeout) as res:
        obj = json.load(res)
    try:
        result=json.loads(obj.get('response', '{}'))
    except ValueError as ex:
        if obj.get('done_reason')=='length':
            raise ValueError('Réponse Ollama tronquée : limite de génération atteinte, audit incomplet') from ex
        raise
    # Some JSON-mode responses close the object and then emit whitespace until
    # the token limit. The entire JSON object is usable in that specific case.
    if obj.get('done_reason')=='length' and not isinstance(result,dict):
        raise ValueError('Réponse Ollama tronquée : objet JSON complet absent')
    return result


def audit_batches(segments,max_chars=9000,max_segments=26):
    """Keep full sentences: shrink batches rather than silently truncate each utterance."""
    batches=[];start=0;size=0
    for i,s in enumerate(segments):
        length=len(s['text'])+80
        if i>start and (size+length>max_chars or i-start>=max_segments):
            batches.append((start,i));start=i;size=0
        size+=length
    if start<len(segments):batches.append((start,len(segments)))
    return batches


def enrichir_ia(segments, marks, model, url, log, stop, detailed=False, cut_context=None, cache_dir=None, force=False, video_context=None):
    from audit_semantique import auditer
    return auditer(segments, marks, model, url, log, stop, detailed=detailed, cut_context=cut_context,cache_dir=cache_dir,force=force,video_context=video_context)


def retrouver(segments, debut, fin, limit=12):
    """Retrieve evidence from ALL previous rushes, retaining exact source indices."""
    from collections import Counter
    import math
    ignored={'dans','avec','pour','mais','cette','vous','nous','plus','tout','alors','donc','comme','elle','sont','fait','avoir'}
    def terms(text): return {w for w in normaliser(text).split() if len(w)>3 and w not in ignored}
    docs=[terms(s['text']) for s in segments[:debut]]
    query=set().union(*(terms(s['text']) for s in segments[debut:fin]))
    df=Counter(w for doc in docs for w in doc)
    scored=[(sum(math.log(1+len(docs)/(1+df[w])) for w in query & doc)/math.sqrt(max(1,len(doc))),i) for i,doc in enumerate(docs)]
    return [i for score,i in sorted(scored,reverse=True)[:limit] if score>0]


def transcrire(video, cache_file, modele, whisper_model, log, stop, force=False):
    if cache_file.is_file() and not force:
        try:
            obj = json.loads(cache_file.read_text(encoding='utf-8'))
            if isinstance(obj, list) and all({'start','end','text'} <= x.keys() for x in obj):
                log(f'Transcription en cache : {video.name}')
                return obj
        except (ValueError, OSError, AttributeError):
            pass
    log(f'Transcription Whisper : {video.name}')
    checkpoint(stop)
    stream, info = whisper_model.transcribe(str(video), language='fr', beam_size=5,
        vad_filter=True, condition_on_previous_text=False, initial_prompt=CONTEXTE_WHISPER)
    out = []
    for i, segment in enumerate(stream):
        checkpoint(stop)
        txt = segment.text.strip()
        if txt:
            out.append({'start': float(segment.start), 'end': float(segment.end), 'text':txt})
        if i and i % 30 == 0:
            log(f'Whisper : {timecode(segment.end)} · {len(out)} phrases')
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    temp=cache_file.with_suffix('.partial')
    temp.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding='utf-8')
    temp.replace(cache_file)
    return out
