import json, os, plistlib, tempfile, unittest
from pathlib import Path
from contextlib import nullcontext
from unittest.mock import patch
import shadow_control as s

class Tests(unittest.TestCase):
    def fixture(self, root):
        code=b'print("test")\n'; c=s.ShadowControl(root,code,s.sha(code));c.live.mkdir();c.plist.parent.mkdir(parents=True);c.base.write_bytes(b'baseline')
        data={'Label':s.LABEL,'ProgramArguments':['/some/python',str(c.base),'--run'],'KeepAlive':True}
        original=plistlib.dumps(data);c.plist.write_bytes(original)
        c.check=lambda enabled:(c.plist.read_bytes(),plistlib.loads(c.plist.read_bytes()),{'run_id':'20261216T204639Z-d606f58a'})
        c.unload=lambda:None;c.idle_lock=lambda:nullcontext();c.start=lambda:None;c.verify=lambda old,enabled:{'enabled':enabled};return c,original
    def test_enable_disable(self):
        with tempfile.TemporaryDirectory() as d:
            c,old=self.fixture(Path(d));self.assertEqual(c.change(True)['state'],'complete');self.assertEqual(plistlib.loads(c.plist.read_bytes())['ProgramArguments'][1],str(c.wrapper));self.assertEqual(c.wrapper.read_bytes(),c.code);self.assertEqual(c.base.read_bytes(),b'baseline')
            self.assertEqual(c.change(True)['state'],'unchanged');self.assertEqual(c.change(False)['state'],'complete');self.assertEqual(plistlib.loads(c.plist.read_bytes()),plistlib.loads(old));self.assertEqual(len(list(c.plist.parent.glob('*.before-shadow-*'))),2)
    def test_rollback(self):
        with tempfile.TemporaryDirectory() as d:
            c,old=self.fixture(Path(d))
            def verify(oldrun,enabled):
                if enabled:raise RuntimeError('shadow failed')
                return {'enabled':False}
            c.verify=verify;self.assertEqual(c.change(True)['state'],'rolled_back');self.assertEqual(c.plist.read_bytes(),old);self.assertEqual(c.base.read_bytes(),b'baseline')
    def test_unknown_wrapper(self):
        with tempfile.TemporaryDirectory() as d:
            c,old=self.fixture(Path(d));c.wrapper.write_bytes(b'unknown')
            with self.assertRaises(ValueError):c.change(True)
            self.assertEqual(c.plist.read_bytes(),old);self.assertEqual(c.wrapper.read_bytes(),b'unknown')
    def test_status(self):
        with tempfile.TemporaryDirectory() as d:
            c,old=self.fixture(Path(d));c.change(True);run='20261216T204639Z-d606f58a';p=c.live/'runs'/run;p.mkdir(parents=True)
            import datetime as dt
            now=dt.datetime.now(dt.timezone.utc).isoformat();(c.live/'status.json').write_text(json.dumps({'run_id':run,'pid':123,'status':'running','updated_utc':now}));w={'run_id':run,'pid':123,'model_sha256':s.MODEL_SHA,'mode':'metadata_only_live_shadow','state':'running','updated_utc':now};(p/'v05-shadow-status.json').write_text(json.dumps(w));self.assertEqual(c.status()['state'],'running');w['pid']=456;(p/'v05-shadow-status.json').write_text(json.dumps(w));self.assertEqual(c.status()['state'],'waiting_or_unavailable')
if __name__=='__main__':unittest.main(verbosity=2)
