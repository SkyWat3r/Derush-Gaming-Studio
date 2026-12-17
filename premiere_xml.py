"""Générateur autonome FCP7 XML, sans réencodage ni licence d'export Premiere."""
from __future__ import annotations
from fractions import Fraction
from pathlib import Path
from urllib.parse import quote
import xml.etree.ElementTree as ET
from analyse_ia import COULEURS, timecode

# Valeurs utilisées par certaines versions de Premiere. Le FCP7 XML n'a pas de
# standard interopérable garantissant les couleurs : les noms sont toujours préfixés.
PPRO_COLOR = {'ROUGE':4288190458,'BLEU':4281740498,'JAUNE':4294954555,
              'VERT':4282569842,'VIOLET':4286141121,'ORANGE':4291649613,
              'CYAN':4281647602}


def txt(parent, name, value):
    el = ET.SubElement(parent, name)
    el.text = str(value)
    return el


def rate(parent, fps):
    frac = Fraction(fps).limit_denominator(1001)
    # Les plus courantes cadences NTSC, sinon cadence entière.
    for num in (24000, 30000, 60000, 120000):
        if abs(float(frac) - num / 1001) < .005:
            z = ET.SubElement(parent, 'rate')
            txt(z, 'timebase', num // 1000)
            txt(z, 'ntsc', 'TRUE')
            return
    z = ET.SubElement(parent, 'rate')
    txt(z, 'timebase', int(round(float(frac))))
    txt(z, 'ntsc', 'FALSE')


def path_url(p):
    p = str(p)
    if len(p) > 2 and p[1:3] == ':\\':
        # Path.as_uri Windows est valide, mais on supporte aussi les tests sous Linux.
        return 'file://localhost/' + quote(p.replace('\\','/'), safe='/:')
    return Path(p).absolute().as_uri()


def mettre_fichier(clip, meta, idx, used):
    f_id = f'file-{idx + 1}'
    el = ET.SubElement(clip,'file', {'id':f_id})
    if idx in used:
        return
    used.add(idx)
    txt(el,'name',Path(meta['path']).name)
    txt(el,'pathurl',path_url(meta['path']))
    rate(el,meta['fps'])
    txt(el,'duration',int(round(meta['duration']*meta['fps'])))
    media = ET.SubElement(el,'media')
    vid = ET.SubElement(media,'video')
    txt(vid,'duration',int(round(meta['duration']*meta['fps'])))
    sc = ET.SubElement(vid,'samplecharacteristics')
    rate(sc,meta['fps'])
    txt(sc,'width',meta['width']);txt(sc,'height',meta['height'])
    txt(sc,'anamorphic','FALSE');txt(sc,'pixelaspectratio','square')
    aud = ET.SubElement(media,'audio')
    txt(aud,'channelcount',min(meta['channels'], 2))


def export_xml(path, files, clips, marks, title='Derush Gaming', markers=False):
    if not clips:
        raise ValueError('Aucun clip gardé : réduis le seuil ou vérifie tes rushs.')
    fps = float(files[0]['fps'])
    root = ET.Element('xmeml', {'version':'4'})
    seq = ET.SubElement(root, 'sequence', {'id':'sequence-1'})
    txt(seq,'name',title)
    seq_duration = txt(seq,'duration',0)
    rate(seq,fps)
    tc = ET.SubElement(seq, 'timecode')
    rate(tc, fps)
    txt(tc, 'string', '00:00:00:00')
    txt(tc, 'frame', '0')
    txt(tc, 'displayformat', 'NDF')
    media = ET.SubElement(seq,'media')
    v = ET.SubElement(media,'video')
    fmt = ET.SubElement(v,'format')
    sample = ET.SubElement(fmt,'samplecharacteristics')
    rate(sample, fps)
    txt(sample,'width',files[0]['width']);txt(sample,'height',files[0]['height'])
    txt(sample,'anamorphic','FALSE');txt(sample,'pixelaspectratio','square')
    txt(sample,'fielddominance','none')
    video_track = ET.SubElement(v,'track')
    audio = ET.SubElement(media,'audio')
    # Première piste audio / mix principal : limite explicitée dans la documentation.
    audio_tracks = [ET.SubElement(audio,'track') for _ in range(max(m.get('audio_count',1) for m in files))]
    present = set()
    frame_cursor = 0
    placed = []
    for i,c in enumerate(clips):
        j = c['file_id']; meta = files[j]
        src_fps = float(meta['fps'])
        source_in = max(0,round(c['start']*src_fps))
        source_out = min(round(meta['duration']*src_fps),round(c['end']*src_fps))
        if source_out <= source_in:
            continue
        dur_frames = max(1,round((source_out-source_in) / src_fps * fps))
        start, end = frame_cursor, frame_cursor + dur_frames
        targets=[('video',video_track,0)]+[('audio',track,k) for k,track in enumerate(audio_tracks) if k<meta.get('audio_count',1)]
        ids=[f'{kind}-{k}-clip-{i+1}' for kind,track,k in targets]
        for (kind,track,k),ident in zip(targets,ids):
            clip = ET.SubElement(track,'clipitem', {'id':ident})
            txt(clip,'name',Path(meta['path']).name)
            txt(clip,'duration',round(meta['duration']*src_fps))
            rate(clip,src_fps)
            txt(clip,'start',start);txt(clip,'end',end)
            txt(clip,'in',source_in);txt(clip,'out',source_out)
            mettre_fichier(clip,meta,j,present)
            if kind == 'audio':
                txt(clip,'enabled','TRUE')
                track_elem = ET.SubElement(clip,'sourcetrack')
                txt(track_elem,'mediatype','audio');txt(track_elem,'trackindex',k+1)
            for (linked_kind,linked_track,linked_k),linked_id in zip(targets,ids):
                link=ET.SubElement(clip,'link');txt(link,'linkclipref',linked_id)
                txt(link,'mediatype',linked_kind);txt(link,'trackindex',linked_k+1)
        placed.append((j, source_in/src_fps,source_out/src_fps, start, end))
        frame_cursor=end
    seq_duration.text = str(frame_cursor)
    txt(video_track,'enabled','TRUE');txt(video_track,'locked','FALSE')
    for track in audio_tracks:
        txt(track,'enabled','TRUE');txt(track,'locked','FALSE')
    for mrk in marks:
        at = None
        for j,s,e,a,b in placed:
            if mrk['file_id'] == j and (s - .04 <= mrk['start'] <= e + .04):
                at = min(b-1,max(a, a+round((mrk['start']-s)*fps)))
                break
        if at is None:
            mrk['timeline_sec']=None
            continue
        mrk['timeline_sec']=round(at / fps, 3)
        if not markers:
            continue
        el = ET.SubElement(seq,'marker')
        txt(el,'name',f'[{mrk["couleur"]}] {mrk["text"][:70]}')
        desc = f'{mrk["raison"]} | Rush {mrk["file_id"]+1}: {timecode(mrk["start"])} | {Path(files[mrk["file_id"]]["path"]).name}'
        if mrk['couleur']=='JAUNE':
            desc += f' | Vérifier aussi la source à {timecode(max(0,mrk["start"]-10))}'
        txt(el,'comment',desc[:950])
        txt(el,'in',at);txt(el,'out',-1)
        txt(el,'pproColor',PPRO_COLOR[mrk['couleur']])
    ET.indent(root, space='  ')
    dest=Path(path);dest.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(root).write(str(dest),encoding='utf-8',xml_declaration=True)
    return frame_cursor/fps
