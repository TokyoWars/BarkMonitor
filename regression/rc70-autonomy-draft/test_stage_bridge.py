import tempfile,unittest,io,zipfile,json
from pathlib import Path
from contextlib import nullcontext
import test_pinned_package as fixtures
from test_pinned_package import reconstruct
from pinned_package import sha
from stage_bridge import stage_pinned
import test_local_trust as trustfixtures
from local_trust import verify,canonical
class Lock:
    def __init__(self):self.locked=True
    def assert_held(self):
        if not self.locked:raise ValueError('lock absent')
class Release:
    def __init__(self,f,root):
        self.f=f;self.dir=Path(root);self.selected='old';self.staged=False;self.override=None;self.activate_called=False
        self.base=self.dir/'old';self.base.write_bytes(f.base)
    def status(self):return {'selected_for_next_start':self.selected}
    def db(self):return nullcontext(None)
    def verified(self,c,active):return {'manifest':self.f.old if active=='old' else self.f.manifest}
    def regular(self,p):return p.read_bytes()
    def payload_path(self,active):return self.dir/active
    def root(self):return self.dir
    def manifest_check(self,m,b):
        if m!=self.f.manifest or b!=self.f.new:raise ValueError('bad manifest')
    def stage(self,p,digest):
        b=p.read_bytes();assert sha(b)==digest
        with zipfile.ZipFile(io.BytesIO(b)) as z:
            assert set(z.namelist())=={'manifest.json','dashboard.py'}
            (self.dir/'new').write_bytes(z.read('dashboard.py'))
        self.staged=True
        if self.override=='select':self.selected='new'
        if self.override=='mutate':(self.dir/'new').write_bytes(b'changed')
        return {'hash':'new','manifest':self.f.manifest if self.override!='manifest' else {}}
class StageTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.Tests();self.f.setUp()
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.r=Release(self.f,self.tmp.name);self.lock=Lock()
    def stage(self,raw=None):
        return stage_pinned(self.r,self.f.r,self.f.commit,raw or self.f.raw,expected_active='old',reconstruct=reconstruct,lock=self.lock)
    def test_exact_stage_readback(self):
        v=self.stage();self.assertEqual(v['target']['hash'],'new');self.assertEqual(self.r.selected,'old')
    def test_absent_lock_no_stage(self):
        self.lock.locked=False
        with self.assertRaises(ValueError):self.stage()
        self.assertFalse(self.r.staged)
    def test_wrong_baseline_no_stage(self):
        self.r.selected='other'
        with self.assertRaises(ValueError):self.stage()
        self.assertFalse(self.r.staged)
    def test_wrong_package_no_stage(self):
        with self.assertRaises(ValueError):self.stage(self.f.raw+b' ')
        self.assertFalse(self.r.staged)
    def test_target_manifest_mismatch(self):
        self.r.override='manifest'
        with self.assertRaises(ValueError):self.stage()
    def test_stage_unexpected_select(self):
        self.r.override='select'
        with self.assertRaises(ValueError):self.stage()
    def test_payload_readback_mismatch(self):
        self.r.override='mutate'
        with self.assertRaises(ValueError):self.stage()

    def test_signed_receipt_exact_stage(self):
        # A real ephemeral Ed25519 signer authenticates the exact fixture
        # package before the existing seed's reconstruction and stage readback.
        t=trustfixtures.TrustTests()
        t.setUpClass()
        self.addCleanup(t.tearDownClass)
        t.setUp();self.addCleanup(t.doCleanups)
        r=self.f.r
        t.d.update(commit=r.commit,ci_commit=r.commit,package_sha=r.package_sha,source_sha=r.source_sha,base_sha=r.base_sha,dependencies_sha=r.dependencies_sha,rc=r.rc)
        raw=canonical(t.d)
        verified=verify(raw,t.sign(raw),t.grant,now=1100,expected_commit=r.commit)
        v=stage_pinned(self.r,verified,r.commit,self.f.raw,expected_active='old',reconstruct=reconstruct,lock=self.lock)
        self.assertEqual(v['target']['hash'],'new')
        self.assertEqual(self.r.selected,'old')
