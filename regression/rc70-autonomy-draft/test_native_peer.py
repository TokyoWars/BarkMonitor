import dataclasses,hashlib,io,json,os,pathlib,sys,tempfile,unittest
from email.message import Message
from unittest.mock import patch
from native_peer import *
from native_peer import _snapshot,_proof
from owner_presence import COOKIE,HOST,ORIGIN,NativeProof

class Peer:
    def __init__(self,uid=501):self.uid=uid;self.static=True;self.dynamic=True;self.events=[]
    def active_console_uid(self):return self.uid
    def static_identity(self,pin):self.events.append('static');return self.static
    def peer_identity(self,pid,pin):self.events.append('dynamic');return self.dynamic

class Request:
    command='GET';client_address=('127.0.0.1',1)
    def __init__(self,t):
        self.headers=Message();self.headers['Host']=HOST
        if t:self.headers['Cookie']=COOKIE+'='+t
    def local(self):return True

def raw(ch,uid,**kw):
    d=dict(schema=1,challenge=ch,owner_uid=uid,os_authentication=True);d.update(kw)
    return json.dumps(d).encode('ascii')

def pin(path='/fixed/local/owner-helper',digest='a'*64):
    return HelperPin(path,digest,'b'*40,'org.example.barkmonitor.owner','A123456789')

class TransportTests(unittest.TestCase):
    def setUp(self):
        self.peer=Peer();self.src='c'*64;self.calls=0;self.response=lambda ch:raw(ch,501)
        self.transport=NativeTransport(pin(),501,self.src,peer=self.peer,observe_loaded_updater=lambda:self.src,runner=self.run_fixture)
        self.binding=self.transport.create_binding()
    def run_fixture(self,p,ch,uid,peer):
        self.calls+=1
        return self.response(ch)
    def test_no_observer_no_prompt_or_session(self):
        self.transport.observe=None
        self.assertIsNone(self.transport.owner_started(self.binding));self.assertEqual(self.calls,0)
    def test_wrong_source_no_prompt(self):
        self.src='d'*64
        self.assertIsNone(self.transport.owner_started(self.binding));self.assertEqual(self.calls,0)
    def test_wrong_console_no_prompt(self):
        self.peer.uid=502
        self.assertIsNone(self.transport.owner_started(self.binding));self.assertEqual(self.calls,0)
    def test_no_wrong_binding(self):
        other=NativeTransport(pin(),501,self.src,peer=self.peer,observe_loaded_updater=lambda:self.src,runner=self.run_fixture)
        self.assertIsNone(self.transport.owner_started(other.create_binding()));self.assertEqual(self.calls,0)
    def test_no_concurrent_prompt(self):
        with self.transport.attempt:self.assertIsNone(self.transport.owner_started(self.binding))
        self.assertEqual(self.calls,0)
    def test_browser_cannot_mint_proof(self):
        ch=self.binding.begin_native()
        self.assertIsNone(self.binding.complete_native(NativeProof(ch,501,501,'a'*64,self.src,True,True,True)))
        self.assertIsNone(self.transport.consume(object(),ch))
    def test_fixture_opaque_single_use_handoff(self):
        t=self.transport.owner_started(self.binding)
        self.assertIsNotNone(t);self.assertEqual(self.calls,1)
        self.assertTrue(self.binding.check_owner(Request(t)));self.assertIsNone(self.transport.result)
        self.assertIsNone(self.transport.consume(object(),'x'))
    def test_updater_change_after_issued_invalidates(self):
        t=self.transport.owner_started(self.binding)
        self.src='d'*64;self.assertFalse(self.binding.check_owner(Request(t)))
    def test_os_owner_change_after_issued_invalidates(self):
        t=self.transport.owner_started(self.binding)
        self.peer.uid=502;self.assertFalse(self.binding.check_owner(Request(t)))
    def test_updater_change_during_native_auth(self):
        def response(ch):self.src='d'*64;return raw(ch,501)
        self.response=response
        self.assertIsNone(self.transport.owner_started(self.binding));self.assertEqual(self.calls,1)
    def test_native_refusal_no_retry(self):
        self.response=lambda ch:raw(ch,501,os_authentication=False)
        self.assertIsNone(self.transport.owner_started(self.binding));self.assertEqual(self.calls,1)
    def test_no_leaked_error(self):
        def response(ch):raise RuntimeError('private details')
        self.response=response
        self.assertIsNone(self.transport.owner_started(self.binding))
    def test_unconfigured_peer_inert(self):
        self.transport.peer=None
        self.assertIsNone(self.transport.owner_started(self.binding));self.assertEqual(self.calls,0)

class ContractTests(unittest.TestCase):
    def test_pin_requirement_fixed(self):
        s=pin().requirement()
        self.assertIn('anchor apple generic',s);self.assertIn('cdhash H"'+('b'*40)+'"',s)
    def test_pin_injection_invalid(self):
        for k,v in [('path','relative'),('path','/x/../y'),('file_sha256',''),('cdhash','dead'),('identifier','x" or true'),('team_id','bad;')]:
            with self.subTest(k=k): 
                with self.assertRaises(ValueError):dataclasses.replace(pin(),**{k:v}).requirement()
    def test_proof_accepts_exact_fields(self):self.assertTrue(_proof(raw('a'*64,501),'a'*64,501))
    def test_proof_rejects_wrong_fields(self):
        for r in [b'',b'x'*513,b'null',raw('b'*64,501),raw('a'*64,502),raw('a'*64,501,os_authentication=1),raw('a'*64,True),raw('a'*64,501,schema=True),raw('a'*64,501,extra='x'),b'{"schema":1,"schema":1}']:
            with self.subTest(r=r[:50]):
                with self.assertRaises((ValueError,UnicodeError)):_proof(r,'a'*64,501)
    @unittest.skipIf(sys.platform=='darwin','Linux fail-closed check')
    def test_framework_requires_darwin(self):
        with self.assertRaises(RuntimeError):DarwinPeer()
    @unittest.skipUnless(sys.platform=='darwin','macOS Security API smoke check only')
    def test_macos_guest_mismatched_pin_rejected(self):
        # No helper process launched, no LocalAuthentication call, no prompt.
        # Use invalid pinned identity against an existing test process.
        p=DarwinPeer()
        self.assertFalse(p.peer_identity(os.getpid(),pin()))
        self.assertFalse(p.peer_identity(-1,pin()))

class FileTests(unittest.TestCase):
    def setUp(self):
        # /tmp can be group/world-writable under CI; the actual implementation
        # must reject any such ancestors. Use an isolated owner home fixture.
        self.temp=tempfile.TemporaryDirectory(dir=pathlib.Path.home());self.addCleanup(self.temp.cleanup)
        self.root=pathlib.Path(self.temp.name);self.helper=self.root/'helper'
        self.helper.write_bytes(b'fixture');self.helper.chmod(0o700)
        self.pin=pin(str(self.helper),hashlib.sha256(b'fixture').hexdigest())
        self.uid=os.getuid()
    def test_exact_snapshot(self):self.assertEqual(_snapshot(self.pin,self.uid),_snapshot(self.pin,self.uid))
    def test_changed_digest(self):
        self.helper.write_bytes(b'changed')
        with self.assertRaises(ValueError):_snapshot(self.pin,self.uid)
    def test_group_writable_parent(self):
        self.root.chmod(0o770)
        with self.assertRaises(ValueError):_snapshot(self.pin,self.uid)
        self.root.chmod(0o700)
    def test_symlink_helper(self):
        self.helper.rename(self.root/'other');self.helper.symlink_to('other')
        with self.assertRaises(OSError):_snapshot(self.pin,self.uid)
    def test_hardlink_helper(self):
        os.link(self.helper,self.root/'other')
        with self.assertRaises(ValueError):_snapshot(self.pin,self.uid)
    def test_unsafe_file_permissions(self):
        self.helper.chmod(0o770)
        with self.assertRaises(ValueError):_snapshot(self.pin,self.uid)
    def test_unexecutable_file(self):
        self.helper.chmod(0o600)
        with self.assertRaises(ValueError):_snapshot(self.pin,self.uid)

class RunnerTests(unittest.TestCase):
    def setUp(self):self.peer=Peer(os.getuid());self.uid=os.getuid();self.ch='a'*64
    def test_no_console_never_launch(self):
        self.peer.uid=-1
        with patch('native_peer.subprocess.Popen') as launch:
            with self.assertRaises(ValueError):run_pinned_native(pin(),self.ch,self.uid,self.peer)
            launch.assert_not_called()
    def test_wrong_static_never_launch(self):
        self.peer.static=False
        with patch('native_peer._snapshot',return_value=('fixture',)),patch('native_peer.subprocess.Popen') as launch:
            with self.assertRaises(ValueError):run_pinned_native(pin(),self.ch,self.uid,self.peer)
            launch.assert_not_called()
    def test_changed_path_never_launch(self):
        with patch('native_peer._snapshot',side_effect=[('one',),('two',)]),patch('native_peer.subprocess.Popen') as launch:
            with self.assertRaises(ValueError):run_pinned_native(pin(),self.ch,self.uid,self.peer)
            launch.assert_not_called()
    def test_failed_live_code_never_sends_challenge(self):
        self.peer.dynamic=False
        with patch('native_peer._snapshot',return_value=('fixture',)),patch('native_peer.subprocess.Popen') as launch:
            proc=launch.return_value;proc.poll.return_value=None
            with self.assertRaises(ValueError):run_pinned_native(pin(),self.ch,self.uid,self.peer)
            proc.stdin.write.assert_not_called();proc.terminate.assert_called_once()
    def test_identity_precedes_challenge_and_no_extra_args(self):
        with patch('native_peer._snapshot',return_value=('fixture',)),patch('native_peer.subprocess.Popen') as launch,patch('native_peer._read_bounded',return_value=raw(self.ch,self.uid)):
            proc=launch.return_value;proc.poll.return_value=None
            self.assertEqual(run_pinned_native(pin(),self.ch,self.uid,self.peer),raw(self.ch,self.uid))
            self.assertEqual(self.peer.events,['static','dynamic'])
            proc.stdin.write.assert_called_once_with(self.ch.encode('ascii'))
            self.assertEqual(launch.call_args.args[0],[pin().path]);self.assertIs(launch.call_args.kwargs['shell'],False)
if __name__=='__main__':unittest.main()
