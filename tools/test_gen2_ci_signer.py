import hashlib,os,unittest
from unittest.mock import patch
import gen2_ci_signer as signer
from local_trust import verify
from test_local_trust import TrustTests
from test_gen2_ci_receipt import ReceiptTests
from pinned_package import sha

class SignerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):TrustTests.setUpClass();ReceiptTests.setUpClass()
    @classmethod
    def tearDownClass(cls):TrustTests.tearDownClass()
    def setUp(self):
        self.t=TrustTests();self.t.setUp();self.addCleanup(self.t.doCleanups)
        self.f=ReceiptTests();self.f.setUp()
        self.run=self.f.args.pop('run')
        self.run['run_attempt']=1
        workflow=b'pinned-workflow'
        self.policy={'workflow_bytes':workflow,'workflow_sha256':hashlib.sha256(workflow).hexdigest(),
                     'required_jobs':('release-tests',),'jobs':[{'name':'release-tests','run_id':123,
                     'run_attempt':1,'head_sha':self.f.args['commit'],'status':'completed','conclusion':'success'}]}
    def test_real_signature_verifies_against_enrolled_public_key(self):
        with patch.object(signer,'fetch_run',return_value=self.run):
            raw,sig=signer.sign(run_id=123,github_token='example',key_file=self.t.key,receipt_args=self.f.args,policy=self.policy)
        result=verify(raw,sig,self.t.grant,now=1100,expected_commit=self.f.args['commit'])
        self.assertEqual(result.source_sha,sha(self.f.code))
        self.assertTrue(result.publisher_verified)
    def test_failed_run_cannot_sign(self):
        self.run['conclusion']='failure'
        with patch.object(signer,'fetch_run',return_value=self.run),self.assertRaises(ValueError):
            signer.sign(run_id=123,github_token='example',key_file=self.t.key,receipt_args=self.f.args,policy=self.policy)
    def test_insecure_key_rejected(self):
        self.t.key.chmod(0o644)
        with self.assertRaises(ValueError):signer.sign(run_id=123,github_token='example',key_file=self.t.key,receipt_args=self.f.args,policy=self.policy)
        self.t.key.chmod(0o600)
    def test_changed_workflow_rejected_before_signing(self):
        self.policy['workflow_bytes']=b'untrusted-workflow'
        with patch.object(signer,'fetch_run',return_value=self.run),self.assertRaises(ValueError):
            signer.sign(run_id=123,github_token='example',key_file=self.t.key,receipt_args=self.f.args,policy=self.policy)
if __name__=='__main__':unittest.main()
