import os,sys,tempfile,time,json,unittest
from pathlib import Path
from unittest.mock import patch
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QFont
from app_v2 import Studio
import app_v2

class GUI(unittest.TestCase):
    def test_real_window_worker_and_report(self):
        application=QApplication.instance() or QApplication([])
        application.setStyle('Fusion');application.setStyleSheet(app_v2.STYLE);application.setFont(QFont('Segoe UI',10))
        with tempfile.TemporaryDirectory() as td,patch.object(app_v2,'SETTINGS',Path(td)/'settings.json'):
            window=Studio();window.show();application.processEvents()
            self.assertEqual(window.mode.currentIndex(),0)
            self.assertFalse(window.markers.isChecked())
            self.assertTrue(window.runbtn.isEnabled())
            self.assertFalse(window.pausebtn.isEnabled())
            self.assertTrue(window.config()['high_recall'])
            self.assertTrue(window.config()['chapters'])
            self.assertTrue(window.config()['review_markers'])
            self.assertFalse(window.config()['force_recompute'])
            self.assertIn('Gameplay et découverte',window.video_context.toPlainText())
            window.video_context.setPlainText('Gameplay découverte, garder mes essais et mes réflexions.')
            self.assertEqual(window.config()['video_context'],'Gameplay découverte, garder mes essais et mes réflexions.')
            window.regenerate.setCurrentIndex(1)
            self.assertTrue(window.config()['force_recompute'])
            window.save()
            self.assertFalse(json.loads((Path(td)/'settings.json').read_text(encoding='utf-8'))['force_recompute'])
            self.assertEqual(json.loads((Path(td)/'settings.json').read_text(encoding='utf-8'))['video_context'],window.video_context.toPlainText())
            window.regenerate.setCurrentIndex(0)
            if os.environ.get('DERUSH_SCREENSHOT'):
                window.grab().save(os.environ['DERUSH_SCREENSHOT'])
            settings=app_v2.ROOT/'config_local.json'
            cfg=json.loads(settings.read_text(encoding='utf-8')) if settings.exists() else {}
            src=Path(next(iter(cfg.get('rushes',[])),''))
            if src.is_file():
                window.add_files([str(src)]);window.analysis.setChecked(False);window.colors.setChecked(False);window.separate_audio.setChecked(False)
                self.assertFalse(window.config()['chapters'])
                self.assertFalse(window.detailed.isEnabled())
                window.output.setText(str(Path(td)/'out'));window.run()
                self.assertTrue(window.pausebtn.isEnabled());window.toggle_pause()
                pause_deadline=time.monotonic()+8
                while not window.paused.is_set() and time.monotonic()<pause_deadline:
                    application.processEvents();time.sleep(.02)
                self.assertTrue(window.paused.is_set(),window.logs.toPlainText())
                application.processEvents();self.assertFalse(window.runbtn.isEnabled())
                self.assertEqual(window.pausebtn.text(),'Reprendre')
                window.toggle_pause()
                deadline=time.monotonic()+30
                while not window.runbtn.isEnabled() and time.monotonic()<deadline:
                    application.processEvents();time.sleep(.02)
                self.assertIsNotNone(window.result,window.logs.toPlainText())
                self.assertEqual(window.progress.value(),100)
                self.assertEqual(window.result['extra'],0)
                self.assertFalse(window.pausebtn.isEnabled())
            window.close();application.processEvents()

if __name__=='__main__':unittest.main()
