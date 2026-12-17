"""Windows-safe test runner with a persistent UTF-8 report."""
from pathlib import Path
import multiprocessing
import unittest

if __name__=='__main__':
    multiprocessing.freeze_support()
    root=Path(__file__).resolve().parent
    suite=unittest.defaultTestLoader.discover(str(root/'tests'))
    with (root/'VALIDATION_TESTS.txt').open('w',encoding='utf-8') as stream:
        result=unittest.TextTestRunner(stream=stream,verbosity=2).run(suite)
    print((root/'VALIDATION_TESTS.txt').read_text(encoding='utf-8'))
    raise SystemExit(0 if result.wasSuccessful() else 1)
