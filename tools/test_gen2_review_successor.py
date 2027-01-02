import ast
from pathlib import Path
import tempfile
import unittest
import gen2_build_review_successor as builder
from test_gen2_rc72_updater_contract import SourceProofTests, BASE


class ReviewSuccessorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        SourceProofTests.setUpClass()
        cls.base = BASE.read_bytes()
        cls.candidate = builder.build(cls.base, Path(__file__).parent)
        cls.ns = dict(SourceProofTests.ns)
        tree = ast.parse(cls.candidate)
        names = {'m73_restore_menu_base', 'm73_restore_rc72', 'm67_base_proof'}
        nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
        # The successor's proof follows the older proof in source order.
        assign = next(n for n in tree.body if isinstance(n, ast.Assign) and
                      any(isinstance(t, ast.Name) and t.id == 'M73_BLOCK_SHA' for t in n.targets))
        exec(compile(ast.fix_missing_locations(ast.Module(body=[assign]+nodes, type_ignores=[])),
                     '<proof>', 'exec'), cls.ns)

    def test_exact_restore_and_proof(self):
        self.assertEqual(self.ns['m73_restore_rc72'](self.candidate), self.base)
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/'dashboard.py'
            p.write_bytes(self.candidate)
            self.assertTrue(self.ns['m67_base_proof'](p))

    def test_menu_tampering_rejected(self):
        altered = self.candidate.replace(b'>AI-flagged sounds</option>', b'>changed</option>', 1)
        self.assertNotEqual(altered, self.candidate)
        with self.assertRaises(ValueError):
            self.ns['m73_restore_rc72'](altered)


if __name__ == '__main__': unittest.main()
