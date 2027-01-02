import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import build_gen2_candidate_v3_runner as builder

class RunnerTests(unittest.TestCase):
    def test_runner_is_reproducible_and_tests_before_fit(self):
        root=Path(__file__).parent;raw=builder.build(root)
        self.assertEqual(raw,builder.build(root))
        with tempfile.TemporaryDirectory() as home:
            path=Path(home)/'candidate.pyz';path.write_bytes(raw)
            proc=subprocess.run([sys.executable,'-I',str(path)],env=dict(os.environ,HOME=home),capture_output=True,text=True,timeout=30)
            self.assertEqual(proc.returncode,0,proc.stderr)
            self.assertIn('Ran 18 tests',proc.stdout)
            self.assertIn('"state": "stopped"',proc.stdout)
            self.assertIn('"reason": "FileNotFoundError"',proc.stdout)
    def test_modified_source_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            for name in builder.PINS:(root/name).write_bytes((Path(__file__).parent/name).read_bytes())
            with (root/'gen2_extended_features.py').open('ab') as file:file.write(b'\n')
            with self.assertRaisesRegex(ValueError,'source mismatch'):builder.build(root)

if __name__=='__main__':unittest.main()
