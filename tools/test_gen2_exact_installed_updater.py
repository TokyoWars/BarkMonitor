import ast
import hashlib
import os
from pathlib import Path
import unittest
from gen2_exact_installed_updater import compose

class ExactUpdaterTests(unittest.TestCase):
    def setUp(self):self.raw=Path(os.environ['BARKMONITOR_UPDATER_SOURCE']).read_bytes()
    def test_exact_seed_transforms_and_other_functions_match(self):
        new=compose(self.raw)
        oldtree=ast.parse(self.raw);newtree=ast.parse(new)
        def functions(tree):return {x.name:ast.dump(x,include_attributes=False) for x in tree.body if isinstance(x,(ast.FunctionDef,ast.ClassDef))}
        old,newdefs=functions(oldtree),functions(newtree)
        for name in old:
            if name!='get_package':self.assertEqual(old[name],newdefs[name],name)
        self.assertIn('get_package_bytes',newdefs)
        self.assertEqual(compose(self.raw),new)
    def test_modified_seed_fails_closed(self):
        with self.assertRaises(ValueError):compose(self.raw+b'\n')
if __name__=='__main__':unittest.main()
