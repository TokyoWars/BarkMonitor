import ast,base64,hashlib,json,pathlib,struct,unittest,zlib
from dataclasses import replace
from pinned_package import *

# Extract only exact seed's pure reconstruct function; do not import updater,
# launchctl, release manager, network, HTTP server or production paths.
seed=pathlib.Path(__file__).with_name('dashboard-updater.py').read_bytes()
assert sha(seed)=='3e62f20b9adea80925238de1566d211cd5af431f802cf8b4d5b65cd0b5c7410e'
node=next(x for x in ast.parse(seed).body if isinstance(x,ast.FunctionDef) and x.name=='reconstruct')
ns={'base64':base64,'zlib':zlib,'struct':struct,'LIMIT':LIMIT,'sha':sha}
exec(compile(ast.Module(body=[node],type_ignores=[]),'exact-updater-reconstruct','exec'),ns)
reconstruct=ns['reconstruct']

class Tests(unittest.TestCase):
    def setUp(self):
        self.base=b'print("old")\n';self.new=b'print("new")\n';self.commit='b'*40
        self.old=dict(version='2.2.0-rc72',sha256=sha(self.base),dependencies={'helper.py':'a'*64},scope='dashboard')
        self.manifest=dict(self.old,version='2.2.0-rc73',sha256=sha(self.new))
        self.pkg=dict(format=1,base_sha256=sha(self.base),manifest=self.manifest,delta=base64.b64encode(zlib.compress(b'L'+struct.pack('>I',len(self.new))+self.new)).decode())
        self.raw=canonical(self.pkg);self.r=Receipt(self.commit,sha(self.raw),sha(self.new),sha(self.base),sha(canonical(self.old['dependencies'])),CHANNEL,SCOPE,73,True,True,True)
    def bind_it(self,receipt=None,commit=None,raw=None,base=None,old=None):
        return bind(receipt or self.r,commit or self.commit,raw or self.raw,base or self.base,old or self.old,reconstruct=reconstruct)
    def repack(self):
        self.raw=canonical(self.pkg);self.r=replace(self.r,package_sha=sha(self.raw))
    def test_exact_seed_reconstruct_bound_to_bytes(self):
        p=self.bind_it();self.assertEqual(p.dashboard_bytes,self.new);self.assertEqual(p.manifest_bytes,canonical(self.manifest));self.assertEqual(p.package_sha,sha(self.raw))
    def test_no_receipt_authentication_no_binding(self):
        for k in ('publisher_verified','ci_verified','release_gate_verified'):
            with self.assertRaises(ValueError):self.bind_it(receipt=replace(self.r,**{k:False}))
    def test_commit_changes(self):
        with self.assertRaises(ValueError):self.bind_it(commit='c'*40)
    def test_one_byte_replacement(self):
        with self.assertRaises(ValueError):self.bind_it(raw=self.raw+b' ')
    def test_base_mismatch(self):
        with self.assertRaises(ValueError):self.bind_it(base=b'old')
    def test_dependency_change_even_valid_new_package_rejected(self):
        self.manifest['dependencies']={'helper.py':'b'*64};self.repack()
        with self.assertRaises(ValueError):self.bind_it()
    def test_other_manifest_scope_change_rejected(self):
        self.manifest['scope']='model';self.repack()
        with self.assertRaises(ValueError):self.bind_it()
    def test_skip_version_rejected(self):
        self.manifest['version']='2.2.0-rc74';self.repack()
        with self.assertRaises(ValueError):self.bind_it()
    def test_duplicate_json_key_rejected_even_matching_digest(self):
        raw=self.raw[:-1]+b',"format":1}'
        with self.assertRaises(ValueError):self.bind_it(raw=raw,receipt=replace(self.r,package_sha=sha(raw)))
    def test_delta_reconstruct_fails_when_rebound_package_differs(self):
        self.pkg['delta']=base64.b64encode(zlib.compress(b'L'+struct.pack('>I',3)+b'bad')).decode();self.repack()
        with self.assertRaises(ValueError):self.bind_it()
    def test_boolean_format_rejected(self):
        self.pkg['format']=True;self.repack()
        with self.assertRaises(ValueError):self.bind_it()
if __name__=='__main__':unittest.main()
