import hashlib,pathlib,types,tempfile,subprocess,unittest
from contextlib import nullcontext
from lifecycle import Attempt,Staged,RuntimeProof
from shared_lock import UpdateLock,TRAINING_NAME
from owner_grant import enable,revoke
from local_trust import REPO,CHANNEL,SCOPE,key_digest,canonical
from activation_bridge import ActivationBridge
def digest(x):return hashlib.sha256(x).hexdigest()
OLD='a'*64;NEW='b'*64;BASE=digest(b'old');TARGET=digest(b'new')
class Release:
    def __init__(self):
        self.sel=OLD;self.prev='c'*64;self.fail=False;self.protection=True;self.backup=True;self.calls=[]
        self.m=types.SimpleNamespace(ROOT='fixture',check_protection=self.check)
        self.payload={OLD:b'old',NEW:b'new'}
    def status(self):return {'selected_for_next_start':self.sel,'previous':self.prev}
    def db(self):return nullcontext(None)
    def verified(self,db,id):return {'manifest':{'version':'2.2.0-rc72' if id==OLD else '2.2.0-rc73','component':'dashboard','sha256':BASE if id==OLD else TARGET}}
    def regular(self,p):return self.payload[p]
    def payload_path(self,id):return id
    def verify_backup(self,p):
        if not self.backup:raise ValueError('backup absent')
    def check(self,r):
        if not self.protection:raise ValueError('hold off')
    def propose(self,op,target=None):self.calls.append((op,target));self.op=op;return {'id':'fixture','digest':'fixture'}
    def decide(self,id,digest,yes,*rest):
        self.calls.append(('decide',self.op))
        if self.fail:raise ValueError('selection failure')
        if self.op=='activate':self.sel,self.prev=NEW,OLD
        elif self.op=='rollback':self.sel,self.prev=OLD,NEW
class Controls:
    def __init__(self,l):self.l=l;self.running=True;self.calls=[]
    def stop(self):self.l.assert_held();self.calls.append('stop');self.running=False
    def start(self):self.l.assert_before_start();self.calls.append('start');self.running=True
class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=pathlib.Path(self.tmp.name);self.gr=self.root/'grant';self.gr.mkdir(mode=0o700);self.tr=self.root/'training';self.tr.mkdir(mode=0o700);(self.tr/TRAINING_NAME).touch(mode=0o600)
        key=self.root/'key';subprocess.run(['/usr/bin/ssh-keygen','-q','-t','ed25519','-N','','-f',str(key)],check=True)
        pub=' '.join(key.with_suffix('.pub').read_text().split()[:2]);pin=dict(schema=1,repository=REPO,channel=CHANNEL,scope=SCOPE,public_key=pub,key_sha256=key_digest(pub))
        p=self.gr/'publisher-pin.json';p.write_bytes(canonical(pin));p.chmod(0o600)
        self.lock=UpdateLock(self.gr,self.tr);self.lock.__enter__();self.addCleanup(self.lock.__exit__,None,None,None);enable(self.lock,pin['key_sha256'],confirmed=True,implementation_ready=True)
        self.r=Release();self.c=Controls(self.lock);self.safe=True;self.runtime_ok=True
        self.a=Attempt('1'*40,'2'*64,TARGET,BASE,NEW,OLD,73,100,'4'*64,'5'*64,'6'*64,'activating')
        self.s=Staged(self.a.commit,self.a.package_sha,TARGET,BASE,NEW,OLD)
        self.b=ActivationBridge(self.r,self.c,self.lock,'backup',clock=lambda:101,runtime_proof=self.proof,capture_protected=lambda a:self.safe)
    def proof(self):return RuntimeProof(BASE,BASE,72,self.runtime_ok,True,True,True,101,self.a.capture_identity,self.a.recorder_source_sha,self.a.scorer_sha)
    def test_select_exact_handoff_start(self):
        self.b.activate(self.a,self.s);self.assertEqual(self.r.sel,NEW);self.assertEqual(self.c.calls,['stop','start'])
    def test_rollback_exact_previous(self):
        self.b.activate(self.a,self.s);self.assertTrue(self.b.rollback_eligible(self.a));self.b.rollback(self.a);self.assertEqual(self.r.sel,OLD);self.assertEqual(self.c.calls,['stop','start','stop','start'])
    def test_revoked_permission_no_stop(self):
        revoke(self.lock)
        with self.assertRaises(FileNotFoundError):self.b.activate(self.a,self.s)
        self.assertEqual(self.c.calls,[])
    def test_unverified_running_no_stop(self):
        self.runtime_ok=False
        with self.assertRaises(ValueError):self.b.activate(self.a,self.s)
        self.assertEqual(self.c.calls,[])
    def test_payload_tampered_no_stop(self):
        self.r.payload[NEW]=b'bad'
        with self.assertRaises(ValueError):self.b.activate(self.a,self.s)
        self.assertEqual(self.c.calls,[])
    def test_capture_or_hold_no_stop(self):
        self.safe=False
        with self.assertRaises(ValueError):self.b.activate(self.a,self.s)
        self.assertEqual(self.c.calls,[])
        self.safe=True;self.r.protection=False
        with self.assertRaises(ValueError):self.b.activate(self.a,self.s)
        self.assertEqual(self.c.calls,[])
    def test_failed_selection_restores_previous_running(self):
        self.r.fail=True
        with self.assertRaises(ValueError):self.b.activate(self.a,self.s)
        self.assertEqual(self.r.sel,OLD);self.assertTrue(self.c.running);self.assertEqual(self.c.calls,['stop','start'])
    def test_unrelated_previous_blocks_rollback(self):
        self.b.activate(self.a,self.s);self.r.prev='d'*64
        self.assertFalse(self.b.rollback_eligible(self.a))
        with self.assertRaises(ValueError):self.b.rollback(self.a)
        self.assertEqual(self.r.sel,NEW)
