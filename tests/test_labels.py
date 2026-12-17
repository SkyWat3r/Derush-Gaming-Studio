"""Regression for the label2 method manually validated in Premiere by the user."""
import sys,tempfile,unittest
from pathlib import Path
import xml.etree.ElementTree as ET
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from strict_engine import annotate_official,PREMIERE_LABELS
from premiere_xml import export_xml

class Labels(unittest.TestCase):
    def test_neutral_overrides_inherited_color_and_retakes_override_humor(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);src=root/'base.xml';dest=root/'out.xml'
            meta=dict(path=str(root/'rush.mp4'),duration=4,fps=30,width=64,height=64,channels=2,audio_count=1)
            export_xml(src,[meta],[dict(file_id=0,start=0,end=4)],[])
            tree=ET.parse(src)
            for c in tree.findall('.//clipitem'):
                ET.SubElement(ET.SubElement(c,'labels'),'label2').text='Violet'
            tree.write(src,encoding='utf-8')
            marks=[dict(file_id=0,start=1,end=2,couleur='VIOLET'),dict(file_id=0,start=1,end=2,couleur='ROUGE')]
            annotate_official(src,dest,[meta],marks)
            for tr in ET.parse(dest).findall('.//sequence/media/video/track')+ET.parse(dest).findall('.//sequence/media/audio/track'):
                self.assertEqual([c.findtext('labels/label2') for c in tr.findall('clipitem')],['Iris','Rose','Iris'])
    def test_all_categories_on_linked_video_and_three_audio_tracks(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            meta=dict(path=str(root/'rush.mp4'),duration=20,fps=60,width=64,height=64,channels=2,audio_count=3)
            src=root/'base.xml';dest=root/'colored.xml'
            export_xml(src,[meta],[dict(file_id=0,start=0,end=10)],[])
            marks=[dict(file_id=0,start=i+1,end=i+2,couleur=cat) for i,cat in enumerate(PREMIERE_LABELS)]
            annotate_official(src,dest,[meta],marks,colors=True,markers=False)
            tree=ET.parse(dest)
            for track in tree.findall('.//sequence/media/video/track')+tree.findall('.//sequence/media/audio/track'):
                clips=track.findall('clipitem')
                self.assertEqual([c.findtext('labels/label2') for c in clips], ['Iris',*PREMIERE_LABELS.values(),'Iris'])
                self.assertFalse(track.findall('.//labels/label'))
                self.assertEqual(sum(int(c.findtext('out'))-int(c.findtext('in')) for c in clips),600)
                self.assertEqual(int(clips[0].findtext('in')),0)
                self.assertEqual(int(clips[-1].findtext('out')),600)
            self.assertEqual(len(tree.findall('.//sequence')),1)
            self.assertFalse(tree.findall('.//clipitem/sequence'))
            self.assertFalse(tree.findall('.//marker'))
            byid={c.get('id'):c for c in tree.findall('.//clipitem')}
            for clip in byid.values():
                for link in clip.findall('link'):
                    other=byid[link.findtext('linkclipref')]
                    self.assertEqual(clip.findtext('labels/label2'),other.findtext('labels/label2'))
                    self.assertEqual(clip.findtext('start'),other.findtext('start'))
                    self.assertEqual(clip.findtext('end'),other.findtext('end'))

    def test_colors_off_does_not_add_labels_or_split(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);src=root/'base.xml';dest=root/'plain.xml'
            meta=dict(path=str(root/'rush.mp4'),duration=10,fps=30,width=64,height=64,channels=2,audio_count=1)
            export_xml(src,[meta],[dict(file_id=0,start=0,end=10)],[])
            annotate_official(src,dest,[meta],[dict(file_id=0,start=1,end=2,couleur='ROUGE')],colors=False)
            tree=ET.parse(dest)
            self.assertFalse(tree.findall('.//labels'))
            self.assertEqual(len(tree.findall('.//sequence/media/video/track/clipitem')),1)

if __name__=='__main__':unittest.main()
