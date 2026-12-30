"""Inert source-only local OS-owner presence and implementation readiness binding.

Not a listener, installer, auth helper launcher or local permission change.
The future locally invoked, signed native owner application must be connected
through a PRIVATE authenticated native channel, never through HTTP. A browser
request cannot mint a presence challenge/session, and TCP loopback alone is
not proof of user identity. No session is accepted without a verified native
channel, signed helper identity and fresh OS owner authentication.
"""
from dataclasses import dataclass
import os,re,secrets,threading,time
from owner_grant import read_pin
from shared_lock import open_root

HOST='127.0.0.1:8767'
ORIGIN='http://'+HOST
COOKIE='barkmonitor_owner_presence'
SHA=re.compile(r'[0-9a-f]{64}\Z')
TOKEN=re.compile(r'[A-Za-z0-9_-]{43}\Z')
CHALLENGE_TTL=180
SESSION_TTL=180
READY_TTL=30
@dataclass(frozen=True)
class NativeProof:
    """Private-channel observation, NOT trusted merely because of this type."""
    challenge:str
    uid:int
    active_console_uid:int
    helper_sha256:str
    updater_sha256:str
    authenticated:bool
    native_code_identity_verified:bool
    interactive_os_auth_verified:bool
@dataclass(frozen=True)
class LocalDeploymentProof:
    """Fresh snapshot derived only by local installed-process verifiers."""
    observed_monotonic:float
    updater_source_sha256:str
    publisher_pin_sha256:str
    helper_sha256:str
    durability_verified:bool
    publisher_signer_verified:bool
    authenticated_release_gate_receipt_verified:bool
    installer_scope_verified:bool
    actual_running_attestation_verified:bool
    independent_rollback_path_verified:bool
    shared_lock_integration_verified:bool
    local_opt_out_verified:bool
    recorder_and_hold_verified:bool
    release_freeze_enforced:bool

def sha_ok(x):return isinstance(x,str) and SHA.fullmatch(x) is not None

class PresenceBinding:
    def __init__(self,*,owner_uid,helper_sha,updater_sha,verify_private_native_proof=None,active_console_uid=None,clock=time.monotonic):
        if (type(owner_uid) is not int or owner_uid<=0 or not sha_ok(helper_sha) or not sha_ok(updater_sha)):
            raise ValueError('invalid fixed local identity')
        self.owner_uid=owner_uid;self.helper_sha=helper_sha;self.updater_sha=updater_sha
        # The verifier must authenticate the PRIVATE native peer (code identity,
        # pid/UID, pipe or XPC channel), and its fresh LAContext result. Neither
        # object is obtainable from a web request. None keeps this inert.
        self.verify_private_native_proof=verify_private_native_proof
        self.active_console_uid=active_console_uid
        self.clock=clock;self.lock=threading.Lock()
        self._pending=None;self._session=None
    def _console(self):
        try:
            uid=self.active_console_uid()
            return type(uid) is int and uid==self.owner_uid
        except Exception:return False
    def begin_native(self):
        """Only the owner-launched trusted local native adapter calls this.

        No browser handler references it. This method performs no OS auth by
        itself. An unfinished/replaced challenge never creates an owner session.
        """
        with self.lock:
            self._session=None;self._pending=None
            if not callable(self.verify_private_native_proof) or not self._console():return None
            challenge=secrets.token_hex(32)
            self._pending=(challenge,self.clock()+CHALLENGE_TTL)
            return challenge
    def complete_native(self,private_channel):
        """One-use proof from trusted local channel. Cookie secret returned
        ONLY to ephemeral local native presentation, not to web output."""
        with self.lock:
            p=self._pending;self._pending=None;self._session=None
            if p is None or not self.clock()<p[1] or not self._console():return None
            try:proof=self.verify_private_native_proof(private_channel,p[0])
            except Exception:return None
            if (type(proof) is not NativeProof or proof.challenge!=p[0]
                    or type(proof.uid) is not int or type(proof.active_console_uid) is not int
                    or proof.uid!=self.owner_uid or proof.active_console_uid!=self.owner_uid
                    or proof.helper_sha256!=self.helper_sha or proof.updater_sha256!=self.updater_sha
                    or proof.authenticated is not True or proof.native_code_identity_verified is not True
                    or proof.interactive_os_auth_verified is not True or not self._console() or not self.clock()<p[1]):
                return None
            token=secrets.token_urlsafe(32)
            self._session=(token,self.clock()+SESSION_TTL)
            return token
    def close_native(self):
        with self.lock:self._pending=None;self._session=None
    def check_owner(self,h):
        """Callback for the existing OwnerMode for each render and mutation.
        An exact private native session cookie is required as well as the
        existing local flow. It is not itself an OS identity proof."""
        with self.lock:
            if not self._console() or self._session is None or not self.clock()<self._session[1]:
                self._session=None
                return False
            try:
                if (not h.local() or h.client_address[0]!='127.0.0.1'
                        or h.headers.get_all('Host',[])!=[HOST]):return False
                if h.command=='POST' and h.headers.get_all('Origin',[])!=[ORIGIN]:return False
                if h.command not in ('GET','POST'):return False
                hs=h.headers.get_all('Cookie',[])
                if len(hs)!=1 or not isinstance(hs[0],str) or not hs[0].startswith(COOKIE+'='):return False
                v=hs[0][len(COOKIE)+1:]
                if not TOKEN.fullmatch(v):return False
                return secrets.compare_digest(self._session[0],v)
            except Exception:return False

class ReadinessBinding:
    """Check exact locally pinned publisher, installed implementation and
    independently observed prerequisites. No candidate/HTTP input accepted.
    None or an unverified verifier can never enable the default owner UI.
    """
    def __init__(self,grant_root,*,updater_sha,helper_sha,publisher_pin_sha,local_observe=None,clock=time.monotonic):
        if not all(sha_ok(v) for v in (updater_sha,helper_sha,publisher_pin_sha)):raise ValueError('invalid fixed local readiness identity')
        self.grant_root=grant_root;self.updater_sha=updater_sha;self.helper_sha=helper_sha;self.publisher_pin_sha=publisher_pin_sha
        self.local_observe=local_observe;self.clock=clock
    def check_ready(self):
        try:
            if not callable(self.local_observe):return False
            fd=open_root(self.grant_root)
            try:
                first=read_pin(fd)
                if first['key_sha256']!=self.publisher_pin_sha:return False
                obs=self.local_observe()
                if (type(obs) is not LocalDeploymentProof
                        or type(obs.observed_monotonic) not in (int,float)
                        or not 0<=self.clock()-obs.observed_monotonic<=READY_TTL
                        or (obs.updater_source_sha256,obs.helper_sha256,obs.publisher_pin_sha256)!=(self.updater_sha,self.helper_sha,self.publisher_pin_sha)):return False
                if any(getattr(obs,k) is not True for k in ('durability_verified','publisher_signer_verified','authenticated_release_gate_receipt_verified','installer_scope_verified','actual_running_attestation_verified','independent_rollback_path_verified','shared_lock_integration_verified','local_opt_out_verified','recorder_and_hold_verified','release_freeze_enforced')):return False
                # Pin must be identical after the independent observation.
                if read_pin(fd)!=first:return False
                again=open_root(self.grant_root)
                try:
                    a=os.fstat(fd); b=os.fstat(again)
                    return (a.st_dev,a.st_ino)==(b.st_dev,b.st_ino)
                finally:os.close(again)
            finally:os.close(fd)
        except Exception:return False

def make_owner_mode(grant_root,training_root,presence,readiness):
    """Fixed callback wiring for existing OwnerMode; NOT installed or enabled.
    Never call from a web request; local trusted provisioning only.
    """
    from owner_ui import OwnerMode
    if type(presence) is not PresenceBinding or type(readiness) is not ReadinessBinding:
        raise ValueError('fixed local bindings required')
    if presence.updater_sha!=readiness.updater_sha or presence.helper_sha!=readiness.helper_sha or grant_root!=readiness.grant_root:
        raise ValueError('local binding identity mismatch')
    if not callable(presence.verify_private_native_proof) or not callable(presence.active_console_uid) or not callable(readiness.local_observe):
        raise ValueError('incomplete local trusted verifier')
    return OwnerMode(grant_root,training_root,check_owner=presence.check_owner,check_ready=readiness.check_ready)
