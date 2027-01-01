"""CI signing to receipt transport to exact release manager, isolated only."""
from pathlib import Path
import hashlib
import unittest
from unittest.mock import patch
import gen2_ci_signer as signer
import gen2_signed_fetch_stage as transport
import test_rc73_real_signed_manager as fixtures
from test_pinned_package import reconstruct

class ChainTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):fixtures.SignedRealManagerTests.setUpClass()
    @classmethod
    def tearDownClass(cls):fixtures.SignedRealManagerTests.tearDownClass()
    def setUp(self):
        self.f=fixtures.SignedRealManagerTests('test_signed_exact_manager_stage_does_not_select')
        self.f.setUp();self.addCleanup(self.f.doCleanups)
        f=self.f;self.run={'id':123,'workflow_id':456,'head_sha':f.commit,'head_branch':'dashboard-releases',
             'event':'push','status':'completed','conclusion':'success','run_attempt':1,'repository':{'full_name':'TokyoWars/BarkMonitor'}}
        workflow=b'pinned-workflow'
        self.workflow=workflow
        self.jobs=[{'name':'release-tests','run_id':123,'run_attempt':1,'head_sha':f.commit,'status':'completed','conclusion':'success'}]
        self.policy={'workflow_sha256':hashlib.sha256(workflow).hexdigest(),'required_jobs':('release-tests',)}
    def fetches(self):
        return patch.multiple(signer,fetch_run=lambda *a:self.run,fetch_jobs=lambda *a:self.jobs,fetch_workflow=lambda *a:self.workflow)
    def test_real_signature_fixed_receipt_and_real_manager_stage(self):
        f=self.f;mac=f.fixture
        args=dict(commit=f.commit,workflow_id=456,package_raw=f.package,base=mac.base,previous_manifest=mac.old,
            reconstruct=reconstruct,source_dir=Path(__file__).parent,now=1000,release_gate_passed=True)
        with self.fetches():
            receipt,sig=signer.sign(run_id=123,github_token='example',key_file=f.signer.key,receipt_args=args,policy=self.policy)
        with patch.object(transport,'fetch',return_value=(receipt,sig)):
            result=transport.fetch_and_stage(home=Path('/simulated'),release=mac.release,lock=f.lock,
                grant_root=f.signer.grant,now=1100,commit=f.commit,package_raw=f.package,expected_active=mac.oldid,
                reconstruct=reconstruct,rc72_source=mac.base,source_dir=Path(__file__).parent)
        self.assertEqual(result['target']['hash'],mac.target['hash'])
        self.assertEqual(mac.release.status()['selected_for_next_start'],mac.oldid)
    def test_unrelated_ci_commit_rejected_before_signature(self):
        f=self.f;mac=f.fixture;self.run['head_sha']='e'*40
        args=dict(commit=f.commit,workflow_id=456,package_raw=f.package,base=mac.base,previous_manifest=mac.old,
            reconstruct=reconstruct,source_dir=Path(__file__).parent,now=1000,release_gate_passed=True)
        with self.fetches(),self.assertRaises(ValueError):
            signer.sign(run_id=123,github_token='example',key_file=f.signer.key,receipt_args=args,policy=self.policy)
if __name__=='__main__':unittest.main()
