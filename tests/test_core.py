import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from pipeline import parser_v1,fusionner,soustraire
from analyse_ia import detection_regles
from premiere_xml import export_xml,path_url

class Tests(unittest.TestCase):
    def test_v1(self):
        src={'version':'1','timebase':'30/1','source':'video.mp4',
             'chunks':[[0,30,1],[30,60,0],[60,150,1],[150,180,99999]]}
        self.assertEqual(parser_v1(src),[(0,1),(2,5)])

    def test_ranges(self):
        self.assertEqual(fusionner([(0,1),(.99,2),(3,5)]),[(0,2),(3,5)])
        self.assertEqual(soustraire([(0,5)],[(1,2),(3,4)]),[(0,1),(2,3),(4,5)])

    def test_flags_cross_rush(self):
        text='On va chercher cette base sous le village parce que la map est énorme et on ne la retrouve pas'
        segs=[{'start':5,'end':13,'text':text,'file_id':0},
              {'start':18,'end':20,'text':'Oh les gars regardez ça !','file_id':1},
              {'start':55,'end':64,'text':text,'file_id':2}]
        marks=detection_regles(segs)
        self.assertTrue(any(m['couleur']=='BLEU' for m in marks[2]))
        self.assertTrue(any(m['couleur']=='JAUNE' for m in marks[1]))

    def test_xml_multirush(self):
        with tempfile.TemporaryDirectory() as t:
            f=[{'path':str(Path(t)/f'{k}.mp4'),'duration':20,'fps':30.,'width':1920,'height':1080,'channels':2} for k in range(2)]
            clips=[{'file_id':0,'start':0,'end':5},{'file_id':1,'start':2,'end':8}]
            marks=[{'file_id':0,'start':1,'text':'test','couleur':'JAUNE','raison':'avant'},
                   {'file_id':1,'start':4,'text':'autre rush','couleur':'CYAN','raison':'suite'}]
            p=Path(t)/'out.xml'
            duration=export_xml(p,f,clips,marks,markers=True)
            root=ET.parse(p).getroot()
            self.assertEqual(len(root.findall('.//media/video/track/clipitem')),2)
            self.assertEqual(len(root.findall('.//media/audio/track/clipitem')),2)
            self.assertEqual(len(root.findall('.//sequence/marker')),2)
            self.assertAlmostEqual(duration,11.,places=2)
            self.assertEqual(marks[1]['timeline_sec'],7.)
            self.assertTrue(root.findall('.//pathurl'))

    def test_windows_url(self):
        self.assertEqual(path_url(r'C:\Users\Demo\Mon Rush.mp4'), 'file://localhost/C:/Users/Demo/Mon%20Rush.mp4')

if __name__=='__main__':unittest.main()
