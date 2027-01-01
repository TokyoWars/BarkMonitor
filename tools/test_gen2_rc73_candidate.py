import ast
import hashlib
import os
from pathlib import Path
import tempfile
import unittest

import gen2_build_rc73_candidate as builder
import gen2_build_dashboard_preflight_draft as prior
from test_gen2_rc72_updater_contract import SourceProofTests, BASE
from gen2_authenticated_stage import dashboard_version

HERE=Path(__file__).parent

class SuccessorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        SourceProofTests.setUpClass()
        cls.base=BASE.read_bytes()
        cls.candidate=builder.build(cls.base,HERE)
        tree=ast.parse(cls.candidate)
        nodes=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in ('m73_restore_rc72','m67_base_proof')]
        node=next(n for n in reversed(nodes) if n.name=='m67_base_proof')
        restore=next(n for n in nodes if n.name=='m73_restore_rc72')
        assign=next(n for n in tree.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='M73_BLOCK_SHA' for t in n.targets))
        cls.ns=dict(SourceProofTests.ns)
        exec(compile(ast.fix_missing_locations(ast.Module(body=[assign,restore,node],type_ignores=[])),'<candidate>','exec'),cls.ns)

    def check(self,raw,should_pass):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'dashboard.py';p.write_bytes(raw)
            if should_pass:self.assertTrue(self.ns['m67_base_proof'](p))
            else:
                with self.assertRaises((ValueError,IndexError)):self.ns['m67_base_proof'](p)

    def test_version_and_exact_prior(self):
        self.assertEqual(dashboard_version(self.candidate),'2.2.0-rc73')
        self.assertEqual(self.ns['m73_restore_rc72'](self.candidate),self.base)
        self.check(self.candidate,True)
        self.assertEqual(self.candidate,builder.build(self.base,HERE))

    def test_altered_successor_block_and_baseline_rejected(self):
        for original,replacement in ((b'Gen2 local preflight',b'Gen2 local tampered!'),
                                     (b"DASHBOARD_VERSION='2.2.0-rc73'",b"DASHBOARD_VERSION='2.2.0-rc74'")):
            self.assertIn(original,self.candidate)
            self.check(self.candidate.replace(original,replacement,1),False)

    def test_missing_or_duplicated_boundaries_rejected(self):
        self.check(self.candidate.replace(prior.BEGIN,b'\n# removed\n',1),False)
        self.check(self.candidate+prior.END,False)

if __name__=='__main__':unittest.main()
