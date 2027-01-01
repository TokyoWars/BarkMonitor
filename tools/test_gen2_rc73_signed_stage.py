"""Full offline RC73 pipeline with the real signed-receipt verifier."""
import base64
import os
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest
import zlib

from gen2_build_rc73_candidate import build
from gen2_authenticated_stage import authenticated_stage
from pinned_package import sha, canonical
from test_pinned_package import reconstruct
from test_stage_bridge import Lock, Release
from test_local_trust import TrustTests

HERE=Path(__file__).parent
BASE=Path(os.environ['GEN2_RC72_SOURCE']).read_bytes()

class SignedStageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.code=build(BASE,HERE)
        TrustTests.setUpClass()
    @classmethod
    def tearDownClass(cls): TrustTests.tearDownClass()
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.signer=TrustTests();self.signer.setUp();self.addCleanup(self.signer.doCleanups)
        self.commit='b'*40
        self.old={'version':'2.2.0-rc72','sha256':sha(BASE),'dependencies':{'helper.py':'a'*64},'scope':'dashboard'}
        self.manifest=dict(self.old,version='2.2.0-rc73',sha256=sha(self.code))
        delta=zlib.compress(b'L'+struct.pack('>I',len(self.code))+self.code)
        self.raw=canonical({'format':1,'base_sha256':sha(BASE),'manifest':self.manifest,'delta':base64.b64encode(delta).decode()})
        self.signer.d.update(commit=self.commit,ci_commit=self.commit,package_sha=sha(self.raw),
            source_sha=sha(self.code),base_sha=sha(BASE),dependencies_sha=sha(canonical(self.old['dependencies'])),rc=73)
        self.receipt=canonical(self.signer.d);self.signature=self.signer.sign(self.receipt)
        f=SimpleNamespace(base=BASE,new=self.code,old=self.old,manifest=self.manifest)
        self.release=Release(f,self.tmp.name);self.lock=Lock()
    def stage(self,**overrides):
        args=dict(release=self.release,lock=self.lock,grant_root=self.signer.grant,receipt_raw=self.receipt,
                  signature=self.signature,now=1100,commit=self.commit,package_raw=self.raw,
                  expected_active='old',reconstruct=reconstruct,rc72_source=BASE,source_dir=HERE)
        args.update(overrides);return authenticated_stage(**args)
    def test_exact_candidate_signed_and_staged_without_activation(self):
        result=self.stage()
        self.assertEqual(result['target']['hash'],'new')
        self.assertEqual(self.release.selected,'old')
        self.assertEqual((Path(self.tmp.name)/'new').read_bytes(),self.code)
    def test_tampered_receipt_and_package_never_stage(self):
        for opts in ({'signature':b'bad'},{'package_raw':self.raw+b' '}):
            with self.subTest(opts=list(opts)),self.assertRaises(ValueError):self.stage(**opts)
            self.assertFalse(self.release.staged)
    def test_changed_lock_or_missing_grant_never_stage(self):
        self.lock.locked=False
        with self.assertRaises(ValueError):self.stage()
        self.lock.locked=True
        (self.signer.grant/'owner-grant.json').unlink()
        with self.assertRaises(OSError):self.stage()
        self.assertFalse(self.release.staged)

if __name__=='__main__':unittest.main()
