import os,pathlib,subprocess,tempfile,unittest
from local_trust import canonical,key_digest,read_grant,REPO,CHANNEL,SCOPE
from owner_grant import enable,revoke
from shared_lock import UpdateLock
class OwnerTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.home=pathlib.Path(self.tmp.name);self.root=self.home/'grant';self.root.mkdir(mode=0o700)
        key=self.home/'key';subprocess.run(['/usr/bin/ssh-keygen','-q','-t','ed25519','-N','','-f',str(key)],check=True)
        pub=' '.join(key.with_suffix('.pub').read_text().split()[:2])
        self.pin=dict(schema=1,repository=REPO,channel=CHANNEL,scope=SCOPE,public_key=pub,key_sha256=key_digest(pub))
        self.write_pin()
    def write_pin(self):
        p=self.root/'publisher-pin.json';p.write_bytes(canonical(self.pin));p.chmod(0o600)
    def lock(self):return UpdateLock(self.root,self.home/'unused-training')
    def enable(self,l,**kwargs):
        args=dict(confirmed_pin=self.pin['key_sha256'],confirmed=True,implementation_ready=True);args.update(kwargs)
        return enable(l,**args)
    def test_enable_existing_pin_with_explicit_confirmation(self):
        with self.lock() as l:
            self.assertTrue(self.enable(l)['enabled'])
            self.assertTrue(read_grant(self.root)['enabled'])
            self.assertTrue(self.enable(l)['enabled'])
            self.assertEqual((self.root/'owner-grant.json').stat().st_mode&0o777,0o600)
    def test_unready_cannot_grant(self):
        with self.lock() as l:
            with self.assertRaises(ValueError):self.enable(l,implementation_ready=False)
        self.assertFalse((self.root/'owner-grant.json').exists())
    def test_no_confirmation(self):
        with self.lock() as l:
            with self.assertRaises(ValueError):self.enable(l,confirmed=False)
    def test_wrong_pin(self):
        with self.lock() as l:
            with self.assertRaises(ValueError):self.enable(l,confirmed_pin='0'*64)
    def test_missing_pin(self):
        (self.root/'publisher-pin.json').unlink()
        with self.lock() as l:
            with self.assertRaises(FileNotFoundError):self.enable(l)
    def test_key_cannot_be_changed_via_confirmation(self):
        with self.lock() as l:
            self.enable(l)
            # Provision a different publisher key through the local fixture;
            # enrollment may not silently replace the previous grant.
            key=self.home/'new';subprocess.run(['/usr/bin/ssh-keygen','-q','-t','ed25519','-N','','-f',str(key)],check=True)
            self.pin['public_key']=' '.join(key.with_suffix('.pub').read_text().split()[:2]);self.pin['key_sha256']=key_digest(self.pin['public_key']);self.write_pin()
            with self.assertRaises(ValueError):self.enable(l)
            self.assertNotEqual(read_grant(self.root)['key_sha256'],self.pin['key_sha256'])
    def test_revoke_is_persistent_and_idempotent(self):
        with self.lock() as l:
            self.enable(l);self.assertEqual(revoke(l),{'enabled':False});self.assertEqual(revoke(l),{'enabled':False})
        with self.assertRaises(FileNotFoundError):read_grant(self.root)
    def test_revoke_bad_grant(self):
        p=self.root/'owner-grant.json';p.write_text('bad');p.chmod(0o600)
        with self.lock() as l:self.assertEqual(revoke(l),{'enabled':False})
        self.assertFalse(p.exists())
    def test_missing_lock_blocks(self):
        with self.assertRaises(ValueError):self.enable(self.lock())
    def test_insecure_pin_rejected(self):
        (self.root/'publisher-pin.json').chmod(0o644)
        with self.lock() as l:
            with self.assertRaises(ValueError):self.enable(l)
