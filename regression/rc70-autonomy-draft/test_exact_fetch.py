import ast,json,os,pathlib,re,subprocess,types,unittest
from unittest.mock import Mock
from exact_fetch import compose,SEED_SHA
class FetchTests(unittest.TestCase):
    def setUp(self):
        self.seed=pathlib.Path(__file__).with_name('dashboard-updater.py').read_bytes()
        self.modified=compose(self.seed)
        self.raw=b'{"manifest": {"version":"fixture"}}\n'
        self.sp=Mock();self.sp.check_output.side_effect=[b'a'*40+b'\n',str(len(self.raw)).encode(),self.raw]
        tree=ast.parse(self.modified)
        nodes=[x for x in tree.body if isinstance(x,ast.FunctionDef) and x.name in ('get_package','get_package_bytes')]
        self.ns=dict(HOME=pathlib.Path('/tmp/fixture'),BRANCH='dashboard-releases',LIMIT=2*1024*1024,json=json,os=os,re=re,subprocess=self.sp)
        exec(compile(ast.Module(body=nodes,type_ignores=[]),'exact-fetch-fixture','exec'),self.ns)
    def test_exact_raw_bytes_preserved(self):
        commit,raw=self.ns['get_package_bytes']()
        self.assertEqual(commit,'a'*40);self.assertEqual(raw,self.raw)
        # Same exact Git object is read from a pinned commit, not a branch.
        self.assertEqual(self.sp.check_output.call_args_list[-1].args[0][-1],'a'*40+':releases/dashboard-release.json')
    def test_manual_parser_contract_unchanged(self):
        c,obj=self.ns['get_package']();self.assertEqual(obj,json.loads(self.raw));self.assertEqual(c,'a'*40)
    def test_bad_commit_blocks(self):
        self.sp.check_output.side_effect=[b'bad\n']
        with self.assertRaises(ValueError):self.ns['get_package_bytes']()
    def test_size_mismatch_blocks(self):
        self.sp.check_output.side_effect=[b'a'*40+b'\n',b'2',self.raw]
        with self.assertRaises(ValueError):self.ns['get_package_bytes']()
    def test_bad_seed_blocks(self):
        with self.assertRaises(ValueError):compose(self.seed+b'\n')
    def test_nonfetch_source_is_ast_identical(self):
        def others(s):
            return [ast.dump(n,include_attributes=False) for n in ast.parse(s).body if not (isinstance(n,ast.FunctionDef) and n.name in ('get_package','get_package_bytes'))]
        self.assertEqual(others(self.seed),others(self.modified))
