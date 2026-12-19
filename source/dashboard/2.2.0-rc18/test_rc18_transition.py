import hashlib,json,os,pathlib,plistlib,tempfile,time,unittest
from contextlib import nullcontext
from unittest.mock import patch
import transition as t

class Fixture(t.StandaloneTransition):
    def __init__(self,home,fail=False):
        super().__init__(home,b'parallel-wrapper',t.sha(b'parallel-wrapper'),b'new-standalone',t.sha(b'new-standalone'));self.fail=fail;self.calls=[];self.loaded=True
        self.live.mkdir();self.dev.mkdir();self.plist.parent.mkdir(parents=True);self.wrapper.write_bytes(b'parallel-wrapper')
        self.initial=plistlib.dumps({'Label':t.LABEL,'ProgramArguments':['/usr/bin/python3',str(self.wrapper),'--run'],'RunAtLoad':True,'KeepAlive':True})
        self.plist.write_bytes(self.initial)
        self.ap={'session':'unchanged','threshold':.3}
    def preflight(self):return self.initial,plistlib.loads(self.initial),{'run_id':'20261219T120000Z-12345678'},self.ap,{'state':'passed'}
    def unload(self):self.calls.append('unload BarkPrint');self.loaded=False
    def idle_lock(self):return nullcontext()
    def start(self):self.calls.append('start BarkPrint');self.loaded=True
    def registered(self):return self.loaded
    def verify_independent(self,*args):
        self.calls.append('pilot')
        if self.fail:raise ValueError('fixture capture failure')
        return {'audit':{'verified':True},'apple':self.ap,'capture_seconds':305}
    def verify_path(self,oldrun,path):
        self.calls.append('verify parallel');assert path==str(self.wrapper)
        return {'state':'running'}
class TransitionTests(unittest.TestCase):
    def setUp(self):self.temp=tempfile.TemporaryDirectory();self.home=pathlib.Path(self.temp.name)
    def tearDown(self):self.temp.cleanup()
    def test_failed_pilot_restores_exact_prior_plist(self):
        c=Fixture(self.home,True);r=c.cutover()
        self.assertEqual(r['state'],'rolled_back');self.assertEqual(c.plist.read_bytes(),c.initial)
        self.assertEqual(c.plist.with_name(r['backup']).read_bytes(),c.initial)
        self.assertEqual(c.calls,['unload BarkPrint','start BarkPrint','pilot','unload BarkPrint','start BarkPrint','verify parallel'])
    def test_success_then_manual_rollback(self):
        c=Fixture(self.home);r=c.cutover()
        self.assertEqual(r['state'],'complete');self.assertEqual(plistlib.loads(c.plist.read_bytes())['ProgramArguments'][1],str(c.independent))
        self.assertEqual(c.rollback()['state'],'rolled_back');self.assertEqual(c.plist.read_bytes(),c.initial)
    def test_tampered_configuration_refuses_rollback(self):
        c=Fixture(self.home);c.cutover();p=plistlib.loads(c.plist.read_bytes());p['Label']='unexpected';c.plist.write_bytes(plistlib.dumps(p))
        with self.assertRaises(ValueError):c.rollback()
        self.assertEqual(plistlib.loads(c.plist.read_bytes())['Label'],'unexpected')
    def test_unexpected_existing_runtime_refuses_before_unload(self):
        c=Fixture(self.home);c.independent.write_bytes(b'other')
        with self.assertRaises(ValueError):c.cutover()
        self.assertEqual(c.calls,[]);self.assertEqual(c.plist.read_bytes(),c.initial)
    def test_apple_check_requires_availability_and_no_suppression(self):
        c=Fixture(self.home)
        h={'recent_status':True,'latest_session':'abc','live':{'micState':'signal_present','suppressed':0,'recorderVersion':'0.5.1'},'settings':{'threshold':.3},'retention':{'hold':True,'enabled':False}}
        self.assertEqual(c.apple(h)['session'],'abc')
        h['live']['suppressed']=1
        with self.assertRaises(ValueError):c.apple(h)
if __name__=='__main__':unittest.main()
