import tempfile,subprocess,unittest
from pathlib import Path
from local_trust import *
from dataclasses import replace

class TrustTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory()
        cls.root=Path(cls.temp.name)
        cls.key=cls.root/'key'
        subprocess.run(['/usr/bin/ssh-keygen','-q','-t','ed25519','-N','','-f',str(cls.key)],check=True)
        cls.public=' '.join(cls.key.with_suffix('.pub').read_text().split()[:2])
    @classmethod
    def tearDownClass(cls):cls.temp.cleanup()
    def setUp(self):
        self.temp2=tempfile.TemporaryDirectory(dir=self.root);self.grant=Path(self.temp2.name)
        self.addCleanup(self.temp2.cleanup)
        self.g=dict(schema=1,repository=REPO,channel=CHANNEL,scope=SCOPE,enabled=True,public_key=self.public,key_sha256=key_digest(self.public))
        self.d=dict(schema=1,repository=REPO,channel=CHANNEL,scope=SCOPE,commit='b'*40,ci_commit='b'*40,package_sha='a'*64,source_sha='c'*64,base_sha='d'*64,dependencies_sha='f'*64,rc=73,ci_run=123,ci_passed=True,release_gate_passed=True,issued=1000,expires=1300)
        self.write_grant()
    def write_grant(self):
        p=self.grant/'owner-grant.json';p.write_bytes(canonical(self.g));p.chmod(0o600)
    def sign(self,raw,namespace=NAMESPACE,key=None):
        p=self.grant/'receipt';p.write_bytes(raw)
        sig=p.with_suffix('.sig');sig.unlink(missing_ok=True)
        subprocess.run(['/usr/bin/ssh-keygen','-Y','sign','-f',str(key or self.key),'-n',namespace,str(p)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True)
        return sig.read_bytes()
    def check(self,raw=None,sig=None,now=1100,commit='b'*40):
        raw=canonical(self.d) if raw is None else raw
        return verify(raw,self.sign(raw) if sig is None else sig,self.grant,now=now,expected_commit=commit)
    def test_real_ed25519_valid(self):
        r=self.check();self.assertEqual(r.commit,self.d['commit']);self.assertTrue(r.publisher_verified)
    def test_unsigned_rejected(self):
        with self.assertRaises(ValueError): self.check(sig=b'fake')
    def test_tampering_rejected(self):
        sig=self.sign(canonical(self.d));self.d['source_sha']='9'*64
        with self.assertRaises(ValueError):self.check(sig=sig)
    def test_wrong_namespace(self):
        sig=self.sign(canonical(self.d),'different')
        with self.assertRaises(ValueError):self.check(sig=sig)
    def test_wrong_signer(self):
        k=self.grant/'other'
        subprocess.run(['/usr/bin/ssh-keygen','-q','-t','ed25519','-N','','-f',str(k)],check=True)
        with self.assertRaises(ValueError):self.check(sig=self.sign(canonical(self.d),key=k))
    def test_grant_missing(self):
        (self.grant/'owner-grant.json').unlink()
        with self.assertRaises(OSError):self.check()
    def test_grant_revoked(self):
        self.g['enabled']=False;self.write_grant()
        with self.assertRaises(ValueError):self.check()
    def test_grant_insecure(self):
        (self.grant/'owner-grant.json').chmod(0o644)
        with self.assertRaises(ValueError):self.check()
    def test_grant_symlink(self):
        p=self.grant/'owner-grant.json';p.rename(self.grant/'othergrant');p.symlink_to('othergrant')
        with self.assertRaises(OSError):self.check()
    def test_key_pin_mismatch(self):
        self.g['key_sha256']='0'*64;self.write_grant()
        with self.assertRaises(ValueError):self.check()
    def test_wrong_commit_or_ci(self):
        for d in ('commit','ci_commit'):
            with self.subTest(d=d):
                before=self.d[d];self.d[d]='e'*40
                with self.assertRaises(ValueError):self.check()
                self.d[d]=before
    def test_expired_future_and_overlong(self):
        for exp,now in ((1300,1300),(1300,999),(3000,1100)):
            self.d['expires']=exp
            with self.assertRaises(ValueError):self.check(now=now)
    def test_scope_and_gate_fail(self):
        for k,v in (('scope','recorder'),('repository','other'),('channel','development'),('ci_passed',False),('release_gate_passed',False)):
            before=self.d[k];self.d[k]=v
            with self.assertRaises(ValueError):self.check()
            self.d[k]=before
    def test_noncanonical_duplicate(self):
        raw=canonical(self.d)[:-1]+b',"schema":1}'
        with self.assertRaises(ValueError):self.check(raw=raw)
