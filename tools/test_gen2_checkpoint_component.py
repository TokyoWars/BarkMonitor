import ast
import hashlib
import io
import os
from pathlib import Path
import unittest
import zipfile
from build_gen2_checkpoint_component import build, FILES
from gen2_private_checkpoint import LOGS

class ComponentTests(unittest.TestCase):
    def test_exact_recorder_uses_scoring_log_and_checkpoint_covers_it(self):
        path = Path(os.environ["GEN2_RECORDER_SOURCE"])
        raw = path.read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(),
            "5dfb84023caa67dc3aac25494607b26b93017debd07fefdcee6e240c2515e9f2")
        tree = ast.parse(raw)
        allocated = set()
        writes = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.For) and isinstance(node.iter, ast.Tuple):
                vals = {x.value for x in node.iter.elts
                        if isinstance(x, ast.Constant) and isinstance(x.value,str)}
                if "v05-standalone-blocks.jsonl" in vals:
                    allocated |= vals
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id=="live_append":
                if len(node.args)>1 and isinstance(node.args[1],ast.Constant):
                    writes.add(node.args[1].value)
        self.assertEqual(allocated - {"capture.log"}, LOGS)
        self.assertTrue(writes <= LOGS)
        self.assertIn("v05-standalone-blocks.jsonl", writes)

    def test_deterministic_archive_and_exact_members(self):
        root = Path(__file__).parent
        a, b = build(root), build(root)
        self.assertEqual(a,b)
        with zipfile.ZipFile(io.BytesIO(a)) as z:
            self.assertEqual(set(z.namelist()),set(FILES))
            for dest, name in FILES.items():
                self.assertEqual(z.read(dest),(root/name).read_bytes())

if __name__ == "__main__":
    unittest.main()
