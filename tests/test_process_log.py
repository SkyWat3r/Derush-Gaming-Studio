import sys,threading,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from strict_engine import run_process

class ProcessLog(unittest.TestCase):
    def test_utf8_and_terminal_sequences_are_readable_in_gui_log(self):
        output=[]
        # Explicit bytes avoid relying on the child interpreter's Windows locale.
        script="import sys; sys.stdout.buffer.write('\\x1b[?25lAnalyse termin\\u00e9e \\u2026 volume |\\u2588| 95.1%\\n\\x1b[?25h'.encode('utf-8'))"
        run_process([sys.executable,'-c',script],output.append,threading.Event())
        line=output[-1]
        self.assertIn('Analyse terminée … volume |█| 95.1%',line)
        self.assertNotIn('\x1b',line)
        self.assertNotIn('â',line)

if __name__=='__main__':unittest.main()
