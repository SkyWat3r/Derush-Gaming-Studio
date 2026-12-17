"""Explicit source-stream isolation and Premiere stereo tracks, without changing MP4s."""
import copy
import hashlib
import json
import math
import wave
import uuid
from pathlib import Path
from run_control import checkpoint
import xml.etree.ElementTree as ET
from premiere_xml import txt,rate,path_url
from strict_engine import read_timeline,fps_of


def extract_tracks(src,folder,duration,log,stop,force=False):
    import av
    import numpy as np
    src=Path(src);s=src.stat()
    key=hashlib.sha256(f'{src.resolve()}|{s.st_size}|{s.st_mtime_ns}|pcm16-align-v1'.encode()).hexdigest()[:20]
    folder=Path(folder)/key;folder.mkdir(parents=True,exist_ok=True)
    manifest=folder/'pistes.json'
    if manifest.exists() and not force:
        data=json.loads(manifest.read_text(encoding='utf-8'))
        if all(Path(x['path']).exists() for x in data):return data
    result=[]
    with av.open(str(src)) as c: count=len(c.streams.audio)
    for k in range(count):
        checkpoint(stop)
        dest=folder/f'{src.stem}_piste_{k+1:02}.wav';temp=dest.with_suffix('.partial.wav')
        log(f'Audio : extraction séparée piste {k+1}/{count}')
        try:
            with av.open(str(src)) as c:
                stream=c.streams.audio[k];sr=stream.rate or 48000
                channels=len(stream.layout.channels)
                if channels not in (1,2):raise ValueError('Extraction audio : seuls mono et stéréo sont pris en charge.')
                layout='mono' if channels==1 else 'stereo'
                resampler=av.AudioResampler(format='s16',layout=layout,rate=sr)
                v=c.streams.video[0]
                origin=float(v.start_time*v.time_base) if v.start_time is not None else 0
                cursor=0;total=0;power=0.;peak=0;target=math.ceil(duration*sr)
                with wave.open(str(temp),'wb') as w:
                    w.setnchannels(channels);w.setsampwidth(2);w.setframerate(sr)
                    def silence(n):
                        while n>0:
                            chunk=min(n,sr);w.writeframesraw(bytes(chunk*channels*2));n-=chunk
                    def consume(fr):
                        nonlocal cursor,total,power,peak
                        x=fr.to_ndarray().reshape(-1,channels)
                        position=round((float(fr.pts*fr.time_base)-origin)*sr) if fr.pts is not None else cursor
                        if position>cursor:
                            silence(min(position,target)-cursor);cursor=min(position,target)
                        x=x[max(0,cursor-position):max(0,cursor-position)+max(0,target-cursor)]
                        if not x.size:return
                        w.writeframesraw(x.astype('<i2',copy=False).tobytes());cursor+=len(x)
                        y=x.astype(np.float64);power+=float(np.sum(y*y));total+=x.size;peak=max(peak,int(np.max(np.abs(y))))
                    for frame in c.decode(audio=k):
                        checkpoint(stop)
                        for fr in resampler.resample(frame):consume(fr)
                    for fr in resampler.resample(None):consume(fr)
                    silence(max(0,target-cursor))
            temp.replace(dest)
            result.append(dict(path=str(dest.resolve()),track=k+1,channels=channels,sample_rate=sr,
                rms=math.sqrt(power/max(1,total))/32768,peak=peak/32768))
        finally:temp.unlink(missing_ok=True)
    manifest.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    return result


def route_audio(source,dest,infos,tracks):
    """Use Auto-Editor's actual Premiere stereo-pair encoding, with isolated WAV sources.

    FCP7 stores a stereo track as two channel entries. Premiere groups the pair
    via explodedTracks/totalExplodedTrackCount/currentExplodedTrackIndex.
    A single stereo clip entry is NOT the same encoding and was dropped on import.
    """
    tree,ranges,fps,duration=read_timeline(source,infos);seq=tree.find('.//sequence')
    audio=seq.find('./media/audio')
    if audio is None:audio=ET.SubElement(seq.find('media'),'audio')
    for child in list(audio):audio.remove(child)
    tree.getroot().set('version','5')
    seq.set('explodedTracks','true')
    txt(audio,'numOutputChannels',2)
    fmt=ET.SubElement(audio,'format');sc=ET.SubElement(fmt,'samplecharacteristics')
    txt(sc,'depth',16);txt(sc,'samplerate',48000)
    n=max((len(group) for group in tracks),default=0)
    slots={}
    for k in range(n):
        channels=max(group[k]['channels'] for group in tracks if len(group)>k)
        for ch in range(channels):
            track=ET.SubElement(audio,'track',{'totalExplodedTrackCount':str(channels),
                'premiereTrackType':'Stereo' if channels==2 else 'Mono',
                'currentExplodedTrackIndex':str(ch)})
            slots[k,ch]=(len(slots)+1,track)
    for f in tree.findall('.//file'):
        for a in list(f.findall('media/audio')):f.find('media').remove(a)
    used=set()
    for vi,(video,rng) in enumerate(zip(seq.findall('./media/video/track/clipitem'),ranges),1):
        for link in list(video.findall('link')):video.remove(link)
        linked=[('video',1,vi,video,None)]
        fi=rng['file_id'];source_rate=fps_of(video) if video.find('rate') is not None else fps_of(seq)
        source_duration=round(infos[fi]['duration']*float(source_rate))
        if video.find('duration') is None:txt(video,'duration',source_duration)
        for k,track in enumerate(tracks[fi]):
            for ch in range(track['channels']):
                trackindex,outtrack=slots[k,ch]
                clipindex=len(outtrack.findall('clipitem'))+1
                clip=ET.SubElement(outtrack,'clipitem',{'id':f'isolated-{k}-{ch}-{video.get("id")}','premiereChannelType':'stereo' if track['channels']==2 else 'mono'})
                txt(clip,'name',f'{Path(infos[fi]["path"]).stem} · piste {k+1}')
                txt(clip,'enabled','TRUE');txt(clip,'duration',source_duration);rate(clip,source_rate)
                for key in ('start','end','in','out'):txt(clip,key,video.findtext(key))
                ident=f'isolated-file-{fi}-{k}';file=ET.SubElement(clip,'file',{'id':ident})
                if ident not in used:
                    used.add(ident);txt(file,'name',Path(track['path']).name);txt(file,'pathurl',path_url(track['path']))
                    tc=ET.SubElement(file,'timecode');txt(tc,'string','00:00:00:00');txt(tc,'displayformat','NDF');rate(tc,source_rate)
                    rate(file,source_rate);txt(file,'duration',source_duration)
                    media=ET.SubElement(file,'media');a=ET.SubElement(media,'audio')
                    sc=ET.SubElement(a,'samplecharacteristics');txt(sc,'depth',16);txt(sc,'samplerate',track['sample_rate'])
                    txt(a,'channelcount',track['channels'])
                st=ET.SubElement(clip,'sourcetrack');txt(st,'mediatype','audio');txt(st,'trackindex',ch+1)
                for labels in video.findall('labels'):clip.append(copy.deepcopy(labels))
                linked.append(('audio',trackindex,clipindex,clip,k+1))
        for _,_,_,c,_ in linked:
            for kind,index,clipindex,other,groupindex in linked:
                link=ET.SubElement(c,'link');txt(link,'linkclipref',other.get('id'));txt(link,'mediatype',kind)
                txt(link,'trackindex',index);txt(link,'clipindex',clipindex)
                if groupindex is not None:txt(link,'groupindex',groupindex)
    for _,track in slots.values():
        txt(track,'enabled','TRUE');txt(track,'locked','FALSE')
    # Distinguish the corrected sequence and its clip IDs from earlier imports.
    seq.find('name').text='DERUSH FINAL - pistes OBS'
    prefix='dgs-'+uuid.uuid4().hex[:12]+'-'
    for element in tree.getroot().iter():
        if element.get('id'):element.set('id',prefix+element.get('id'))
        if element.tag=='linkclipref':element.text=prefix+element.text
    tree.write(dest,encoding='utf-8',xml_declaration=True)
    return duration


def speech_ranges(wav,cache,log,stop,force=False):
    """Silero speech detection, independent of Whisper text and Ollama categories."""
    from faster_whisper.audio import decode_audio
    from faster_whisper.vad import get_speech_timestamps,VadOptions
    wav=Path(wav);s=wav.stat()
    key=hashlib.sha256(f'{wav.resolve()}|{s.st_size}|{s.st_mtime_ns}|silero-v1'.encode()).hexdigest()[:20]
    cache=Path(cache)/(key+'_parole.json')
    if cache.exists() and not force:return json.loads(cache.read_text(encoding='utf-8'))
    log('Détection de parole sur la piste micro (Silero)')
    checkpoint(stop)
    samples=decode_audio(str(wav),sampling_rate=16000)
    detected=get_speech_timestamps(samples,VadOptions(min_silence_duration_ms=100,speech_pad_ms=0),sampling_rate=16000)
    checkpoint(stop)
    ranges=[(s['start']/16000,s['end']/16000) for s in detected]
    if not ranges:raise ValueError('Aucune parole détectée : vérifier la piste micro. Aucun montage vide ne sera exporté.')
    cache.write_text(json.dumps(ranges),encoding='utf-8');return ranges


def pause_cuts(speech,duration,minimum=1.5,padding=.15):
    """Only gaps >= minimum on the source clock, retaining padding on BOTH sides."""
    if minimum<=0 or padding<0:raise ValueError('Durée de pause ou marge invalide')
    merged=[]
    for a,b in sorted((max(0,a),min(duration,b)) for a,b in speech):
        if b<=a:continue
        if merged and a<=merged[-1][1]:merged[-1]=(merged[-1][0],max(b,merged[-1][1]))
        else:merged.append((a,b))
    result=[];end=0.
    for a,b in merged+[(duration,duration)]:
        if a-end>=minimum:
            lo=end+padding if end>0 else 0
            hi=a-padding if a<duration else duration
            if hi>lo:result.append((lo,hi))
        end=b
    return result
