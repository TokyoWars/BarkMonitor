import ast
import hashlib
import io
import os
from pathlib import Path
import tempfile
import unittest
import zipfile
from unittest.mock import patch

import gen2_build_dashboard_preflight_draft as draft

BASE = Path(os.environ['GEN2_RC72_SOURCE'])
HERE = Path(__file__).parent

class DashboardDraftTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = BASE.read_bytes()
        cls.candidate = draft.build(cls.base, HERE)

    def test_reproducible_and_exact_baseline(self):
        self.assertEqual(self.candidate, draft.build(self.base, HERE))
        before, rest = self.candidate.split(draft.BEGIN)
        block, after = rest.split(draft.END)
        self.assertEqual(before + after, self.base)
        self.assertNotIn(b'def m67_base_proof', block)
        ast.parse(self.candidate)

    def test_modified_baseline_and_dependency_rejected(self):
        with self.assertRaises(ValueError):
            draft.build(self.base + b' ', HERE)
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            for name in draft.PINS:
                (directory / name).write_bytes((HERE / name).read_bytes())
            path = directory / 'gen2_fixed_job_adapter.py'
            path.write_bytes(path.read_bytes() + b'\n')
            with self.assertRaises(ValueError):
                draft.build(self.base, directory)

    def test_worker_is_fixed_bounded_and_pinned(self):
        tree = ast.parse(self.candidate)
        vals = {}
        for node in tree.body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                if node.targets[0].id in ('_gx_payload', '_gx_payload_sha256'):
                    vals[node.targets[0].id] = ast.literal_eval(node.value)
        import base64
        raw = base64.b64decode(vals['_gx_payload'], validate=True)
        self.assertEqual(hashlib.sha256(raw).hexdigest(), vals['_gx_payload_sha256'])
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            self.assertEqual(z.read('__main__.py'), draft.WORKER_MAIN)
            self.assertNotIn('gen2_fixed_job_adapter.py', z.namelist())
            for name in draft.PINS:
                if name != 'gen2_fixed_job_adapter.py':
                    self.assertEqual(z.read(name), (HERE / name).read_bytes())
        self.assertIn(b'32 * 1024 * 1024', draft.WORKER_MAIN)

    def test_clock_guard_rejects_stale_or_discontinuous(self):
        tree = ast.parse(draft.BLOCK)
        node = next(x for x in tree.body if isinstance(x, ast.FunctionDef) and x.name == '_gx_guard')
        ns = {'m67_guard': lambda manager, deadline: None}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[node], type_ignores=[])), '<test>', 'exec'), ns)
        class Manager: home = Path('/tmp')
        for observation in ({'fresh_running_report': False, 'clock_discontinuities': 0},
                            {'fresh_running_report': True, 'clock_discontinuities': 1}):
            ns['m70_capture_clock'] = lambda path, result=observation: result
            with self.assertRaises(ValueError): ns['_gx_guard'](Manager(), 0)
        ns['m70_capture_clock'] = lambda path: {'fresh_running_report': True, 'clock_discontinuities': 0}
        ns['_gx_guard'](Manager(), 0)

if __name__ == '__main__': unittest.main()
