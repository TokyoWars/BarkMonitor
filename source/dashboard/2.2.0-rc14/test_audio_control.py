"""Test extension against an isolated mock of fixed local service boundaries."""
import datetime as dt, hashlib,json,os,plistlib,re,tempfile,time,unittest
from pathlib import Path
from contextlib import nullcontext
from unittest.mock import patch
LABEL='local.barkprint.live.v04';MODEL_SHA='a'*64;REF_SHA='b'*64;BASE_SHA='c'*64;CAPTURE_SHA='d'*64
RUN_RE=re.compile(r'\d{8}T\d{6}Z-[0-9a-f]{8}\Z');TERMINAL=('stopped_by_user','completed','failed')
sha=lambda b:hashlib.sha256(b).hexdigest()
LEGACY_WRAPPER_SHA=sha(b'legacy')
read=lambda path,limit=1024**2:path.read_bytes()
replace=lambda path,data,mode=0o600:path.write_bytes(data)
recent=lambda s:True
class ShadowControl:
    def __init__(self,home,code,digest):
        self.home=Path(home);self.live=self.home/'BarkPrint-Live';self.base=self.live/'barkprint-v04.py';self.wrapper=self.live/'barkprint-v05-shadow.py';self.plist=self.home/'service.plist';self.code=code;self.wrapper_sha=digest;self.actions=[]
    def check(self,enable):
        raw=read(self.plist);p=plistlib.loads(raw)
        if p['ProgramArguments'][1] not in (str(self.base),str(self.wrapper)):raise ValueError('Unexpected arguments')
        if enable and sha(self.code)!=self.wrapper_sha:raise ValueError('Code mismatch')
        return raw,p,json.loads(read(self.live/'status.json'))
    def idle_lock(self):return nullcontext()
    def registered(self):return False
    def unload(self):pass
    def start(self):pass
# Source file is appended to the namespace exactly as in dashboard bundle.
exec(compile(Path(__file__).with_name('audio_control.py').read_bytes(),'audio_control.py','exec'))
class UpgradeTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.h=Path(self.tmp.name);self.c=ShadowControl(self.h,b'audio',sha(b'audio'));self.c.live.mkdir();self.c.base.write_bytes(b'base');self.c.legacy.write_bytes(b'legacy');self.old=plistlib.dumps({'Label':LABEL,'ProgramArguments':['/bin/python3',str(self.c.legacy),'--run'],'KeepAlive':True});self.c.plist.write_bytes(self.old);self.run='20261217T045631Z-2c5bc68f';self.s={'run_id':self.run,'pid':123,'status':'running','capture_seconds':10,'script_sha256':BASE_SHA,'reference_sha256':REF_SHA,'capture_sha256':CAPTURE_SHA};(self.c.live/'status.json').write_text(json.dumps(self.s));self.dir=self.c.live/'runs'/self.run;self.dir.mkdir(parents=True);self.worker={'run_id':self.run,'pid':123,'model_sha256':MODEL_SHA,'reference_sha256':REF_SHA,'mode':'metadata_only_live_shadow','suppression':False,'state':'running','scored_blocks':5,'errors':0,'dropped_blocks':0};(self.dir/'v05-shadow-status.json').write_text(json.dumps(self.worker));self.c.pid=lambda:123;self.audio=self.c.live/'evidence.wav';self.audio.write_bytes(b'unchanged')
    def test_legacy_healthy_is_upgradeable(self):
        self.assertTrue(self.c.status()['enabled']);self.assertFalse(self.c.status()['audio_enabled']);self.assertEqual(self.c.check(True)[0],self.old);self.assertEqual(self.c.wrapper.name,'barkprint-v05-audio.py')
    def test_success_preserves_legacy_and_evidence(self):
        self.c.verify_path=lambda old,path:{'state':'running','audio_enabled':path==str(self.c.wrapper)}
        r=self.c.change(True);self.assertEqual(r['state'],'complete');self.assertEqual(plistlib.loads(self.c.plist.read_bytes())['ProgramArguments'][1],str(self.c.wrapper));self.assertEqual(self.c.wrapper.read_bytes(),b'audio');self.assertEqual(self.c.legacy.read_bytes(),b'legacy');self.assertEqual(self.audio.read_bytes(),b'unchanged');self.assertEqual((self.c.plist.parent/r['backup']).read_bytes(),self.old)
    def test_failed_upgrade_restores_legacy(self):
        def verify(old,path):
            if path==str(self.c.wrapper):raise RuntimeError('audio worker failed')
            self.assertEqual(path,str(self.c.legacy));return {'state':'running'}
        self.c.verify_path=verify;r=self.c.change(True);self.assertEqual(r['state'],'rolled_back');self.assertEqual(self.c.plist.read_bytes(),self.old)
    def test_legacy_failed_fallback_to_baseline(self):
        def verify(old,path):
            if path!=str(self.c.base):raise RuntimeError('worker failed')
            return {'enabled':False}
        self.c.verify_path=verify;r=self.c.change(True);self.assertEqual(r['state'],'rolled_back');self.assertEqual(plistlib.loads(self.c.plist.read_bytes())['ProgramArguments'][1],str(self.c.base))
    def test_unknown_legacy_refused(self):
        self.c.legacy.write_bytes(b'unknown')
        with self.assertRaises(ValueError):self.c.change(True)
        self.assertEqual(self.c.plist.read_bytes(),self.old);self.assertFalse(self.c.wrapper.exists())
    def test_existing_unknown_audio_refused(self):
        self.c.wrapper.write_bytes(b'unknown')
        with self.assertRaises(ValueError):self.c.change(True)
        self.assertEqual(self.c.plist.read_bytes(),self.old)
    def test_mode_mismatch_not_healthy(self):
        self.worker['mode']='audio_linked_live_shadow';(self.dir/'v05-shadow-status.json').write_text(json.dumps(self.worker));self.assertNotEqual(self.c.status()['state'],'running')
    def test_disable_uses_baseline(self):
        self.c.verify_path=lambda old,path:{'enabled':path!=str(self.c.base)};self.assertEqual(self.c.change(False)['state'],'complete');self.assertEqual(plistlib.loads(self.c.plist.read_bytes())['ProgramArguments'][1],str(self.c.base))
if __name__=='__main__':unittest.main()
