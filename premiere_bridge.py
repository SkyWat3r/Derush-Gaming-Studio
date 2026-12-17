"""Generate a supported ExtendScript subclip workflow, without invented XML labels."""
import json
from fractions import Fraction
from pathlib import Path
from strict_engine import read_timeline

def generate_script(xml, infos, output):
    tree, clips, fps, duration=read_timeline(xml,infos)
    rows=[]
    for el,clip in zip(tree.findall('.//sequence/media/video/track/clipitem'),clips):
        name=el.findtext('name','')
        color=name.split(']')[0][5:] if name.startswith('[DGS:') else ''
        rows.append(dict(path=infos[clip['file_id']]['path'],name=name,
            start=str(round(Fraction(str(clip['start']))*254016000000)),
            end=str(round(Fraction(str(clip['end']))*254016000000)),color=color))
    # Palette slots are configurable in Premiere Preferences > Labels.
    script='var DGS_ROWS='+json.dumps(rows,ensure_ascii=True)+';\n'
    script+='''
(function () {
    if (!app.project) { throw new Error("Ouvrez un projet Premiere vide."); }
    var root=app.project.rootItem;
    var bin=root.createBin("DGS libelles " + new Date().getTime());
    if (!bin) { throw new Error("Impossible de creer le chutier."); }
    var labels={ROUGE:6, BLEU:9, JAUNE:15, VERT:13, VIOLET:0, ORANGE:7, CYAN:4};
    var sources={}, items=[];
    function find(parent,path) {
        for(var n=0;n<parent.children.numItems;n++) {
            var item=parent.children[n];
            if(item.getMediaPath && item.getMediaPath().replace(/\\\\/g,"/").toLowerCase()===path.replace(/\\\\/g,"/").toLowerCase()) return item;
            if(item.type===2) {var nested=find(item,path);if(nested)return nested;}
        }
        return null;
    }
    for(var i=0;i<DGS_ROWS.length;i++) {
        var row=DGS_ROWS[i], source=sources[row.path];
        if(!source) {
            source=find(root,row.path);
            if(!source) {app.project.importFiles([row.path],true,bin,false);source=find(bin,row.path);}
            if(!source)throw new Error("Media introuvable: "+row.path);
            sources[row.path]=source;
        }
        var sub=source.createSubClip(row.name,row.start,row.end,0,1,1);
        if(!sub)throw new Error("Echec sous-clip "+i);
        sub.moveBin(bin);
        if(labels.hasOwnProperty(row.color)) {
            sub.setColorLabel(labels[row.color]);
            if(sub.getColorLabel()!==labels[row.color])throw new Error("Libelle non applique: "+i);
        }
        items.push(sub);
    }
    var seq=app.project.createNewSequenceFromClips("DGS couleurs - a verifier",items,bin);
    if(!seq)throw new Error("Creation de sequence impossible");
    alert("Sequence coloree creee. Verifiez les couleurs, les pistes audio et les coupes avant utilisation. La timeline XML de reference reste disponible.");
})();
'''
    dest=Path(output)/'APPLIQUER_COULEURS.jsx';dest.write_text(script,encoding='utf-8');return dest
