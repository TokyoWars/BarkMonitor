import dataclasses,io,pathlib,re,os,subprocess,tempfile,unittest
from email.message import Message
from urllib.parse import urlencode
from local_trust import canonical,key_digest,read_grant,REPO,CHANNEL,SCOPE
from owner_presence import *
from owner_ui import ENABLE,REVOKE
class Request:
    def __init__(self,token=None,*,method='GET',path='/',form=None,host=HOST,ip='127.0.0.1',origin=ORIGIN,extra=()):
        self.command=method;self.path=path;self.client_address=(ip,1);self.headers=Message()
        self.headers['Host']=host
        self.headers['Origin']=origin
        self.headers['Sec-Fetch-Site']='same-origin'
        if token is not None:self.headers['Cookie']=COOKIE+'='+token
        data=urlencode(form or {}).encode();self.rfile=io.BytesIO(data)
        if method=='POST':
            self.headers['Content-Type']='application/x-www-form-urlencoded'
            self.headers['Content-Length']=str(len(data))
        for k,v in extra:self.headers[k]=v
    def local(self):
        return self.client_address[0]=='127.0.0.1' and self.headers.get_all('Host',[])==[HOST] and not self.headers.get_all('Forwarded',[])
class BindingTests(unittest.TestCase):
    def setUp(self):
        self.now=100.; self.uid=501;self.console=501;self.native=None
        self.helper='a'*64;self.updater='b'*64
        self.presence=PresenceBinding(owner_uid=self.uid,helper_sha=self.helper,updater_sha=self.updater,verify_private_native_proof=self.verify,active_console_uid=lambda:self.console,clock=lambda:self.now)
    def verify(self,channel,challenge):
        # Fixture only; real peer/code verification and actual OS auth are not
        # present in this test, and no native application is launched.
        if channel is not self.native: return None
        return self.native.proof
    def open(self,**kw):
        challenge=self.presence.begin_native();self.assertIsNotNone(challenge)
        req=dict(challenge=challenge,uid=self.uid,active_console_uid=self.uid,helper_sha256=self.helper,updater_sha256=self.updater,authenticated=True,native_code_identity_verified=True,interactive_os_auth_verified=True);req.update(kw)
        class Channel:pass
        obj=Channel();obj.proof=NativeProof(**req);self.native=obj
        return obj
    def login(self,**kw):return self.presence.complete_native(self.open(**kw))
    def test_loopback_not_owner(self):
        self.assertFalse(self.presence.check_owner(Request('x'*43)))
    def test_unbound_default_cannot_issue(self):
        b=PresenceBinding(owner_uid=501,helper_sha=self.helper,updater_sha=self.updater)
        self.assertIsNone(b.begin_native());self.assertIsNone(b.complete_native({}));self.assertFalse(b.check_owner(Request()))
    def test_fresh_fixture_session(self):
        token=self.login();self.assertRegex(token,r'^[A-Za-z0-9_-]{43}$')
        self.assertTrue(self.presence.check_owner(Request(token)))
    def test_fabricated_channel_rejected(self):
        c=self.open();self.assertIsNone(self.presence.complete_native(c.proof));self.assertIsNone(self.presence.complete_native(c))
    def test_proof_gates(self):
        for k,v in [('uid',502),('active_console_uid',502),('uid',True),('helper_sha256','c'*64),('updater_sha256','c'*64),('authenticated',False),('native_code_identity_verified',False),('interactive_os_auth_verified',1),('challenge','c'*64)]:
            with self.subTest(k=k,v=v):
                self.assertIsNone(self.login(**{k:v}));self.assertFalse(self.presence.check_owner(Request()))
    def test_console_session_change_before_completion(self):
        c=self.open();self.console=502;self.assertIsNone(self.presence.complete_native(c))
    def test_console_session_change_invalidates_live_token(self):
        t=self.login();self.console=502;self.assertFalse(self.presence.check_owner(Request(t)))
        self.console=501;self.assertFalse(self.presence.check_owner(Request(t)))
    def test_no_console_no_pending(self):
        self.console=0;self.assertIsNone(self.presence.begin_native())
    def test_expired_proof(self):
        c=self.open();self.now+=CHALLENGE_TTL;self.assertIsNone(self.presence.complete_native(c))
    def test_expired_session(self):
        t=self.login();self.now+=SESSION_TTL;self.assertFalse(self.presence.check_owner(Request(t)))
    def test_close_native(self):
        t=self.login();self.presence.close_native();self.assertFalse(self.presence.check_owner(Request(t)))
    def test_replace_native_session_invalidates(self):
        t=self.login();self.open();self.assertFalse(self.presence.check_owner(Request(t)))
    def test_old_challenge_not_reused(self):
        first=self.open();second=self.open();self.assertIsNone(self.presence.complete_native(first));self.assertIsNone(self.presence.complete_native(second))
    def test_one_use_native_proof(self):
        c=self.open();t=self.presence.complete_native(c);self.assertIsNotNone(t);self.assertIsNone(self.presence.complete_native(c));self.assertFalse(self.presence.check_owner(Request(t)))
    def test_loopback_owner_cookie_not_remote(self):
        t=self.login()
        for req in [Request(t,host='evil'),Request(t,ip='192.0.2.1'),Request(t,extra=[('Forwarded','for=127.0.0.1')]),Request(t,method='POST',origin='http://evil.example'),Request(t,method='PUT')]:
            self.assertFalse(self.presence.check_owner(req))
    def test_duplicate_token_header_rejected(self):
        t=self.login();self.assertFalse(self.presence.check_owner(Request(t,extra=[('Cookie',COOKIE+'='+t)])))
    def test_wrong_or_mixed_token_rejected(self):
        t=self.login()
        self.assertFalse(self.presence.check_owner(Request('x'*43)))
        self.assertFalse(self.presence.check_owner(Request(t+'; extra=value')))
        self.assertFalse(self.presence.check_owner(Request()))
    def test_native_verifier_exception(self):
        c=self.open()
        def bad(*a):raise RuntimeError('private')
        self.presence.verify_private_native_proof=bad
        self.assertIsNone(self.presence.complete_native(c))

class ReadyTests(BindingTests):
    def setUp(self):
        super().setUp();self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=pathlib.Path(self.tmp.name)/'owner';self.root.mkdir(mode=0o700)
        key=self.root.parent/'key';subprocess.run(['/usr/bin/ssh-keygen','-q','-t','ed25519','-N','','-f',str(key)],check=True)
        pub=' '.join(key.with_suffix('.pub').read_text().split()[:2]);self.pin=dict(schema=1,repository=REPO,channel=CHANNEL,scope=SCOPE,public_key=pub,key_sha256=key_digest(pub))
        self.write_pin()
        self.obs=LocalDeploymentProof(self.now,self.updater,self.pin['key_sha256'],self.helper,True,True,True,True,True,True,True,True,True,True)
        self.ready=ReadinessBinding(self.root,updater_sha=self.updater,helper_sha=self.helper,publisher_pin_sha=self.pin['key_sha256'],local_observe=lambda:self.obs,clock=lambda:self.now)
    def write_pin(self):
        p=self.root/'publisher-pin.json';p.write_bytes(canonical(self.pin));p.chmod(0o600)
    def test_readiness_requires_all_proofs(self):
        self.assertTrue(self.ready.check_ready())
        old=self.obs
        for field in dataclasses.fields(self.obs):
            if field.type is bool:
                with self.subTest(field=field.name):
                    self.obs=dataclasses.replace(old,**{field.name:False});self.assertFalse(self.ready.check_ready())
                    self.obs=dataclasses.replace(old,**{field.name:1});self.assertFalse(self.ready.check_ready())
    def test_stale_or_future_readiness(self):
        self.now+=READY_TTL+1;self.assertFalse(self.ready.check_ready())
        self.now=99.;self.assertFalse(self.ready.check_ready())
    def test_identity_mismatch(self):
        old=self.obs
        for field in ('updater_source_sha256','publisher_pin_sha256','helper_sha256'):
            self.obs=dataclasses.replace(old,**{field:'d'*64});self.assertFalse(self.ready.check_ready())
    def test_no_or_invalid_pin(self):
        (self.root/'publisher-pin.json').chmod(0o644);self.assertFalse(self.ready.check_ready())
        (self.root/'publisher-pin.json').unlink();self.assertFalse(self.ready.check_ready())
    def test_no_real_local_observer_stays_unready(self):
        self.ready.local_observe=None;self.assertFalse(self.ready.check_ready())
    def test_untyped_claim_not_readiness(self):
        self.obs=dataclasses.asdict(self.obs);self.assertFalse(self.ready.check_ready())
    def test_readiness_observation_exception(self):
        def bad():raise RuntimeError('private')
        self.ready.local_observe=bad;self.assertFalse(self.ready.check_ready())
    def test_replaced_pin_during_observation(self):
        def replace():
            (self.root/'publisher-pin.json').unlink()
            return self.obs
        self.ready.local_observe=replace;self.assertFalse(self.ready.check_ready())
    def test_exact_owner_ui_callback_wiring(self):
        mode=make_owner_mode(self.root,self.root.parent/'train',self.presence,self.ready)
        self.assertEqual(mode.render(Request(),'csrf'),'')
        t=self.login();page=mode.render(Request(t),'csrf');self.assertIn(ENABLE,page)
        ch=re.search(r'name="challenge" value="([^"]+)"',page).group(1)
        f=dict(token='csrf',challenge=ch,confirm='enable',pin=self.pin['key_sha256'])
        r=Request(t,method='POST',path=ENABLE,form=f)
        self.assertEqual(mode.submit(r,'csrf'),'OWNER_ENROLLED')
        self.assertTrue(read_grant(self.root)['enabled'])
        # Lost OS presence cannot revoke (no falsely successful action).
        self.presence.close_native()
        self.assertEqual(mode.render(Request(t),'csrf'),'')
        t=self.login();self.obs=dataclasses.replace(self.obs,recorder_and_hold_verified=False)
        page=mode.render(Request(t),'csrf');self.assertIn(REVOKE,page)
        ch=re.search(r'name="challenge" value="([^"]+)"',page).group(1)
        f=dict(token='csrf',challenge=ch,confirm='revoke')
        self.assertEqual(mode.submit(Request(t,method='POST',path=REVOKE,form=f),'csrf'),'OWNER_REVOKED')
        self.assertFalse((self.root/'owner-grant.json').exists())
    def test_binding_rejects_mismatch_and_unverified_callback_absence(self):
        with self.assertRaises(ValueError):make_owner_mode(self.root.parent,self.root,self.presence,self.ready)
        self.ready.local_observe=None
        with self.assertRaises(ValueError):make_owner_mode(self.root,self.root.parent,self.presence,self.ready)

# Don't repeat inherited BindingTests in ReadyTests.
for name in dir(BindingTests):
    if name.startswith('test_'):setattr(ReadyTests,name,None)
if __name__=='__main__':unittest.main()
