"""Official Auto-Editor XML is the authority; never infer its cuts from audio."""
import copy
import hashlib
import json
import re
import subprocess
import threading
from collections import deque
from fractions import Fraction
from pathlib import Path
from run_control import checkpoint
from urllib.parse import unquote, urlparse
import xml.etree.ElementTree as ET

# labels/label2 validated by the user in Premiere Pro with TEST DGS 1.
# These are Premiere palette names, not arbitrary RGB values.
PREMIERE_LABELS = {'ROUGE':'Rose', 'BLEU':'Blue', 'JAUNE':'Yellow',
                   'VERT':'Green', 'VIOLET':'Violet', 'ORANGE':'Mango', 'CYAN':'Cerulean'}
NEUTRAL_LABEL='Iris'
NEUTRAL_HEX='#004B67'


def run_process(args, log, stop):
    checkpoint(stop)
    log(subprocess.list2cmdline([str(x) for x in args]))
    proc = subprocess.Popen([str(x) for x in args], stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace',
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    tail=deque(maxlen=8)
    def drain():
        for line in proc.stdout:
            clean=re.sub(r'\x1b\[[0-?]*[ -/]*[@-~]','',line).strip()
            if clean:
                tail.append(clean);log(clean)
    reader = threading.Thread(target=drain, daemon=True)
    reader.start()
    try:
        while proc.poll() is None:
            if stop.wait(.1):
                proc.kill()
                raise InterruptedError('Annulé')
        reader.join()
        if proc.returncode:
            raise RuntimeError(f'Auto-Editor : code {proc.returncode}. '+ '\n'.join(tail))
    finally:
        if proc.poll() is None: proc.kill()
        proc.wait()
        reader.join(timeout=2)
        proc.stdout.close()


def official(rushes, exe, cache, threshold, margin, log, stop, force=False):
    exe = Path(exe).resolve()
    if not exe.is_file(): raise FileNotFoundError('Auto-Editor introuvable : '+str(exe))
    def signature(p):
        p = Path(p).resolve(); s = p.stat()
        return [str(p), s.st_size, s.st_mtime_ns]
    key = hashlib.sha256(json.dumps(['premiere-v2', signature(exe),
        [signature(p) for p in rushes], threshold, margin]).encode()).hexdigest()[:24]
    dest = Path(cache)/(key+'.xml')
    if dest.exists() and not force:
        try:
            ET.parse(dest)
            log('Auto-Editor : XML officiel en cache')
            return dest
        except ET.ParseError: dest.unlink()
    temp = dest.with_name(key+'.partial.xml')
    try:
        if len(rushes)>1:
            parts=[official([src],exe,cache,threshold,margin,log,stop,force=force) for src in rushes]
            merge_official(parts,temp)
        else:
            run_process([exe, *rushes, '--edit', f'audio:threshold={threshold}',
                         '--margin', f'{margin}s', '--export', 'premiere', '--output', temp,
                         '--progress','ascii',
                         *(['--no-cache'] if force else [])], log, stop)
        ET.parse(temp)
        temp.replace(dest)
    finally:
        temp.unlink(missing_ok=True)
    return dest


def merge_official(parts,dest):
    """Assemble official single-source timelines without changing source in/out frames.

    Mixed-rate placement is rounded only at the destination frame grid. No smoothing.
    This also avoids requiring Auto-Editor's licensed multi-source exporter.
    """
    trees=[ET.parse(p) for p in parts]
    root=copy.deepcopy(trees[0].getroot());seq=root.find('.//sequence');target_fps=fps_of(seq)
    for track in seq.findall('./media/video/track')+seq.findall('./media/audio/track'):
        for clip in list(track.findall('clipitem')):track.remove(clip)
    elapsed=Fraction(0)
    for n,tree in enumerate(trees):
        source=copy.deepcopy(tree.find('.//sequence'));src_fps=fps_of(source)
        for el in source.iter():
            if el.get('id'):el.set('id',f'r{n}-'+el.get('id'))
            if el.tag=='linkclipref':el.text=f'r{n}-'+el.text
        for kind in ('video','audio'):
            container=seq.find('./media/'+kind)
            if container is None:container=ET.SubElement(seq.find('media'),kind)
            for ti,track in enumerate(source.findall('./media/'+kind+'/track')):
                tracks=container.findall('track')
                while len(tracks)<=ti:tracks.append(ET.SubElement(container,'track'))
                target=tracks[ti]
                for clip in track.findall('clipitem'):
                    for key in ('start','end'):
                        clip.find(key).text=str(round((elapsed+Fraction(clip.findtext(key))/src_fps)*target_fps))
                    if clip.find('rate') is None:clip.append(copy.deepcopy(source.find('rate')))
                    target.append(clip)
        elapsed+=Fraction(source.findtext('duration','0'))/src_fps
    seq.find('duration').text=str(round(elapsed*target_fps))
    seq.find('name').text='Dérush strict · rushs ordonnés'
    # Link clipindex must describe its new position in the combined tracks.
    index={}
    for kind in ('video','audio'):
        for ti,track in enumerate(seq.findall('./media/'+kind+'/track'),1):
            for ci,c in enumerate(track.findall('clipitem'),1):index[c.get('id')]=(ti,ci)
    for link in seq.findall('.//link'):
        if link.findtext('linkclipref') in index:
            for k,v in zip(('trackindex','clipindex'),index[link.findtext('linkclipref')]):
                if link.find(k) is not None:link.find(k).text=str(v)
    ET.ElementTree(root).write(dest,encoding='utf-8',xml_declaration=True)


def fps_of(el):
    rate = el.find('rate')
    if rate is None: raise ValueError('Cadence absente du XML officiel')
    fps = Fraction(rate.findtext('timebase'))
    return fps*Fraction(1000,1001) if rate.findtext('ntsc') == 'TRUE' else fps


def read_timeline(path, infos):
    tree = ET.parse(path); seq = tree.find('.//sequence'); fps = fps_of(seq)
    definitions = {f.get('id'):f for f in tree.findall('.//file') if f.find('pathurl') is not None}
    clips = []
    for clip in seq.findall('./media/video/track/clipitem'):
        f = definitions[clip.find('file').get('id')]
        raw = unquote(f.findtext('pathurl'))
        if raw.startswith('file:'):
            raw = urlparse(raw).path
            if len(raw)>2 and raw[0]=='/' and raw[2]==':': raw=raw[1:]
        fi = next((i for i,m in enumerate(infos) if Path(m['path']).resolve()==Path(raw).resolve()), None)
        if fi is None: raise ValueError('Source XML inconnue : '+raw)
        # Auto-Editor stores source offsets in its timeline timebase.
        src_fps=fps_of(clip) if clip.find('rate') is not None else fps
        clips.append({'file_id':fi,'start':float(Fraction(clip.findtext('in'))/src_fps),
                      'end':float(Fraction(clip.findtext('out'))/src_fps)})
    return tree, clips, float(fps), int(seq.findtext('duration','0'))/float(fps)


def annotate_official(source, dest, infos, annotations, colors=True, markers=False):
    """Split all linked A/V tracks on the SAME timeline frames. Keep official media metadata."""
    tree, ranges, fps, duration = read_timeline(source, infos)
    seq = tree.find('.//sequence')
    video = seq.findall('./media/video/track/clipitem')
    boundaries = set(); events = []
    for mark in annotations:mark['timeline_sec']=None
    for c,r in zip(video,ranges):
        a,b = int(c.findtext('start')),int(c.findtext('end'))
        for mark in annotations:
            if mark['file_id'] != r['file_id']: continue
            lo,hi = max(r['start'],mark['start']), min(r['end'],mark['end'])
            if hi <= lo: continue
            scale=(b-a)/(r['end']-r['start'])
            x=max(a,min(b, a+round((lo-r['start'])*scale)))
            y=max(a,min(b, a+round((hi-r['start'])*scale)))
            if x>=y: continue
            if mark['timeline_sec'] is None:mark['timeline_sec']=x/fps
            if mark.get('certainty')=='possible' and not mark.get('audit_red'):continue
            events.append((x,y,mark['couleur']))
            boundaries.update((x,y))
    priority = ['ROUGE','VIOLET','JAUNE','VERT','BLEU','ORANGE','CYAN']
    if colors:
        replacements={}; allparts=[]
        for track in seq.findall('./media/video/track')+seq.findall('./media/audio/track'):
            old=list(track.findall('clipitem')); new=[]
            for clip in old:
                a,b=int(clip.findtext('start')),int(clip.findtext('end'))
                si,so=int(clip.findtext('in')),int(clip.findtext('out'))
                points=[a]+sorted(x for x in boundaries if a<x<b)+[b]
                ids=[]
                for n,(x,y) in enumerate(zip(points,points[1:])):
                    part=copy.deepcopy(clip); ident=clip.get('id')+f'-s{n}'
                    ids.append((x,y,ident)); part.set('id',ident)
                    for key,val in [('start',x),('end',y),('in',si+round((x-a)*(so-si)/(b-a))),
                                    ('out',si+round((y-a)*(so-si)/(b-a)))]: part.find(key).text=str(val)
                    cats={cat for lo,hi,cat in events if lo<=x and y<=hi}
                    cat=next((cat for cat in priority if cat in cats),None)
                    if cat:
                        part.find('name').text=f'[DGS:{cat}] '+part.findtext('name','')
                    for labels in list(part.findall('labels')):part.remove(labels)
                    labels=ET.SubElement(part,'labels')
                    ET.SubElement(labels,'label2').text=PREMIERE_LABELS[cat] if cat else NEUTRAL_LABEL
                    new.append(part); allparts.append((part,x,y))
                replacements[clip.get('id')]=ids
                track.remove(clip)
            for part in reversed(new): track.insert(0,part)
        index={}
        for media in ('video','audio'):
            for ti,track in enumerate(seq.findall('./media/'+media+'/track'),1):
                for ci,c in enumerate(track.findall('clipitem'),1): index[c.get('id')]=(ti,ci)
        for part,x,y in allparts:
            for link in list(part.findall('link')):
                target=next((ident for a,b,ident in replacements.get(link.findtext('linkclipref'),[]) if a==x and b==y),None)
                if target:
                    link.find('linkclipref').text=target
                    for k,v in zip(('trackindex','clipindex'),index[target]):
                        if link.find(k) is not None: link.find(k).text=str(v)
                else: part.remove(link)
    if markers:
        for mark in annotations:
            if mark.get('timeline_sec') is None: continue
            el=ET.SubElement(seq,'marker')
            prefix='[À VÉRIFIER] ' if mark.get('certainty')=='possible' else ''
            for k,v in [('name',prefix+'['+mark['couleur']+'] '+mark['text'][:70]),('comment',mark['raison']),
                        ('in',round(mark['timeline_sec']*fps)),('out',-1)]: ET.SubElement(el,k).text=str(v)
    seen=set()
    for f in tree.findall('.//file'):
        ident=f.get('id')
        if ident in seen:
            for child in list(f):f.remove(child)
        elif f.find('pathurl') is not None:seen.add(ident)
    tree.write(dest,encoding='utf-8',xml_declaration=True)
    return duration
