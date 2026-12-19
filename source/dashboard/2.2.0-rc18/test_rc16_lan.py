"""Test actual pinned management endpoints with fake request and execution only."""
import ast,contextlib,email.message,hashlib,importlib.util,ipaddress,io,json,os,pathlib,secrets,sys,types,unittest
HERE=pathlib.Path(__file__).resolve().parent
SHA='2cd552942c886b79dd21a3fa15e51d6c2f87d2f23a7b03c6b91bb44633538a0d'
def prepare():
    path=HERE/'management_web.py'
    if not path.exists():path=pathlib.Path(os.environ.get('BARKMONITOR_APP',str(pathlib.Path.home()/'BarkMonitor-App')))/'management_web.py'
    raw=path.read_bytes();assert hashlib.sha256(raw).hexdigest()==SHA,'Wrong management dependency'
    stub=types.SimpleNamespace(); stubs={'management':stub,'approval_bridge':types.SimpleNamespace(),'checkpoint_verify':types.SimpleNamespace()}
    backup={k:sys.modules.get(k) for k in stubs};sys.modules.update(stubs)
    try:
        m=types.ModuleType('management_web_test');exec(compile(raw,str(path),'exec'),m.__dict__)
    finally:
        for k,v in backup.items():
            if v is None:sys.modules.pop(k,None)
            else:sys.modules[k]=v
    tree=ast.parse((HERE/'dashboard.py').read_text());decl=[]
    for n in tree.body:
        if isinstance(n,ast.Assign) and any(isinstance(x,ast.Name) and x.id in ('LAN_ADMIN_NET','LAN_ADMIN_HOST','LAN_FORWARD_HEADERS','_RC16_LOOPBACK_MANAGEMENT') or isinstance(x,ast.Attribute) and isinstance(x.value,ast.Name) and x.value.id=='management_web' and x.attr in ('local','SCRIPT','MARKUP') for x in n.targets):decl.append(n)
        if isinstance(n,ast.FunctionDef) and n.name in ('lan_admin','trusted_management','ai_admin'):decl.append(n)
    ns={'management_web':m,'ipaddress':ipaddress};exec(compile(ast.Module(body=decl,type_ignores=[]),'dashboard.py','exec'),ns)
    return m,ns

class Handler:
    def __init__(self,peer='192.168.1.44',host='192.168.1.150:8765',origin='http://192.168.1.150:8765',token='token',body=None,loopback=False):
        bind='127.0.0.1' if loopback else '192.168.1.150'
        self.server=types.SimpleNamespace(server_address=(bind,8765),server_port=8765,management_local=loopback,lan_admin_enabled=not loopback,management_host=bind+':8765',management_token='token',store=object(),management_api=object())
        self.client_address=(peer,12345);self.headers=email.message.Message();self.headers['Host']=host;self.headers['Origin']=origin;self.headers['Sec-Fetch-Site']='same-origin';self.headers['X-BarkMonitor-Management-Token']=token;self.headers['Content-Type']='application/json'
        data=json.dumps(body or {'id':'1'*32,'digest':'2'*64,'action':'approve'}).encode();self.headers['Content-Length']=str(len(data));self.rfile=io.BytesIO(data);self.connection=types.SimpleNamespace(settimeout=lambda v:None);self.response=None

class LanTests(unittest.TestCase):
    def setUp(self):
        self.m,self.ns=prepare();self.calls=[];self.record={'id':'1'*32,'digest':'2'*64,'state':'pending','operation':'settings','arguments':{'threshold':.3},'before':{'threshold':.25},'created':1,'expires':123}
        self.m.m.get=lambda rid:self.record;self.m.m.list_requests=lambda:[self.record]
        @contextlib.contextmanager
        def db():yield types.SimpleNamespace(execute=lambda sql:[self.record])
        self.m.m.db=db;self.m.m.unpack=lambda r:r
        self.m.approval_bridge.execute=lambda store,api,rid,digest:(self.calls.append((rid,digest)) or {'ok':True})
        self.m.send=lambda h,d,status=200:setattr(h,'response',(status,d))
    def test_trusted_lan_get_and_approval(self):
        h=Handler();self.m.get(h,'/api/management/requests','');self.assertTrue(h.response[1]['local']);self.assertEqual(h.response[1]['token'],'token');self.assertEqual(h.response[1]['requests'][0]['digest'],'2'*64)
        self.m.post(h,'/api/management/decision');self.assertEqual(h.response[0],200);self.assertEqual(len(self.calls),1)
    def test_reject_non_trusted_peer(self):
        h=Handler(peer='192.168.40.22');self.m.get(h,'/api/management/requests','');self.assertFalse(h.response[1]['local']);self.assertNotIn('token',h.response[1])
        self.m.post(h,'/api/management/decision');self.assertEqual(h.response[0],403);self.assertEqual(self.calls,[])
    def test_security_gates(self):
        handlers=[Handler(host='wrong:8765'),Handler(origin='http://evil.test'),Handler(token='wrong')]
        fwd=Handler();fwd.headers['X-Forwarded-For']='192.168.1.2';handlers.append(fwd)
        dup=Handler();dup.headers['Host']='192.168.1.150:8765';handlers.append(dup)
        cross=Handler();cross.headers.replace_header('Sec-Fetch-Site','cross-site');handlers.append(cross)
        for h in handlers:self.m.post(h,'/api/management/decision');self.assertEqual(h.response[0],403)
        self.assertEqual(self.calls,[])
    def test_backup_approval_still_blocked(self):
        self.record['operation']='backup';h=Handler();self.m.post(h,'/api/management/decision');self.assertEqual(h.response[0],409);self.assertEqual(self.calls,[])
    def test_tampered_request_rejected(self):
        h=Handler(body={'id':'1'*32,'digest':'3'*64,'action':'approve'});self.m.post(h,'/api/management/decision');self.assertEqual(h.response[0],409);self.assertEqual(self.calls,[])
    def test_loopback_fallback(self):
        h=Handler(peer='127.0.0.1',host='127.0.0.1:8765',origin='http://127.0.0.1:8765',loopback=True);self.m.post(h,'/api/management/decision');self.assertEqual(h.response[0],200)
    def test_ordinary_ui_no_localhost_link(self):
        self.assertNotIn('Open local approval on this Mac',self.m.SCRIPT);self.assertIn('Trusted management access',self.m.SCRIPT)
if __name__=='__main__':unittest.main()
