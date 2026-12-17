import json, os, plistlib, subprocess, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import shadow_control as c

class Clock:
    def __init__(self): self.t=0
    def monotonic(self):return self.t
    def sleep(self,n):self.t+=n

class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.h=Path(self.tmp.name);self.code=b'print("shadow")\n';self.a=c.ShadowControl(self.h,self.code,c.sha(self.code));self.a.live.mkdir();self.a.plist.parent.mkdir(parents=True);self.a.base.write_bytes(b'baseline');self.a.plist.write_bytes(plistlib.dumps({'Label':c.LABEL,'ProgramArguments':['/bin/sh',str(self.a.base),'--run'],'RunAtLoad':True,'KeepAlive':True}));self.old=self.a.plist.read_bytes();(self.a.live/'service.lock').touch();(self.h/'BarkMonitor').mkdir();self.hold=self.h/'BarkMonitor'/'retention-v05.json';self.hold.write_text('{"hold":true,"enabled":false}');(self.a.live/'reference.npz').write_bytes(b'ref');(self.a.live/'capture').write_bytes(b'capture');m=self.h/'BarkPrint-Development'/c.MODEL_ID;m.mkdir(parents=True);(m/'prototype.npz').write_bytes(b'model');self.run='20261216T204639Z-d606f58a';self.s={'run_id':self.run,'pid':123,'status':'stopped_by_user','updated_utc':'2026-12-16T20:46:39+00:00','script_sha256':c.sha(b'baseline'),'reference_sha256':c.sha(b'ref'),'capture_sha256':c.sha(b'capture'),'audio_budget_bytes':10*1024**3,'minimum_free_bytes':10*1024**3};(self.a.live/'status.json').write_text(json.dumps(self.s));(self.a.live/'config.json').write_text(json.dumps({k:self.s[k] for k in ('reference_sha256','capture_sha256')}));self.audio=self.a.live/'evidence.wav';self.audio.write_bytes(b'unchanged evidence');self.a.pid=lambda:None
    def tearDown(self):self.tmp.cleanup()
    def constants(self):return patch.multiple(c,BASE_SHA=c.sha(b'baseline'),REF_SHA=c.sha(b'ref'),CAPTURE_SHA=c.sha(b'capture'),MODEL_SHA=c.sha(b'model'))
    def check(self,enable=True):
        with self.constants(),patch.object(c.sys,'platform','darwin'),patch.object(c.os,'getuid',return_value=501),patch.object(c.shutil,'disk_usage',return_value=type('D',(),{'free':100*1024**3})()):return self.a.check(enable)
    def test_stopped_preflight(self):
        self.assertEqual(self.check()[2]['status'],'stopped_by_user');self.assertTrue(self.a.status()['recovery_eligible']);self.assertEqual(self.a.status()['state'],'stopped')
    def test_unknown_pid(self):
        self.a.pid=lambda:999
        with self.assertRaisesRegex(ValueError,'Unknown BarkPrint'):self.check()
        self.assertEqual(self.a.plist.read_bytes(),self.old)
    def test_hold(self):
        self.hold.write_text('{"hold":false,"enabled":false}')
        with self.assertRaisesRegex(ValueError,'Evidence hold'):self.check()
    def test_delay(self):
        clock=Clock();self.a.registered=lambda:clock.t<3;calls=[];self.a.action=lambda *a:calls.append(a)
        with patch.object(c,'time',clock):self.a.unload()
        self.assertEqual(calls,[('bootout',self.a.target)]);self.assertEqual(clock.t,3)
    def test_alternate(self):
        clock=Clock();self.a.registered=lambda:clock.t<32;calls=[];self.a.action=lambda *a:calls.append(a)
        with patch.object(c,'time',clock):self.a.unload()
        self.assertEqual(calls,[('bootout',self.a.target),('bootout',self.a.domain,str(self.a.plist))]);self.assertEqual(clock.t,32)
    def test_domain_error(self):
        self.a.command=lambda *a:subprocess.CompletedProcess(a,1,'','Permission denied')
        with self.assertRaisesRegex(RuntimeError,'Cannot inspect'):self.a.registered()
    def test_not_found(self):
        self.a.command=lambda *a:subprocess.CompletedProcess(a,0,'gui domain','') if a[-1]==self.a.domain else subprocess.CompletedProcess(a,113,'','Could not find service')
        self.assertFalse(self.a.registered())
    def fixture_change(self):
        self.a.check=lambda enable:(self.old,plistlib.loads(self.old),self.s);self.a.unload=lambda:None;self.a.start=lambda:None;self.a.registered=lambda:False;self.a.verify=lambda old,enable:{'enabled':enable,'original_barkprint_fresh':True}
    def test_direct_enable(self):
        self.fixture_change();r=self.a.change(True);self.assertEqual(r['state'],'complete');self.assertEqual(plistlib.loads(self.a.plist.read_bytes())['ProgramArguments'][1],str(self.a.wrapper));self.assertEqual(self.a.wrapper.read_bytes(),self.code);self.assertEqual(self.a.base.read_bytes(),b'baseline');self.assertEqual(self.audio.read_bytes(),b'unchanged evidence');self.assertEqual((self.a.plist.parent/r['backup']).read_bytes(),self.old)
    def test_failed_unload_recovers_registered_baseline(self):
        self.fixture_change();calls=[];self.a.registered=lambda:True
        def fail():calls.append('unload');raise RuntimeError('busy')
        self.a.unload=fail;self.a.start=lambda:calls.append('start');r=self.a.change(True);self.assertEqual(r['state'],'rolled_back');self.assertEqual(calls,['unload','start']);self.assertEqual(self.a.plist.read_bytes(),self.old)
    def test_failed_shadow_restores_baseline(self):
        self.fixture_change()
        def verify(old,enabled):
            if enabled:raise RuntimeError('shadow failed')
            return {'enabled':False}
        self.a.verify=verify;r=self.a.change(True);self.assertEqual(r['state'],'rolled_back');self.assertEqual(self.a.plist.read_bytes(),self.old);self.assertEqual(self.audio.read_bytes(),b'unchanged evidence')
    def test_recovery_disabled_from_stopped(self):
        self.fixture_change();r=self.a.change(False);self.assertEqual(r['state'],'complete');self.assertEqual(plistlib.loads(self.a.plist.read_bytes()),plistlib.loads(self.old))
    def test_start_registered_idle(self):
        self.a.registered=lambda:True;calls=[];self.a.action=lambda *a:calls.append(a) or subprocess.CompletedProcess(a,0,'','');self.a.start();self.assertEqual(calls,[('kickstart',self.a.target)])
    def test_start_registered_running(self):
        self.a.registered=lambda:True;self.a.pid=lambda:123;calls=[];self.a.action=lambda *a:calls.append(a);self.a.start();self.assertEqual(calls,[])
    def test_bootstrap_failure(self):
        self.a.registered=lambda:False;self.a.action=lambda *a:subprocess.CompletedProcess(a,5,'','input/output error')
        with self.assertRaisesRegex(RuntimeError,'input/output error'):self.a.start()
    def test_wrong_wrapper(self):
        self.fixture_change();self.a.wrapper.write_bytes(b'unknown')
        with self.assertRaisesRegex(ValueError,'Unexpected existing wrapper'):self.a.change(True)
        self.assertEqual(self.a.plist.read_bytes(),self.old)
if __name__=='__main__':unittest.main(verbosity=2)
