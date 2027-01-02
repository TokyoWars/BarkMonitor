import importlib.util, json, hashlib, tempfile, os, time, subprocess, unittest
from pathlib import Path
from unittest.mock import patch
import types
HERE=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('updater',HERE/'dashboard_updater.py')
# Avoid loading the production manager during offline tests.
with patch.dict('sys.modules',{'dashboard_release':types.ModuleType('dashboard_release')}):
    u=importlib.util.module_from_spec(spec);spec.loader.exec_module(u)

class TrustTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.p=Path(self.tmp.name);self.root=self.p/'trust';self.root.mkdir(mode=0o700)
        key=self.p/'key'
        subprocess.run(['ssh-keygen','-q','-t','ed25519','-N','','-f',str(key)],check=True)
        pub=' '.join(key.with_suffix('.pub').read_text().split()[:2])
        digest=u.sha(__import__('base64').b64decode(pub.split()[1]))
        self.addCleanup(patch.stopall);patch.object(u,'KEY_SHA',digest).start()
        pin=dict(schema=1,repository='TokyoWars/BarkMonitor',channel=u.BRANCH,scope='dashboard-only',public_key=pub,key_sha256=digest)
        f=self.root/'publisher-pin.json';f.write_bytes(u.canonical(pin));f.chmod(0o600)
        self.key=key
        now=int(time.time())
        self.receipt=dict(schema=1,repository='TokyoWars/BarkMonitor',channel=u.BRANCH,scope='dashboard-only',
            commit=u.RC73_COMMIT,ci_commit=u.RC73_COMMIT,ci_run=53322479754,ci_passed=True,
            release_gate_passed=True,rc=73,package_sha=u.PACKAGE_SHA,source_sha=u.SOURCE_SHA,
            base_sha=u.BASE_SHA,dependencies_sha=u.DEPS_SHA,issued=now,expires=now+1800)
    def sign(self,raw):
        f=self.p/'receipt';f.write_bytes(raw)
        sig=self.p/'receipt.sig'
        if sig.exists():sig.unlink()
        subprocess.run(['ssh-keygen','-Y','sign','-f',str(self.key),'-n',u.NAMESPACE,str(f)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        return sig.read_bytes()
    def test_valid_and_tampered(self):
        raw=u.canonical(self.receipt);sig=self.sign(raw)
        self.assertEqual(u.verify_receipt(raw,sig,u.RC73_COMMIT,root=self.root),self.receipt)
        bad=dict(self.receipt,issued=self.receipt['issued']-1)
        with self.assertRaises(ValueError):u.verify_receipt(u.canonical(bad),sig,u.RC73_COMMIT,root=self.root)
    def test_expiry_wrong_commit_and_scope(self):
        raw=u.canonical(self.receipt);sig=self.sign(raw)
        with self.assertRaises(ValueError):u.verify_receipt(raw,sig,u.RC73_COMMIT,now=self.receipt['expires'],root=self.root)
        with self.assertRaises(ValueError):u.verify_receipt(raw,sig,'a'*40,root=self.root)
        raw=u.canonical(dict(self.receipt,rc=74));sig=self.sign(raw)
        with self.assertRaises(ValueError):u.verify_receipt(raw,sig,u.RC73_COMMIT,root=self.root)
    def test_pin_permissions_and_symlink(self):
        f=self.root/'publisher-pin.json';f.chmod(0o644)
        with self.assertRaises(ValueError):u.read_pin(self.root)
        f.chmod(0o600);f.rename(self.root/'actual');f.symlink_to('actual')
        with self.assertRaises(OSError):u.read_pin(self.root)
    def test_duplicate_fields(self):
        raw=u.canonical(self.receipt);raw=b'{"rc":73,'+raw[1:];sig=self.sign(raw)
        with self.assertRaises(ValueError):u.verify_receipt(raw,sig,u.RC73_COMMIT,root=self.root)
if __name__=='__main__':unittest.main()
