import base64, hashlib, json, os, plistlib, subprocess, sys, tempfile, threading, time, unittest
from pathlib import Path
from types import SimpleNamespace
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from unittest.mock import patch
import dashboard as d

ROOT = Path(__file__).resolve().parent
SHADOW = ROOT.parent
MODEL = '0.5-dev1-20261216T222710Z'

def wait(fn, seconds=5):
    end = time.monotonic()+seconds
    while time.monotonic()<end:
        v=fn()
        if v:return v
        time.sleep(.05)
    raise AssertionError('Timeout waiting for transaction')

class Integration(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.home=Path(self.tmp.name);self.a=d.AIManagement(self.home)
        (self.home/'BarkMonitor').mkdir();self.hold=self.home/'BarkMonitor'/'retention-v05.json';self.hold.write_text('{"hold":true,"enabled":false}')
    def tearDown(self):self.tmp.cleanup()
    def test_bundle_exact(self):
        for n,raw,sha in [('shadow_v05.py',d.SHADOW_WRAPPER_CODE,d.SHADOW_WRAPPER_SHA),('shadow_control.py',d.SHADOW_CONTROL_CODE,d.SHADOW_CONTROL_SHA)]:
            self.assertEqual(raw.encode(),(SHADOW/n).read_bytes());self.assertEqual(hashlib.sha256(raw.encode()).hexdigest(),sha);compile(raw,n,'exec')
        compile(d.AI_EVAL_CODE,'eval.py','exec');compile(d.SHADOW_CHILD_CODE,'child.py','exec')
        self.assertEqual(d.shadow_controller(self.home).home,self.home)
    def test_status_and_original_candidate(self):
        p=self.a.root/MODEL;p.mkdir(parents=True);raw=b'test fixture model'
        (p/'prototype.npz').write_bytes(raw);(p/'report.json').write_text(json.dumps(dict(version='0.5-dev1',mode='offline_development_only',production_ready=False,model_created=True,model_sha256=hashlib.sha256(raw).hexdigest(),review_total=84)))
        for n in ('dataset-manifest.json','holdout-results.json'):(p/n).write_text('[]')
        r=self.a.root/'evaluation-dev1-20261217T010000Z';r.mkdir();(r/'report.json').write_text('{"mode":"frozen_post_training_replay","production_ready":false}')
        s=self.a.status();self.assertTrue(s['models'][0]['verified']);self.assertEqual(s['evaluation']['mode'],'frozen_post_training_replay');self.assertEqual(s['shadow']['state'],'unavailable');self.assertFalse(s['production_ready'])
    def test_preflight_hold_lock_and_tamper(self):
        self.hold.write_text('{"hold":false,"enabled":false}')
        with patch('subprocess.Popen') as p:
            with self.assertRaises(ValueError):self.a.start_shadow(True)
            p.assert_not_called()
        self.hold.write_text('{"hold":true,"enabled":false}')
        fd=self.a.lock()
        try:
            with self.assertRaises(BlockingIOError):self.a.start_shadow(True)
            with self.assertRaises(BlockingIOError):self.a.start(evaluation=True)
        finally:os.close(fd)
        with patch.object(d,'SHADOW_WRAPPER_CODE','print("tampered")'),patch('subprocess.Popen') as p:
            with self.assertRaises(ValueError):self.a.start_shadow(True)
            p.assert_not_called()
        with self.assertRaises(ValueError):self.a.start_shadow('enable')
    def test_child_runs_and_fails_closed(self):
        # Real subprocess, but on a temporary fixture, and with an intentionally invalid Mac preflight.
        # Linux must reject before any LaunchAgent call or live file write.
        self.a.start_shadow(True)
        job=wait(lambda: (j if (j:=self.a.status()['job']).get('state')=='failed' else None))
        self.assertIn('Local logged-in Mac required',job['message']);self.assertFalse((self.home/'BarkPrint-Live').exists());self.assertEqual(self.hold.read_text(),'{"hold":true,"enabled":false}')
        fd=wait(lambda: self._trylock());os.close(fd)
    def _trylock(self):
        try:return self.a.lock()
        except BlockingIOError:return None
    def test_http(self):
        s=d.ThreadingHTTPServer(('127.0.0.1',0),d.AIManagementHandler);d.management_web.configure(s,SimpleNamespace(ai_management=self.a),d,'http://192.168.1.150:8765/',True);t=threading.Thread(target=s.serve_forever,daemon=True);t.start();url='http://'+s.management_host
        def req(path,headers=None,body=None):
            try:
                with urlopen(Request(url+path,headers=headers or {},data=body),timeout=3) as r:return r.status,r.read(),r.headers
            except HTTPError as e:return e.code,e.read(),e.headers
        try:
            code,body,headers=req('/ai-management');self.assertEqual(code,200);self.assertIn(b'Approve &amp; enable live shadow',body);self.assertIn(b'Approve &amp; disable live shadow',body);self.assertIn(b'Approve &amp; evaluate existing candidate',body)
            js=body.split(b'<script>',1)[1].split(b'</script>',1)[0];self.assertEqual(js,d.AI_JS.encode());self.assertIn('sha256-'+base64.b64encode(hashlib.sha256(js).digest()).decode(),headers['Content-Security-Policy'])
            code,b,_=req('/api/ai-management/status');self.assertEqual(code,200);self.assertIn('shadow',json.loads(b));self.assertEqual(req('/api/ai-management/status',{'Sec-Fetch-Site':'cross-site'})[0],403)
            h={'Origin':url,'Content-Type':'application/json','X-BarkMonitor-Management-Token':s.management_token}
            with patch.object(self.a,'start_shadow') as start,patch.object(self.a,'start') as offline:
                for mode in ('enable','disable'):
                    path='/api/ai-management/shadow-'+mode
                    for bad in ({'Content-Type':'application/json'},dict(h,Origin='http://evil.example'),dict(h,**{'X-Forwarded-For':'127.0.0.1'}),dict(h,**{'Sec-Fetch-Site':'cross-site'}),dict(h,**{'X-BarkMonitor-Management-Token':'bad'})):
                        self.assertEqual(req(path,bad,b'{}')[0],403)
                    self.assertEqual(req(path,h,b'{"cmd":"arbitrary"}')[0],409)
                start.assert_not_called();self.assertEqual(req('/api/ai-management/shadow-enable',h,b'{}')[0],202);start.assert_called_with(True)
                self.assertEqual(req('/api/ai-management/shadow-disable',h,b'{}')[0],202);start.assert_called_with(False);self.assertEqual(start.call_count,2)
                self.assertEqual(req('/api/ai-management/evaluate',h,b'{}')[0],202);offline.assert_called_with(evaluation=True)
                self.assertEqual(req('/api/ai-management/train',h,b'{}')[0],202);offline.assert_called_with()
                s.management_local=False;self.assertEqual(req('/api/ai-management/shadow-enable',h,b'{}')[0],403);self.assertEqual(start.call_count,2)
        finally:s.shutdown();s.server_close();t.join()
    def test_js_syntax(self):
        subprocess.run(['node','--check','-'],input=d.AI_JS.encode(),check=True,capture_output=True)
    def test_actual_baseline_and_manifest(self):
        # Full dashboard must compile, and source dependencies must be exact.
        raw=(ROOT/'dashboard.py').read_bytes();compile(raw,'dashboard.py','exec')
        self.assertEqual(hashlib.sha256(raw).hexdigest(),'cec12ac99e3aed254f005ce753e916ee428c1deacba977c35e00f3ec6f71afd4')
        self.assertEqual(hashlib.sha1(f'blob {len(raw)}\0'.encode()+raw).hexdigest(),'0f23521343da19b963ea8f82f3adbfc2f1b4764d')
        self.assertEqual(hashlib.sha256((SHADOW/'barkprint-v04.py').read_bytes()).hexdigest(),'610ee37caf53e665f7b2b10300b3fbc24a712c65535e40badc8eb8c38c4fc0bb')
        for n,sha in {'approval_bridge.py':'69a21a828c075974cb94d94687b3d79efa133a90d3c66b5fea7f035885fe563b','checkpoint_verify.py':'480b7f6255233d9870be91d9f81bc75d11113122fc7e3168162cbeb1f578aae2','management.py':'26907c730676a460112a1d38e3402693f07dae39e82958925c68b849d61cb8cc','management_web.py':'2cd552942c886b79dd21a3fa15e51d6c2f87d2f23a7b03c6b91bb44633538a0d'}.items():self.assertEqual(hashlib.sha256((ROOT/n).read_bytes()).hexdigest(),sha)
if __name__=='__main__':unittest.main(verbosity=2)
