import ast,io,pathlib,types,unittest
import test_rc16_lan as lan

class ApprovalTests(unittest.TestCase):
    def setUp(self):
        self.m,self.ns=lan.prepare()
        s=(pathlib.Path(__file__).with_name('dashboard.py')).read_text();tree=ast.parse(s)
        nodes=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in ('ai_post','admin_origin')]
        exec(compile(ast.Module(body=nodes,type_ignores=[]),'dashboard.py','exec'),self.ns)
        self.calls=[]
        self.m.send=lambda h,b,status=200:setattr(h,'response',(status,b))
    def req(self,**kwargs):
        h=lan.Handler(**kwargs);h.server.store=types.SimpleNamespace(ai_management=types.SimpleNamespace(start_standalone=lambda:self.calls.append('preflight'),start_cutover=lambda rollback=False:self.calls.append('rollback' if rollback else 'cutover')))
        h.rfile=io.BytesIO(b'{}');h.headers.replace_header('Content-Length','2')
        return h
    def test_same_origin_approval(self):
        h=self.req();self.assertTrue(self.ns['ai_post'](h,'/api/ai-management/standalone-preflight'));self.assertEqual(h.response[0],202);self.assertEqual(self.calls,['preflight'])
    def test_fixed_cutover_and_rollback_approval(self):
        for suffix,action in [('standalone-cutover','cutover'),('standalone-rollback','rollback')]:
            h=self.req();self.assertTrue(self.ns['ai_post'](h,'/api/ai-management/'+suffix));self.assertEqual(h.response[0],202);self.assertEqual(self.calls[-1],action)
            h=self.req(peer='192.168.40.12');self.ns['ai_post'](h,'/api/ai-management/'+suffix);self.assertEqual(h.response[0],403)
    def test_untrusted_peer_origin_token_and_body(self):
        for h in [self.req(peer='192.168.40.12'),self.req(origin='http://attacker.invalid'),self.req(token='wrong')]:
            self.assertTrue(self.ns['ai_post'](h,'/api/ai-management/standalone-preflight'));self.assertEqual(h.response[0],403)
        h=self.req();h.rfile=io.BytesIO(b'[]');self.ns['ai_post'](h,'/api/ai-management/standalone-preflight');self.assertEqual(h.response[0],409)
        self.assertEqual(self.calls,[])
if __name__=='__main__':unittest.main()
