import base64,collections,datetime as dt,hashlib,io,json,os,struct,sys,tempfile,threading,unittest,zlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.request import Request,urlopen
from urllib.error import HTTPError
import numpy as np
D=Path(__file__).resolve().parent
sys.path.insert(0,str(D/'dashboard'));import dashboard as d
E={'dt':dt,'collections':collections,'np':np,'io':io,'MARGIN':.15}
exec(d.AI_EVAL_CODE,E)
class Test(unittest.TestCase):
 def test_selection(self):
  t=E['EVAL_CUTOFF'];mk=lambda k,a,b,l='N':dict(sha256=k,start=t+a,end=t+b,label=l)
  m=[mk('used',-100,-90)];doc={'reviews':{str(i):r for i,r in enumerate([mk('old',-10,0),mk('used',5,15),mk('new',10,20,'T'),mk('overlap',15,25),mk('unsure',30,40,'U'),mk('other',50,60,'O')])}}
  a,x=E['eval_select'](doc,m);self.assertEqual([r['sha256'] for r in a],['other']);self.assertEqual(x['pre_freeze_or_training'],4);self.assertEqual(x['unsure'],1)
  m=[mk('used',-500,-400)];a,x=E['eval_select'](doc,m);self.assertEqual([r['sha256'] for r in a],['new','other']);self.assertEqual(x['overlap'],1)
 def test_bank(self):
  out=io.BytesIO();v=np.zeros((2,64));np.savez_compressed(out,mu=np.zeros(64),sd=np.ones(64),**{f'{k}_{i}':v for k in ('T','N') for i in range(3)});m=E['eval_bank'](out.getvalue());self.assertEqual(set(m[2]),{'T','N'})
  out=io.BytesIO();np.savez(out,mu=np.zeros(64),sd=np.zeros(64));self.assertRaises(ValueError,E['eval_bank'],out.getvalue())
 def test_replay(self):
  calls=[];base=SimpleNamespace(classify_block=lambda x,m,new_seconds:calls.append((len(x),new_seconds)) or [(0,.14)])
  E['features']=lambda x,b:(np.zeros((1,64)),None,None);E['scores']=lambda f,m:{'bark_like_margin':np.array([.16])}
  result=E['eval_compare'](np.zeros(48000*3,dtype='int16'),base,None,None);self.assertEqual(result,dict(v05_strong=True,v04_strong=False,v04_possible_or_strong=True));self.assertEqual(calls,[(96000,2),(144000,1)])
 def test_delta(self):
  a=(D.parent/'rc8-dev/dashboard/dashboard.py').read_bytes();p=json.loads((D/'release.json').read_text());self.assertEqual(hashlib.sha256(a).hexdigest(),p['base_sha256']);raw=zlib.decompress(base64.b64decode(p['delta']));i=0;out=bytearray()
  while i<len(raw):
   op=raw[i:i+1];i+=1
   if op==b'C':off,n=struct.unpack_from('>II',raw,i);i+=8;out+=a[off:off+n]
   elif op==b'L':n=struct.unpack_from('>I',raw,i)[0];i+=4;out+=raw[i:i+n];i+=n
   else:raise AssertionError(op)
  self.assertEqual(bytes(out),(D/'dashboard/dashboard.py').read_bytes());self.assertEqual(hashlib.sha256(out).hexdigest(),p['manifest']['sha256']);compile(out,'dashboard.py','exec');compile(d.AI_EVAL_CODE,'eval.py','exec')
 def test_http(self):
  with tempfile.TemporaryDirectory() as tmp:
   a=d.AIManagement(Path(tmp));store=SimpleNamespace(ai_management=a);s=d.ThreadingHTTPServer(('127.0.0.1',0),d.AIManagementHandler);d.management_web.configure(s,store,d,'http://192.168.1.150:8765/',True);t=threading.Thread(target=s.serve_forever,daemon=True);t.start();url='http://'+s.management_host
   def request(path,headers={},body=None):
    try:
     with urlopen(Request(url+path,headers=headers,data=body),timeout=3) as r:return r.status,r.read()
    except HTTPError as e:return e.code,e.read()
   try:
    status,b=request('/ai-management');self.assertEqual(status,200);self.assertIn(b'Approve &amp; evaluate existing candidate',b);self.assertIsNone(json.loads(request('/api/ai-management/status')[1])['evaluation']);h={'Origin':url,'Content-Type':'application/json','X-BarkMonitor-Management-Token':s.management_token}
    with patch.object(a,'start') as start:
     self.assertEqual(request('/api/ai-management/evaluate',{'Content-Type':'application/json'},b'{}')[0],403);self.assertEqual(request('/api/ai-management/evaluate',dict(h,Origin='http://evil.example'),b'{}')[0],403);self.assertEqual(request('/api/ai-management/evaluate',h,b'{"id":"bad"}')[0],409);start.assert_not_called();self.assertEqual(request('/api/ai-management/evaluate',h,b'{}')[0],202);start.assert_called_once_with(evaluation=True)
   finally:s.shutdown();s.server_close();t.join()
if __name__=='__main__':unittest.main(verbosity=2)
