import base64,hashlib,json,os,struct,sys,tempfile,threading,unittest,zlib
from pathlib import Path
from types import SimpleNamespace
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from unittest.mock import patch
D=Path(__file__).resolve().parent
sys.path.insert(0,str(D/'dashboard'))
import dashboard as d
class Test(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.home=Path(self.tmp.name); self.a=d.AIManagement(self.home)
        p=self.home/'BarkMonitor';p.mkdir();(p/'retention-v05.json').write_text('{"hold":true,"enabled":false}')
    def tearDown(self):self.tmp.cleanup()
    def fixture(self):
        p=self.a.root/'0.5-dev1-20261216T222710Z';p.mkdir(parents=True)
        raw=b'fake test model';(p/'prototype.npz').write_bytes(raw)
        (p/'report.json').write_text(json.dumps(dict(version='0.5-dev1',mode='offline_development_only',production_ready=False,model_created=True,model_sha256=hashlib.sha256(raw).hexdigest(),review_total=84)))
        for n in ('dataset-manifest.json','holdout-results.json'):(p/n).write_text('[]')
        return p
    def test_verify(self):
        p=self.fixture();self.assertTrue(self.a.model_list()[0]['verified']);(p/'prototype.npz').write_bytes(b'wrong');self.assertFalse(self.a.model_list()[0]['verified'])
    def test_lock(self):
        fd=self.a.lock()
        try:
            with self.assertRaises(BlockingIOError):self.a.lock()
        finally:os.close(fd)
        d.atomic_json(self.a.root/'browser-training.json',{'state':'running'});self.assertEqual(self.a.status()['job']['state'],'interrupted')
    def test_hold(self):
        (self.home/'BarkMonitor'/'retention-v05.json').write_text('{"hold":false,"enabled":false}')
        with self.assertRaises(ValueError):self.a.start()
    def test_bad_package(self):
        fd=self.a.lock()
        with patch('subprocess.run'),patch('subprocess.check_output',return_value=b'{}'):
            self.a.run(fd,{'state':'running'})
        self.assertEqual(self.a.status()['job']['state'],'failed')
    def test_http(self):
        self.fixture();store=SimpleNamespace(ai_management=self.a)
        s=d.ThreadingHTTPServer(('127.0.0.1',0),d.AIManagementHandler);d.management_web.configure(s,store,d,'http://192.168.1.150:8765/',True)
        t=threading.Thread(target=s.serve_forever,daemon=True);t.start();url='http://'+s.management_host
        def request(path,headers={},body=None):
            try:
                with urlopen(Request(url+path,headers=headers,data=body),timeout=3) as r:return r.status,r.read()
            except HTTPError as e:return e.code,e.read()
        try:
            self.assertEqual(request('/ai-management',{'Sec-Fetch-Site':'cross-site'})[0],200)
            self.assertEqual(request('/api/ai-management/status',{'Sec-Fetch-Site':'cross-site'})[0],403)
            status,b=request('/api/ai-management/status');self.assertEqual(status,200);self.assertTrue(json.loads(b)['models'][0]['verified'])
            h={'Origin':url,'Content-Type':'application/json','X-BarkMonitor-Management-Token':s.management_token}
            with patch.object(self.a,'start') as start:
                self.assertEqual(request('/api/ai-management/train',{'Content-Type':'application/json'},b'{}')[0],403)
                self.assertEqual(request('/api/ai-management/train',dict(h,Origin='http://evil.example'),b'{}')[0],403)
                self.assertEqual(request('/api/ai-management/train',dict(h,**{'X-Forwarded-For':'127.0.0.1'}),b'{}')[0],403)
                self.assertEqual(request('/api/ai-management/train',h,b'{"cmd":"bad"}')[0],409)
                start.assert_not_called();self.assertEqual(request('/api/ai-management/train',h,b'{}')[0],202);start.assert_called_once()
                s.management_local=False;self.assertEqual(request('/api/ai-management/train',h,b'{}')[0],403)
        finally:s.shutdown();s.server_close();t.join()
    def test_delta(self):
        base=next(D.parent.glob('679*.py')).read_bytes();p=json.loads((D/'release.json').read_text());raw=zlib.decompress(base64.b64decode(p['delta']));i=0;out=bytearray()
        while i<len(raw):
            op=raw[i:i+1];i+=1
            if op==b'C':a,n=struct.unpack_from('>II',raw,i);i+=8;out+=base[a:a+n]
            elif op==b'L':n,=struct.unpack_from('>I',raw,i);i+=4;out+=raw[i:i+n];i+=n
            else:raise AssertionError(op)
        self.assertEqual(bytes(out),(D/'dashboard/dashboard.py').read_bytes());self.assertEqual(hashlib.sha256(out).hexdigest(),p['manifest']['sha256']);compile(out,'dashboard.py','exec')
if __name__=='__main__':unittest.main(verbosity=2)
