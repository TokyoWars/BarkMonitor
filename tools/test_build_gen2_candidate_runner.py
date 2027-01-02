import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import build_gen2_candidate_runner as b

class RunnerTests(unittest.TestCase):
    def test_reproducible_runner_executes_its_tests_before_missing_data(self):
        root=Path(__file__).parent;raw=b.build(root)
        self.assertEqual(raw,b.build(root))
        with tempfile.TemporaryDirectory() as home:
            path=Path(home)/'candidate.pyz';path.write_bytes(raw)
            proc=subprocess.run([sys.executable,'-I',str(path)],env=dict(os.environ,HOME=home),capture_output=True,text=True,timeout=30)
            self.assertEqual(proc.returncode,0,proc.stderr)
            self.assertIn('Ran 15 tests',proc.stdout)
            self.assertIn('"state": "stopped"',proc.stdout)
            self.assertIn('"reason": "FileNotFoundError"',proc.stdout)
    def test_source_mismatch_fails_before_package_creation(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            for name in b.PINS:(root/name).write_bytes((Path(__file__).parent/name).read_bytes())
            with (root/'fresh_candidate_v2.py').open('ab') as file:file.write(b'\n')
            with self.assertRaisesRegex(ValueError,'source mismatch'):b.build(root)

if __name__=='__main__':unittest.main()
