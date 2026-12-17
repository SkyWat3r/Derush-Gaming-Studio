"""Full local reading with bounded semantic routing; suggestions never cut media."""
import json
import hashlib
import math
from pathlib import Path
from run_control import checkpoint


VERSION = 'audit-v7-bounded-semantic-routing'


def demander_json(model,url,prompt,field,stop,log,cache_dir=None,force=False,phase='audit',nombre=2400):
    from analyse_ia import generer_ollama
    checkpoint(stop)
    cached=None
    if cache_dir:
        folder=Path(cache_dir)/'audit_semantique';folder.mkdir(parents=True,exist_ok=True)
        key=hashlib.sha256(json.dumps([VERSION,phase,model,url,prompt,nombre],ensure_ascii=False).encode()).hexdigest()
        cached=folder/(key+'.json')
        if cached.exists() and not force:
            try:
                data=json.loads(cached.read_text(encoding='utf-8'))
                if isinstance(data,dict) and isinstance(data.get(field),list):return data
            except (OSError,ValueError):pass
    if len(prompt)>80000:raise ValueError('Entrée IA trop volumineuse : audit partiel, aucun texte silencieusement tronqué')
    for attempt in range(2):
        checkpoint(stop)
        try:
            compact='\nRéponse compacte : raisons de 80 caractères maximum, citations exactes courtes, aucune explication hors JSON.' if attempt else ''
            data=generer_ollama(url,model,prompt+compact,nombre=nombre if not attempt else min(4000,nombre+800),context=32768,timeout=180)
            if not isinstance(data,dict) or not isinstance(data.get(field),list):raise ValueError(f'Liste {field} absente de la réponse JSON')
            if cached:
                tmp=cached.with_suffix('.partial');tmp.write_text(json.dumps(data,ensure_ascii=False),encoding='utf-8');tmp.replace(cached)
            checkpoint(stop)
            return data
        except ValueError:
            if attempt:raise
            log('IA : réponse invalide ou incomplète, une seule nouvelle tentative compacte ; aucune subdivision ajoutée.')


def planifier_comparaisons(segments,windows,model,url,log,stop,context,cache_dir=None,force=False):
    """Linear call budget. Semantic routing selects a few raw-text comparisons."""
    from analyse_ia import audit_batches
    if len(windows)<2:return []
    budget=math.ceil(len(windows)/2)
    cards=[]
    for block,(a,b) in enumerate(windows):
        text='\n'.join(f'{i}: {segments[i]["text"][:100]}' for i in range(a,b))
        cards.append(dict(text=json.dumps(dict(bloc=block,rushs=sorted({segments[i]['file_id']+1 for i in range(a,b)}),extraits=text),ensure_ascii=False),block=block))
    per_card=max(24,12000//len(cards)-15)
    overview='\n'.join(f'{c["block"]}: {c["text"][:per_card]}' for c in cards)
    pairs=[];seen=set();degree={}
    batches=audit_batches(cards,max_chars=11000,max_segments=30)
    log(f'IA · plan global : {len(batches)} lectures de l’index, au plus {budget} comparaisons ciblées.')
    for number,(a,b) in enumerate(batches,1):
        checkpoint(stop)
        prompt='''Plan sémantique global de dérushage gaming. Les extraits ci-dessous forment un INDEX compact, pas la transcription complète. Celle-ci sera lue séparément en entier. Choisis seulement des paires de BLOCS susceptibles de répéter la même IDEE avec des mots différents, ou de reprendre un essai après une digression, y compris entre rushs éloignés. La présence du même thème ne suffit pas. Une progression de jeu ou une découverte nouvelle n'est pas un doublon. Les paires retenues seront vérifiées sur leurs vrais textes complets. Ne classe aucun clip ici. Aucun nouvel indice. Réponds {"pairs":[[0,4],[2,7]]}, par pertinence décroissante, ou {"pairs":[]} si aucun rapprochement utile. Maximum '''+str(budget)+''' paires. Pas de paires identiques, ni de comparaison d'un bloc avec lui-même.
INTENTION :\n'''+context+'\nVUE GLOBALE DES BLOCS :\n'+overview+'\nINDEX DÉTAILLÉ DE CETTE PAGE :\n'+'\n'.join(c['text'] for c in cards[a:b])
        try:
            obj=demander_json(model,url,prompt,'pairs',stop,log,cache_dir,force,phase='plan',nombre=1000)
            for pair in obj['pairs']:
                if not isinstance(pair,list) or len(pair)!=2 or any(type(i) is not int or not 0<=i<len(windows) for i in pair):continue
                x,y=sorted(pair)
                if x==y or (x,y) in seen or degree.get(x,0)>=2 or degree.get(y,0)>=2 or len(pairs)>=budget:continue
                seen.add((x,y));pairs.append((windows[x],windows[y]));degree[x]=degree.get(x,0)+1;degree[y]=degree.get(y,0)+1
        except InterruptedError:raise
        except Exception as ex:
            stop.ai_failed=True;log(f'IA : plan global partiel : {ex}. La lecture locale complète est maintenue.')
        log(f'IA · index global {number}/{len(batches)} examiné')
    return pairs
DEFAULT_VIDEO_CONTEXT = (
    'Gameplay et découverte de Minecraft / Paladium. Le spectateur doit suivre ma façon de jouer, '
    'mes essais et mes découvertes. Conserver les actions utiles, le craft pendant une cuisson, '
    'les retours sur une tâche et les hésitations quand je découvre une mécanique. '
    'Chercher les prises réellement ratées, les apartés hors vidéo et les idées répétées sans apport.'
)


def contexte_video(value=None):
    if value is None or (isinstance(value,str) and not value.strip()):return DEFAULT_VIDEO_CONTEXT
    if not isinstance(value,str):raise ValueError('Le contexte de la vidéo doit être un texte.')
    if len(value)>6000:raise ValueError('Le contexte de la vidéo est limité à 6000 caractères.')
    return value.strip()


def contexte_coupes(base, selected, pauses, segments, infos):
    """Describe all retained clips and removed gaps in source coordinates."""
    from pipeline import soustraire
    kept = []
    for i, clip in enumerate(selected):
        indices = [j for j, s in enumerate(segments)
                   if s['file_id'] == clip['file_id'] and s['text'].strip()
                   and s['end'] > clip['start'] and s['start'] < clip['end']]
        kept.append(dict(clip_id=i, **clip, transcription_indices=indices))
    removed = []
    for fi, meta in enumerate(infos):
        strict = [(c['start'], c['end']) for c in base if c['file_id'] == fi]
        removed.extend(dict(file_id=fi, start=a, end=b, reason='Auto-Editor')
                       for a, b in soustraire([(0, meta['duration'])], strict))
    removed.extend(dict(p) for p in pauses)
    return dict(kept=kept, removed=removed,
                sources=[dict(file_id=i, path=m['path'], duration=m['duration']) for i,m in enumerate(infos)])


def sans_transcription(context):
    return [dict(file_id=c['file_id'], start=c['start'], end=c['end'], text='[Aucune transcription]',
                 couleur='ROUGE', origine='audit_transcription', type='sans_transcription',
                 certainty='possible', audit_red=True, clip_id=c['clip_id'],
                 raison='Clip conservé entre deux coupes sans aucune transcription. Bruit, toux, silence ou parole manquée par Whisper : vérifier à l’écoute, suppression proposée.')
            for c in context['kept'] if not c['transcription_indices']]


def coupes_pertinentes(context,segments,job):
    spans=[]
    source_indices={fi:[i for i,s in enumerate(segments) if s['file_id']==fi] for fi in {s['file_id'] for s in segments}}
    for a,b in job:
        for fi in {s['file_id'] for s in segments[a:b]}:
            rows=[(i,segments[i]) for i in range(a,b) if segments[i]['file_id']==fi]
            lo=min(s['start'] for i,s in rows);hi=max(s['end'] for i,s in rows)
            if any(i==source_indices[fi][0] for i,s in rows):lo=float('-inf')
            if any(i==source_indices[fi][-1] for i,s in rows):hi=float('inf')
            spans.append((fi,lo,hi))
    empty_sources={s['file_id'] for s in context.get('sources',[])}-set(source_indices)
    return {key:[c for c in context[key] if c['file_id'] in empty_sources or any(c['file_id']==fi and c['end']>lo and c['start']<hi for fi,lo,hi in spans)] for key in ('kept','removed')}


def appliquer_rouge(annotations):
    for a in annotations:
        if a.get('origine') == 'ollama' or a.get('couleur') in ('ROUGE', 'BLEU', 'ORANGE'):
            a.setdefault('categorie_origine', a['couleur'])
            a['couleur'] = 'ROUGE'
            a['audit_red'] = True
    return annotations


def verifier_propositions(segments,marks,model,url,log,stop,video_context,cache_dir=None,force=False):
    """Contradictory semantic review: ordinary gameplay is not a failed narration."""
    from analyse_ia import audit_batches,generer_ollama,normaliser
    rows=[]
    for i,group in enumerate(marks):
        proposals=[m for m in group if m.get('origine')=='ollama']
        if not proposals:continue
        neighbors=[dict(i=j,**segments[j]) for j in range(max(0,i-3),min(len(segments),i+4)) if segments[j]['file_id']==segments[i]['file_id']]
        references=[dict(i=m['apparentement'],**segments[m['apparentement']]) for m in proposals if isinstance(m.get('apparentement'),int) and 0<=m['apparentement']<len(segments)]
        rows.append(dict(text=json.dumps(dict(i=i,propositions=proposals,voisins=neighbors,references=references),ensure_ascii=False),i=i))
    for a,b in audit_batches(rows,max_chars=7000,max_segments=6):
        checkpoint(stop)
        prompt='''Contrôle contradictoire de propositions de suppression dans une vidéo gaming. Tu ne cherches AUCUN nouveau défaut. Vérifie chaque justification en lisant les paroles avant et après, dans le même rush. L'intention fournie par l'auteur est prioritaire pour juger l'utilité. Pour un gameplay de découverte, montrer comment il joue inclut découverte, réflexion, attente utile et changements de tâche ; pour un tutoriel condensé explicitement demandé, évalue l'utilité selon cet objectif.
Des segments Whisper successifs peuvent former UNE phrase normale : « je vais drop les petits / trucs ... » continue la même phrase, ce n'est pas une reprise ratée. Une annonce de cuisson terminée pendant un craft est une mise à jour utile, pas un défaut. « tac », « ok », une recette incertaine ou une absence de transition scénarisée ne prouvent pas un raté. Sans images, on ne peut pas juger un raccord visuel ou une action interrompue. En cas de doute sur l'utilité d'une vraie action de jeu, CONSERVER le passage. Une intention répétée mais maintenant réalisée ou confirmée n'est pas un doublon inutile. Une reprise clairement abandonnée et recommencée ou un aparté hors vidéo restent des défauts à signaler.
Choisis pour chaque i : decision="conserver_passage" si le motif de suppression n'est pas démontré ou si le passage sert le gameplay ; decision="signaler_defaut" seulement si le motif concret reste justifié. Ne choisis pas de supprimer le passage pour la seule raison que sa transcription est incomplète, spontanée ou maladroite. Aucune coupe ne sera automatique.
Réponds {"reviews":[{"i":5,"decision":"conserver_passage","reason":"La phrase continue normalement et confirme la cuisson","evidence":"citation exacte du passage i"}]}.
INTENTION DE L’AUTEUR :\n'''+video_context+'\nPROPOSITIONS À CONTRÔLER :\n'+'\n'.join(r['text'] for r in rows[a:b])
        try:
            obj=demander_json(model,url,prompt,'reviews',stop,log,cache_dir,force,phase='verification',nombre=2200)
            offered={r['i'] for r in rows[a:b]};reviewed=set()
            for r in obj['reviews']:
                if not isinstance(r,dict):continue
                idx=r.get('i')
                if type(idx) is not int or idx not in offered or idx in reviewed:continue
                quote=normaliser(r.get('evidence','')) if isinstance(r.get('evidence'),str) else ''
                actual=normaliser(segments[idx]['text'])
                if not quote or quote not in actual or len(quote.split())<min(3,len(actual.split())):continue
                if r.get('decision') not in ('conserver_passage','signaler_defaut'):continue
                reviewed.add(idx)
                if r['decision']=='conserver_passage':
                    marks[idx][:]=[m for m in marks[idx] if m.get('origine')!='ollama']
                else:
                    for m in marks[idx]:
                        if m.get('origine')=='ollama':m['verification_contextuelle']=str(r.get('reason',''))[:380]
            if reviewed!=offered:raise ValueError('Vérification contextuelle incomplète')
            log(f'IA : {len(offered)} propositions contrôlées selon le contexte de gameplay.')
        except InterruptedError:raise
        except Exception as ex:
            stop.ai_failed=True;log(f'IA : contrôle contextuel partiel : {ex}. Les propositions non validées restent à vérifier.')


def auditer(segments, marks, model, url, log, stop, detailed=False, cut_context=None, cache_dir=None, force=False, video_context=None):
    # Import through the original module to retain a single Ollama transport.
    from analyse_ia import audit_batches, generer_ollama, normaliser, marque
    video_context=contexte_video(video_context)
    windows = audit_batches(segments, max_chars=4800, max_segments=24)
    comparisons=planifier_comparaisons(segments,windows,model,url,log,stop,video_context,cache_dir,force)
    jobs=[(w,) for w in windows]+comparisons
    memories=[]
    log(f'IA : {len(windows)} lectures locales integrales et {len(comparisons)} comparaisons ciblees. Plan fixe : {len(jobs)} taches, deux tentatives maximum par tache.')
    for number,job in enumerate(jobs,1):
        checkpoint(stop)
        offered = {i for a,b in job for i in range(a,b)}
        visible=set(offered)
        for a,b in job:
            visible.update(i for i in range(max(0,a-4),a) if segments[i]['file_id']==segments[a]['file_id'])
            visible.update(i for i in range(b,min(len(segments),b+4)) if segments[i]['file_id']==segments[b-1]['file_id'])
        lines = [f'{i} | RUSH {segments[i]["file_id"]+1} | {segments[i]["start"]:.3f} --> {segments[i]["end"]:.3f} | {segments[i]["text"]}' for i in sorted(visible)]
        cuts = dict(kept=[], removed=[])
        if cut_context:cuts=coupes_pertinentes(cut_context,segments,job)
        prompt = '''Tu es le monteur éditorial d'une vidéo gaming francophone. Audit LOCAL, tu ne vois et n'entends PAS les médias. Les transcriptions peuvent contenir des erreurs. Tu proposes seulement, aucune suppression automatique.
Lis TOUT le texte fourni, chaque phrase, dans l'ordre des indices (rushs ordonnés, secondes SOURCE). Compare le SENS et l'intention, pas seulement les mots ou les débuts de phrase.
MISSION PRIORITAIRE :
1. IDEES REPETEES : même information déjà donnée, reformulée avec d'autres mots, après un aparté ou dans un autre rush. Cite les deux passages. Explique précisément l'idée commune et pourquoi le second n'ajoute rien. Un même thème avec une information nouvelle n'est pas un doublon. Indique le passage redondant à retirer ; conserve la formulation la plus complète. related_index peut être AVANT ou APRES i.
2. PHRASES INACHEVEES : essais abandonnés, hésitations, reprise puis version complète, même avec changement de sujet/pronom. Ne confonds pas une phrase découpée en deux segments Whisper : si le suivant la complète normalement, aucun problème. Signale chaque essai inutile séparément, conserve la bonne prise.
3. HORS SUJET / HORS VIDEO : apartés, remarques de tournage, digressions sans apport au récit, problèmes de parole. Déduis le sujet du contexte global fourni ; justifie la rupture. Pas besoin de la formule explicite « hors vidéo ». Une blague volontaire peut avoir un intérêt : si doute, certainty=possible et explique-le.
4. Tout autre défaut éditorial concret : il doit correspondre à un contenu réellement inutile selon l'intention de l'auteur. Pas de quota, aucune obligation de trouver un défaut. Ne signale pas chaque phrase ordinaire. Le mode détaillé autorise le doute sur un défaut réel, il ne transforme pas le gameplay spontané en défaut narratif.
CADRE GAMEPLAY : les spectateurs suivent une personne en train de jouer, pas un scénario récité. Un retour sur une activité, une annonce de progression (« tout a fini de cuire »), du craft pendant une attente, un changement de petite tâche, une réflexion ou une découverte incertaine peuvent être utiles. Par défaut, les conserver. Ne déduis JAMAIS une mauvaise transition, une action visuelle interrompue ou un raccord défectueux à partir des seules limites de transcription ou des coupes audio. Tu ne vois pas les images. L'absence de transition verbale, une phrase spontanée peu élégante, une hésitation de découverte et le manque de contexte visuel ne sont PAS à eux seuls des motifs de suppression. Un passage partiellement transcrit ou suivi d'une coupe ne prouve pas une prise abandonnée.
Une idée déjà mentionnée mais maintenant réalisée, confirmée ou mise à jour apporte un progrès, pas un doublon. « Je mets le minerai à cuire », puis craft d'une pioche, puis « tout a fini de cuire » : étapes utiles d'une même session, aucun défaut. « Je ne sais pas si cette recette marche, on va tester » : découverte utile, à conserver. « Donc on va peut-être... » abandonné puis recommencé reste un essai raté distinct d'une vraie réflexion de jeu.
EXEMPLE DE REPRISE : « donc on va peut-être... / donc je vais peut-être... / donc je vais arrêter pour aujourd'hui ». Les DEUX ESSAIS sont inutiles ; la dernière phrase est la bonne prise, à CONSERVER, pas une répétition d'idée. Un essai suspendu n'exprime pas encore l'idée complète. N'annote pas une bonne phrase simplement parce qu'elle suit des hésitations ou un aparté ; chaque signal doit porter sur son propre défaut. Une formule de fin de vidéo n'est pas hors sujet parce qu'elle ne parle plus du jeu.
EXEMPLE DE SENS : « La vente de minerais sera notre seule source de revenus » et plus tard « Pour gagner de l'argent, on se limitera à revendre les ressources extraites » répètent la même idée malgré des mots différents. En revanche, une nouvelle précision sur un prix ou une quantité apporte une information. Un simple rappel qui permet de comprendre une action nouvelle a une fonction narrative : explique le doute plutôt que d'affirmer une erreur.
TOUTES tes suggestions utilisent color=ROUGE, même incertaines. Un défaut textuel est une PROPOSITION, pas une décision. Tu peux conserver type pour distinguer repetition_idee, reprise_incomplete, hors_sujet, meta_narration, autre. Ne déclare pas une toux ou un événement visuel sans preuve.
Les COUPES indiquent quels intervalles sont gardés ou retirés. Une transcription hors des clips gardés reste du CONTEXTE : ne propose pas de la supprimer une deuxième fois. L'absence de transcription ne prouve pas une absence de parole ; les clips vides sont signalés séparément pour écoute.
Réponds JSON : {"marks":[{"i":12,"color":"ROUGE","type":"repetition_idee","reason":"Même information ... sans apport, comparer avec ...","evidence":"citation exacte du passage i","related_index":3,"related_evidence":"citation exacte du passage 3","certainty":"possible"}],"memory":"Observations éditoriales courtes et vérifiées"}.
Chaque evidence doit citer au moins 3 mots exacts, ou toute la phrase si plus courte. Les doublons d'idées exigent related_index ET related_evidence réels. N'invente aucun indice, parole ou événement. Raison concise de 80 caractères maximum, citations de 3 à 10 mots, memory de 200 caractères maximum. Une proposition par passage, sans la répéter.
''' + ('\nCOMPARAISON GLOBALE entre deux parties distantes : cherche les idées répétées et les essais repris entre les deux parties.\n' if len(job)>1 else '\nLECTURE COMPLETE : phrases inachevées, apartés, répétitions d’idées internes, avec leurs voisins.\n')
        prompt += '\nINTENTION DE MONTAGE FOURNIE PAR L’AUTEUR (prioritaire pour juger l’utilité, ne constitue pas une preuve d’événement) :\n'+video_context
        prompt += '\nIndices cibles à auditer : '+json.dumps(sorted(offered))+'. Les autres indices sont des voisins de CONTEXTE uniquement : ne les annote pas, mais lis-les pour comprendre les phrases et activités en cours.'
        prompt += '\nTRANSCRIPTION INTEGRALE DES BLOCS :\n' + '\n'.join(lines)
        prompt += '\nCOUPES SOURCE (kept = conservé, removed = déjà retiré) :\n' + json.dumps(cuts,ensure_ascii=False,separators=(',',':'))
        try:
            obj=demander_json(model,url,prompt,'marks',stop,log,cache_dir,force,nombre=2400)
        except InterruptedError:raise
        except Exception as ex:
            stop.ai_failed=True
            log(f'IA : echec lecture {number}/{len(jobs)} : {ex}. Audit partiel, aucune tache ajoutee.')
            continue
        for x in obj['marks']:
            if not isinstance(x,dict):continue
            idx = x.get('i')
            if not isinstance(idx,int) or isinstance(idx,bool) or idx not in offered:continue
            evidence = x.get('evidence','')
            actual = normaliser(segments[idx]['text'])
            quote = normaliser(evidence) if isinstance(evidence,str) else ''
            if not quote or quote not in actual or len(quote.split())<min(3,len(actual.split())):continue
            if cut_context and not any(idx in c['transcription_indices'] for c in cut_context['kept']):continue
            kind = str(x.get('type','autre'))[:40]
            color = str(x.get('color','ROUGE')).upper()
            related = x.get('related_index')
            if kind == 'repetition_idee' or color in ('BLEU','CYAN'):
                if not isinstance(related,int) or isinstance(related,bool) or related == idx or related not in visible:continue
                if color=='CYAN' and segments[related]['file_id']==segments[idx]['file_id']:continue
                if kind == 'repetition_idee':
                    rq = x.get('related_evidence','')
                    rq = normaliser(rq) if isinstance(rq,str) else ''
                    other = normaliser(segments[related]['text'])
                    if not rq or rq not in other or len(rq.split())<min(3,len(other.split())):continue
            elif not isinstance(related,int) or related not in visible or related == idx:
                related = None
            certainty = 'clear' if x.get('certainty')=='clear' or (not detailed and x.get('certainty')!='possible') else 'possible'
            if certainty=='possible' and not detailed:continue
            marque(marks,idx,'ROUGE','IA : '+str(x.get('reason','Passage à revoir')),'ollama',
                   apparentement=related,preuve=evidence,preuve_liee=x.get('related_evidence',''),
                   type=kind,certainty=certainty,audit_red=True,categorie_origine=color)
        if isinstance(obj.get('memory'),str):memories.append(obj['memory'])
        log(f'IA Ollama : lecture/comparaison {number}/{len(jobs)} terminée · {len(offered)} phrases intégrales')
    verifier_propositions(segments,marks,model,url,log,stop,video_context,cache_dir,force)
    return '\n'.join(memories)
