import base64,json,os,struct,unittest,zlib
from pathlib import Path
from gen2_ci_receipt import prepare
from gen2_build_rc73_candidate import build
from test_pinned_package import reconstruct
from pinned_package import sha,canonical

HERE=Path(__file__).parent
BASE=Path(os.environ['GEN2_RC72_SOURCE']).read_bytes()
class ReceiptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.code=build(BASE,HERE)
    def setUp(self):
        c='a'*40;self.old={'version':'2.2.0-rc72','sha256':sha(BASE),'dependencies':{'dep':'b'*64},'scope':'dashboard'}
        m=dict(self.old,version='2.2.0-rc73',sha256=sha(self.code))
        delta=zlib.compress(b'L'+struct.pack('>I',len(self.code))+self.code)
        pkg=canonical({'format':1,'base_sha256':sha(BASE),'manifest':m,'delta':base64.b64encode(delta).decode()})
        run={'id':123,'workflow_id':456,'head_sha':c,'head_branch':'dashboard-releases','event':'push','status':'completed','conclusion':'success','repository':{'full_name':'TokyoWars/BarkMonitor'}}
        self.args=dict(run=run,commit=c,workflow_id=456,package_raw=pkg,base=BASE,previous_manifest=self.old,reconstruct=reconstruct,source_dir=HERE,now=1000,release_gate_passed=True)
    def test_exact_ci_and_package_receipt(self):
        r=json.loads(prepare(**self.args));self.assertEqual(r['ci_commit'],self.args['commit']);self.assertEqual(r['source_sha'],sha(self.code));self.assertEqual(r['expires'],2800)
    def test_failed_ci_and_unmet_gate(self):
        self.args['run']['conclusion']='failure'
        with self.assertRaises(ValueError):prepare(**self.args)
        self.args['run']['conclusion']='success';self.args['release_gate_passed']=False
        with self.assertRaises(ValueError):prepare(**self.args)
    def test_package_change_rejected(self):
        self.args['package_raw']+=b'x'
        with self.assertRaises(ValueError):prepare(**self.args)
if __name__=='__main__':unittest.main()
