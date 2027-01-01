"""Signed staging with exact Mac release manager, in isolated directories only."""
import base64
from pathlib import Path
import struct
import unittest
import zlib
import test_real_release_updater_integration as real
from gen2_authenticated_stage import authenticated_stage
from pinned_package import sha,canonical
from test_pinned_package import reconstruct
from test_stage_bridge import Lock
from test_local_trust import TrustTests

class SignedRealManagerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        real.IsolatedRealManagerTests.setUpClass()
        TrustTests.setUpClass()
    @classmethod
    def tearDownClass(cls):TrustTests.tearDownClass()
    def setUp(self):
        self.fixture=real.IsolatedRealManagerTests('test_stage_select_and_verify_exact_database_payload')
        self.fixture.setUp();self.addCleanup(self.fixture.doCleanups)
        self.signer=TrustTests();self.signer.setUp();self.addCleanup(self.signer.doCleanups)
        f=self.fixture;self.commit='b'*40;self.lock=Lock()
        delta=zlib.compress(b'L'+struct.pack('>I',len(f.candidate))+f.candidate)
        self.package=canonical({'format':1,'base_sha256':sha(f.base),'manifest':f.new,'delta':base64.b64encode(delta).decode()})
        self.signer.d.update(commit=self.commit,ci_commit=self.commit,package_sha=sha(self.package),source_sha=sha(f.candidate),
            base_sha=sha(f.base),dependencies_sha=sha(canonical(f.old['dependencies'])),rc=73)
        self.receipt=canonical(self.signer.d);self.signature=self.signer.sign(self.receipt)
    def stage(self,signature=None):
        f=self.fixture
        return authenticated_stage(release=f.release,lock=self.lock,grant_root=self.signer.grant,
            receipt_raw=self.receipt,signature=self.signature if signature is None else signature,now=1100,
            commit=self.commit,package_raw=self.package,expected_active=f.oldid,reconstruct=reconstruct,
            rc72_source=f.base,source_dir=Path(__file__).parent)
    def test_signed_exact_manager_stage_does_not_select(self):
        r=self.stage();self.assertEqual(r['target']['hash'],self.fixture.target['hash'])
        self.assertEqual(self.fixture.release.status()['selected_for_next_start'],self.fixture.oldid)
    def test_invalid_signature_cannot_stage_or_select(self):
        with self.assertRaises(ValueError):self.stage(signature=b'bad')
        self.assertEqual(self.fixture.release.status()['selected_for_next_start'],self.fixture.oldid)
if __name__=='__main__':unittest.main()
