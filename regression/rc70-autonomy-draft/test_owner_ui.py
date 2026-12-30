import ast, io, json, os, pathlib, re, subprocess, tempfile, unittest
from email.message import Message
from urllib.parse import urlencode
from local_trust import canonical, key_digest, read_grant, REPO, CHANNEL, SCOPE
from shared_lock import UpdateLock
from owner_ui import OwnerMode, ENABLE, REVOKE
from owner_ui_compose import compose
from exact_fetch import compose as fetch_compose

SEED=pathlib.Path(os.environ.get('BARKMONITOR_UPDATER_SEED',pathlib.Path(__file__).with_name('seed.py')))
TOKEN='existing-process-token'

def methods(source):
    t=ast.parse(source)
    return {n.name:n for n in next(x for x in t.body if isinstance(x,ast.ClassDef) and x.name=='Handler').body if isinstance(n,ast.FunctionDef)}

# The actual archived Handler.local method, extracted without executing updater.
localns={'HOST':'127.0.0.1:8767'}
orig_local=methods(SEED.read_bytes())['local']
exec(compile(ast.Module(body=[orig_local],type_ignores=[]),'<exact original local guard>','exec'),localns)

class Request:
    local=localns['local']
    def __init__(self,*,path='/',method='GET',host='127.0.0.1:8767',ip='127.0.0.1',origin='http://127.0.0.1:8767',site='same-origin',form=None,extra=()):
        self.path=path;self.command=method;self.client_address=(ip,12345);self.headers=Message()
        if host is not None:self.headers['Host']=host
        if origin is not None:self.headers['Origin']=origin
        if site is not None:self.headers['Sec-Fetch-Site']=site
        data=urlencode(form or {}).encode()
        self.rfile=io.BytesIO(data)
        if method=='POST':
            self.headers['Content-Type']='application/x-www-form-urlencoded'
            self.headers['Content-Length']=str(len(data))
        for k,v in extra:self.headers[k]=v

class OwnerUITests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.base=pathlib.Path(self.tmp.name);self.root=self.base/'grant';self.root.mkdir(mode=0o700)
        key=self.base/'key';subprocess.run(['/usr/bin/ssh-keygen','-q','-t','ed25519','-N','','-f',str(key)],check=True)
        pub=' '.join(key.with_suffix('.pub').read_text().split()[:2])
        self.pin=dict(schema=1,repository=REPO,channel=CHANNEL,scope=SCOPE,public_key=pub,key_sha256=key_digest(pub))
        self.write_pin();self.ready=True;self.owner=True;self.now=10.0
        self.mode=OwnerMode(self.root,self.base/'unused',check_owner=lambda h:self.owner,check_ready=lambda:self.ready,clock=lambda:self.now)
    def write_pin(self):
        p=self.root/'publisher-pin.json';p.write_bytes(canonical(self.pin));p.chmod(0o600)
    def render(self,**kw):return self.mode.render(Request(**kw),TOKEN)
    def form(self,path=ENABLE):
        page=self.render()
        self.assertIn('action="'+path+'"',page)
        ch=re.search(re.escape(path)+r'".*?name="challenge" value="([^"]+)"',page).group(1)
        f=dict(token=TOKEN,challenge=ch,confirm='enable' if path==ENABLE else 'revoke')
        if path==ENABLE:f['pin']=self.pin['key_sha256']
        return f
    def send(self,form,path=ENABLE,**kw):
        return self.mode.submit(Request(path=path,method='POST',form=form,**kw),TOKEN)
    def no_grant(self):self.assertFalse((self.root/'owner-grant.json').exists())
    def enable(self):
        self.assertEqual(self.send(self.form()),'OWNER_ENROLLED')
    def test_get_is_read_only_and_default_status(self):
        before=list(self.root.iterdir());p=self.render()
        self.assertEqual(list(self.root.iterdir()),before)
        self.assertIn('local approval stays required',p);self.no_grant()
    def test_explicit_owner_opt_in_and_readback(self):
        self.enable();self.assertEqual(read_grant(self.root)['key_sha256'],self.pin['key_sha256'])
        self.assertIn('operating status requires independent verification',self.render())
    def test_owner_unverified_default(self):
        self.owner=False;self.assertEqual(self.render(),'')
        self.no_grant()
    def test_owner_rechecked_submit(self):
        f=self.form();self.owner=False;self.assertEqual(self.send(f),'OWNER_REQUEST_REJECTED');self.no_grant()
    def test_no_readiness_no_form(self):
        self.ready=False;self.assertNotIn('action="'+ENABLE+'"',self.render());self.no_grant()
    def test_readiness_rechecked_submit(self):
        f=self.form();self.ready=False;self.assertEqual(self.send(f),'OWNER_NOT_READY_OR_PIN_CHANGED');self.no_grant()
    def test_truthy_readiness_not_true(self):
        self.ready=1;self.assertNotIn('action="'+ENABLE+'"',self.render());self.no_grant()
    def test_stale_page_invalidated(self):
        f=self.form();self.form();self.assertEqual(self.send(f),'OWNER_REQUEST_REJECTED');self.no_grant()
    def test_expired_challenge(self):
        f=self.form();self.now=310;self.assertEqual(self.send(f),'OWNER_REQUEST_REJECTED');self.no_grant()
    def test_replay_after_success(self):
        f=self.form();self.assertEqual(self.send(f),'OWNER_ENROLLED');self.assertEqual(self.send(f),'OWNER_REQUEST_REJECTED')
    def test_cross_origin_denied(self):
        self.assertEqual(self.send(self.form(),origin='http://untrusted.test'),'OWNER_REQUEST_REJECTED');self.no_grant()
    def test_cross_site_denied(self):
        self.assertEqual(self.send(self.form(),site='cross-site'),'OWNER_REQUEST_REJECTED');self.no_grant()
    def test_nonlocal_denied(self):
        self.assertEqual(self.send(self.form(),ip='192.168.0.42'),'OWNER_REQUEST_REJECTED');self.no_grant()
    def test_host_spoof_denied(self):
        self.assertEqual(self.send(self.form(),host='evil.test'),'OWNER_REQUEST_REJECTED');self.no_grant()
    def test_forwarded_denied(self):
        self.assertEqual(self.send(self.form(),extra=[('X-Forwarded-For','127.0.0.1')]),'OWNER_REQUEST_REJECTED');self.no_grant()
    def test_duplicate_header_denied(self):
        for k,v in [('Host','127.0.0.1:8767'),('Origin','http://127.0.0.1:8767'),('Content-Length','10'),('Content-Type','application/x-www-form-urlencoded'),('Sec-Fetch-Site','same-origin')]:
            with self.subTest(k=k):
                self.assertEqual(self.send(self.form(),extra=[(k,v)]),'OWNER_REQUEST_REJECTED')
        self.no_grant()
    def test_transfer_encoding_denied(self):
        self.assertEqual(self.send(self.form(),extra=[('Transfer-Encoding','chunked')]),'OWNER_REQUEST_REJECTED');self.no_grant()
    def test_no_unknown_or_duplicate_form_fields(self):
        f=self.form();f['public_key']='attacker';self.assertEqual(self.send(f),'OWNER_REQUEST_REJECTED');self.no_grant()
        h=Request(path=ENABLE,method='POST',form=self.form());raw=h.rfile.getvalue()+b'&confirm=enable';h.rfile=io.BytesIO(raw);h.headers.replace_header('Content-Length',str(len(raw)));self.assertEqual(self.mode.submit(h,TOKEN),'OWNER_REQUEST_REJECTED')
    def test_no_csrf(self):
        f=self.form();f['token']='wrong';self.assertEqual(self.send(f),'OWNER_REQUEST_REJECTED');self.no_grant()
    def test_no_confirm(self):
        f=self.form();f['confirm']='';self.assertEqual(self.send(f),'OWNER_REQUEST_REJECTED');self.no_grant()
    def test_wrong_pin(self):
        f=self.form();f['pin']='0'*64;self.assertEqual(self.send(f),'OWNER_NOT_READY_OR_PIN_CHANGED');self.no_grant()
    def test_changed_pin_rejected(self):
        f=self.form()
        key=self.base/'other';subprocess.run(['/usr/bin/ssh-keygen','-q','-t','ed25519','-N','','-f',str(key)],check=True)
        self.pin['public_key']=' '.join(key.with_suffix('.pub').read_text().split()[:2]);self.pin['key_sha256']=key_digest(self.pin['public_key']);self.write_pin()
        self.assertEqual(self.send(f),'OWNER_LOCAL_STATE_REJECTED');self.no_grant()
    def test_busy_does_not_enable_or_retry(self):
        f=self.form()
        with UpdateLock(self.root,self.base/'unused'):
            self.assertEqual(self.send(f),'OWNER_UPDATE_BUSY')
        self.assertEqual(self.send(f),'OWNER_REQUEST_REJECTED');self.no_grant()
    def test_revoke_when_not_ready(self):
        self.enable();self.ready=False;self.assertEqual(self.send(self.form(REVOKE),path=REVOKE),'OWNER_REVOKED');self.no_grant()
    def test_busy_does_not_claim_revoked(self):
        self.enable();f=self.form(REVOKE)
        with UpdateLock(self.root,self.base/'unused'):
            self.assertEqual(self.send(f,path=REVOKE),'OWNER_UPDATE_BUSY')
        self.assertTrue((self.root/'owner-grant.json').exists())
    def test_readiness_exception_stops(self):
        def broken():raise RuntimeError('private diagnostic')
        self.mode.check_ready=broken
        self.assertNotIn('private diagnostic',self.render());self.assertNotIn('action="'+ENABLE+'"',self.render())
    def test_insecure_pin_does_not_enable(self):
        (self.root/'publisher-pin.json').chmod(0o644)
        self.assertNotIn('action="'+ENABLE+'"',self.render())
    def test_no_pin_does_not_enable(self):
        (self.root/'publisher-pin.json').unlink()
        self.assertNotIn('action="'+ENABLE+'"',self.render())
    def test_redirected_path_not_accepted(self):
        self.assertEqual(self.send(self.form(),path=ENABLE+'?x=1'),'OWNER_REQUEST_REJECTED')
    def test_oversized_and_truncated_denied(self):
        f=self.form();f['pin']='x'*1024;self.assertEqual(self.send(f),'OWNER_REQUEST_REJECTED')
        h=Request(path=ENABLE,method='POST',form=self.form());h.headers.replace_header('Content-Length',str(len(h.rfile.getvalue())+1));self.assertEqual(self.mode.submit(h,TOKEN),'OWNER_REQUEST_REJECTED')

class ComposerTests(unittest.TestCase):
    def test_exact_seed_only(self):
        with self.assertRaises(ValueError):compose(SEED.read_bytes()+b'\n')
    def test_manual_contract_preserved(self):
        # Every pre-existing function except the explicitly extended handlers
        # remains byte-equivalent at AST level after prior raw-fetch composition.
        original=fetch_compose(SEED.read_bytes());candidate=compose(SEED.read_bytes())
        a={x.name:ast.dump(x) for x in ast.parse(original).body if isinstance(x,ast.FunctionDef)}
        b={x.name:ast.dump(x) for x in ast.parse(candidate).body if isinstance(x,ast.FunctionDef)}
        self.assertEqual(a,b)
        a=methods(original);b=methods(candidate)
        for name in ('local','do_GET','log_message'):self.assertEqual(ast.dump(a[name]),ast.dump(b[name]))
        self.assertEqual([ast.dump(x) for x in a['do_POST'].body[1:]],[ast.dump(x) for x in b['do_POST'].body[2:]])
    def test_inert_default_no_route_mutation(self):
        body=ast.parse(compose(SEED.read_bytes())).body
        default=next(x for x in body if isinstance(x,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='OWNER_MODE' for t in x.targets))
        self.assertIsNone(default.value.value)
        p=methods(compose(SEED.read_bytes()))['do_POST']
        ns={'OWNER_MODE':None}
        exec(compile(ast.Module(body=[p],type_ignores=[]),'<composed handler>','exec'),ns)
        class Handler:
            path=ENABLE
            def send_error(self,code):return code
        self.assertEqual(ns['do_POST'](Handler()),403)

if __name__=='__main__':unittest.main()
