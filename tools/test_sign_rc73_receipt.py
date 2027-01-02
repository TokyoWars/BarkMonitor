import base64
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import sign_rc73_receipt as signer

HERE=Path(__file__).parent

WORKFLOW=HERE/signer.WORKFLOW
if not WORKFLOW.is_file(): WORKFLOW=HERE.parent/signer.WORKFLOW
COMMIT='a'*40

class Fake:
    def __init__(self):
        self.head=COMMIT
        self.conclusion='success'
        self.package=json.dumps({'base_sha256':signer.BASE_SHA,'manifest':{'sha256':signer.SOURCE_SHA,'version':'2.2.0-rc73','dependencies':{}}}).encode()
        self.workflow=WORKFLOW.read_bytes()
        self.package_sha=signer.sha(self.package)
        self.deps_sha=signer.sha(signer.canonical({}))
    def request(self,path,*args):
        if path.startswith('/git/ref/heads/'): return {'object':{'sha':self.head}}
        if '/attempts/' in path:
            return {'total_count':1,'jobs':[{'name':'verify-rc73-package','run_id':123,
                'head_sha':COMMIT,'status':'completed','conclusion':self.conclusion}]}
        if path=='/actions/runs/123':
            return {'id':123,'head_sha':COMMIT,'head_branch':signer.STAGING,'event':'push',
                'status':'completed','conclusion':self.conclusion,'repository':{'full_name':signer.REPO},
                'path':signer.WORKFLOW,'run_attempt':1}
        raise AssertionError(path)
    def file(self,path,commit):
        assert commit==COMMIT
        return self.workflow if path==signer.WORKFLOW else self.package

class Tests(unittest.TestCase):
    def test_opaque_token_and_header_injection(self):
        for token in ('ghs_abc.def-123456', 'ghs_1234567890'):
            self.assertEqual(signer.GitHub(token).token, token)
        for token in ('short', 'ghs_1234567890\nInjected', 'ghs_1234567890\r', 'ghs_1234567890 '):
            with self.assertRaises(ValueError): signer.GitHub(token)

    def test_exact_package_and_workflow(self):
        f=Fake()
        with patch.object(signer,'PACKAGE_SHA',f.package_sha),patch.object(signer,'DEPS_SHA',f.deps_sha):
            self.assertTrue(signer.verify_release(f,COMMIT,'123'))
    def test_reject_tampering_and_stale_head(self):
        for field,value in [('head','b'*40),('conclusion','failure'),('package',b'{}'),('workflow',b'changed')]:
            f=Fake();setattr(f,field,value)
            with self.subTest(field=field),self.assertRaises(ValueError):
                signer.verify_release(f,COMMIT,'123')
    def test_signature_uses_pinned_key(self):
        with tempfile.TemporaryDirectory() as d:
            key=Path(d)/'test'
            subprocess.run(['ssh-keygen','-q','-t','ed25519','-N','','-f',str(key)],check=True)
            pub=key.with_suffix('.pub').read_text().split()
            digest=hashlib.sha256(base64.b64decode(pub[1])).hexdigest()
            with self.assertRaises(ValueError): signer.sign(b'test',key.read_text())
            with patch.object(signer,'KEY_SHA',digest):
                sig=signer.sign(b'test',key.read_text())
            (Path(d)/'allowed').write_text('barkmonitor-release '+ ' '.join(pub[:2])+'\n')
            (Path(d)/'sig').write_bytes(sig)
            subprocess.run(['ssh-keygen','-Y','verify','-f',str(Path(d)/'allowed'),
                '-I','barkmonitor-release','-n',signer.NAMESPACE,'-s',str(Path(d)/'sig')],
                input=b'test',check=True,stdout=subprocess.DEVNULL)

if __name__=='__main__': unittest.main()

