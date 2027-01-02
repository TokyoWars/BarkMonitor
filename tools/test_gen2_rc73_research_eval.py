import ast
import base64
import hashlib
import io
import os
from pathlib import Path
import tempfile
import threading
import types
import unittest
import zipfile

import gen2_build_dashboard_preflight_draft as draft
import gen2_build_rc73_research_eval as builder

BASE=Path(os.environ['GEN2_RC72_SOURCE'])
PRE=Path(__file__).parent
RESEARCH=Path(os.environ.get('GEN2_RESEARCH_SOURCE_DIR',str(PRE)))

class CandidateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base=BASE.read_bytes();cls.code=builder.build(cls.base,PRE,RESEARCH);cls.tree=ast.parse(cls.code)
    def test_proof_reconstructs_exact_rc72_and_is_reproducible(self):
        self.assertEqual(self.code,builder.build(self.base,PRE,RESEARCH))
        values={n.targets[0].id:ast.literal_eval(n.value) for n in self.tree.body if isinstance(n,ast.Assign) and len(n.targets)==1 and isinstance(n.targets[0],ast.Name) and n.targets[0].id=='M73_BLOCK_SHA'}
        fn=next(n for n in self.tree.body if isinstance(n,ast.FunctionDef) and n.name=='m73_restore_rc72')
        ns={'hashlib':hashlib,**values};exec(compile(ast.fix_missing_locations(ast.Module(body=[fn],type_ignores=[])),'<proof>','exec'),ns)
        self.assertEqual(ns['m73_restore_rc72'](self.code),self.base)
        with self.assertRaises(ValueError):ns['m73_restore_rc72'](self.code.replace(b'Evaluate saved blind reviews',b'Evaluate changed blind reviews'))
    def test_payload_is_fixed_and_complete(self):
        values={n.targets[0].id:ast.literal_eval(n.value) for n in self.tree.body if isinstance(n,ast.Assign) and len(n.targets)==1 and isinstance(n.targets[0],ast.Name) and n.targets[0].id in ('_re_payload','_re_sha')}
        raw=base64.b64decode(values['_re_payload'],validate=True)
        self.assertEqual(hashlib.sha256(raw).hexdigest(),values['_re_sha'])
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            self.assertEqual(z.read('__main__.py'),builder.MAIN)
            for name in builder.PINS:self.assertEqual(z.read(name),(RESEARCH/name).read_bytes())
    def test_rejects_untrusted_research_source(self):
        with tempfile.TemporaryDirectory() as d:
            for n in builder.PINS:(Path(d)/n).write_bytes((RESEARCH/n).read_bytes())
            with (Path(d)/'prospective_eval.py').open('ab') as f:f.write(b'\n')
            with self.assertRaises(ValueError):builder.build(self.base,PRE,d)
    def test_authenticated_fixed_route_and_no_model_activation(self):
        block=self.code.split(draft.BEGIN,1)[1].split(draft.END,1)[0]
        for item in (b"X-BarkMonitor-Management-Token",b"admin_origin(h)",b"check_protection",b"gen2-research-eval/run",b"production_ready"):
            self.assertIn(item,block)
        self.assertNotIn(b"--train",builder.MAIN)
    def test_request_rejects_wrong_origin_and_accepts_fixed_body(self):
        block=self.code.split(draft.BEGIN,1)[1].split(draft.END,1)[0]
        tree=ast.parse(block)
        fn=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='ai_post'][-1]
        responses=[];protected=[];fds=[]
        class Manager:
            home=Path('/tmp')
            def safe_root(self):return self.home/'BarkPrint-Development'
            def lock(self):
                read,write=os.pipe();os.close(write);fds.append(read);return read
        class FakeThread:
            def __init__(self,**kwargs):pass
            def start(self):pass
        manager=Manager()
        web=types.SimpleNamespace(exact_header=lambda h,k,v:h.headers.get(k)==v,
            send=lambda h,data,status=200:responses.append((status,data)),
            m=types.SimpleNamespace(check_protection=lambda p:protected.append(p)))
        ns={'_re_old_post':lambda h,p:False,'ai_admin':lambda h:True,'management_web':web,
            'admin_origin':lambda h:'http://localhost','_re_guard':threading.Lock(),
            '_re_state':{'state':'not_started'},'_re_run':lambda *a:None,
            'threading':types.SimpleNamespace(Thread=FakeThread),'os':os}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[fn],type_ignores=[])),'<route>','exec'),ns)
        class Headers(dict):
            def get_all(self,k,default=None):return [self[k]] if k in self else default
        class Handler:
            headers=Headers({'Origin':'http://wrong','Sec-Fetch-Site':'same-origin','X-BarkMonitor-Management-Token':'token','Content-Type':'application/json','Content-Length':'2'})
            server=types.SimpleNamespace(management_token='token',store=types.SimpleNamespace(ai_management=manager))
            connection=types.SimpleNamespace(settimeout=lambda n:None)
            rfile=io.BytesIO(b'{}')
        h=Handler();ns['ai_post'](h,'/api/ai-management/gen2-research-eval/run')
        self.assertEqual(responses[-1][0],403);self.assertFalse(protected)
        h.headers=Headers(h.headers,Origin='http://localhost');h.rfile=io.BytesIO(b'{}')
        try:
            h.rfile=io.BytesIO(b'{}');ns['ai_post'](h,'/api/ai-management/gen2-research-eval/run')
            self.assertEqual(responses[-1][0],202);self.assertEqual(ns['_re_state']['state'],'running')
            self.assertEqual(protected,[Path('/tmp/BarkMonitor')])
            ns['ai_post'](h,'/api/ai-management/gen2-research-eval/run')
            self.assertEqual(responses[-1][0],409)
        finally:
            for fd in fds:os.close(fd)

if __name__=='__main__':unittest.main()
