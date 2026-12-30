"""Fixed owner-initiated private helper transport — source-only.

No listener, web route, installer, prompt-on-request or permission changes.
No caller-supplied commands or downloaded code. Actual use requires a separately
owner-installed signed immutable helper pin and independently verified loaded
updater identity. Test fixtures do not establish native identity.
"""
from dataclasses import dataclass
import ctypes as C, hashlib, json, os, pathlib, re, selectors, stat, subprocess, sys, threading, time
from owner_presence import NativeProof, PresenceBinding

HEX64=re.compile(r'[a-f0-9]{64}\Z')
HEX40=re.compile(r'[a-f0-9]{40}\Z')
IDENT=re.compile(r'[A-Za-z0-9][A-Za-z0-9.-]{2,127}\Z')
TEAM=re.compile(r'[A-Z0-9]{10}\Z')
MAX_EXEC=16*1024*1024
MAX_RESULT=512
MAX_HELPER_SECONDS=130

@dataclass(frozen=True)
class HelperPin:
    path:str
    file_sha256:str
    cdhash:str
    identifier:str
    team_id:str

    def requirement(self):
        if (not isinstance(self.path,str) or not pathlib.PurePath(self.path).is_absolute()
                or '..' in pathlib.PurePath(self.path).parts
                or not isinstance(self.file_sha256,str) or not HEX64.fullmatch(self.file_sha256)
                or not isinstance(self.cdhash,str) or not HEX40.fullmatch(self.cdhash)
                or not isinstance(self.identifier,str) or not IDENT.fullmatch(self.identifier)
                or not isinstance(self.team_id,str) or not TEAM.fullmatch(self.team_id)):
            raise ValueError('invalid locally provisioned helper pin')
        # Pin all four identity elements; no caller-controlled requirement syntax.
        return ('anchor apple generic and identifier "'+self.identifier+'" and certificate leaf[subject.OU] = "'+
                self.team_id+'" and cdhash H"'+self.cdhash+'"')

def _snapshot(pin,uid):
    """Secure absolute path traversal, bounded no-follow regular binary hash.

    Root or the trusted local owner must control every component. Same-UID
    code is not sandboxed by this check; the installed owner app/private
    channel and OS code-signing remain mandatory trust boundaries.
    """
    pin.requirement()
    flags=os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW
    fd=os.open('/',flags)
    try:
        parts=pathlib.PurePath(pin.path).parts[1:]
        if not parts:raise ValueError('helper path missing')
        for name in parts[:-1]:
            n=os.open(name,flags,dir_fd=fd)
            os.close(fd);fd=n
            s=os.fstat(fd)
            if not stat.S_ISDIR(s.st_mode) or s.st_uid not in (0,uid) or s.st_mode&0o022:
                raise ValueError('helper directory not owner controlled')
        q=os.open(parts[-1],os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd)
        try:
            s=os.fstat(q)
            if (not stat.S_ISREG(s.st_mode) or s.st_uid not in (0,uid)
                    or s.st_mode&0o022 or not s.st_mode&0o100 or s.st_nlink!=1
                    or not 0<s.st_size<=MAX_EXEC):raise ValueError('unsafe helper file')
            h=hashlib.sha256();n=0
            while True:
                b=os.read(q,min(65536,MAX_EXEC+1-n))
                if not b:break
                n+=len(b)
                if n>MAX_EXEC:raise ValueError('helper too large')
                h.update(b)
            t=os.fstat(q)
            fingerprint=lambda a:(a.st_dev,a.st_ino,a.st_mode,a.st_size,a.st_ctime_ns,a.st_mtime_ns)
            if (n!=s.st_size or fingerprint(s)!=fingerprint(t)
                    or h.hexdigest()!=pin.file_sha256):raise ValueError('helper source mismatch')
            return fingerprint(s)
        finally:os.close(q)
    finally:os.close(fd)

class DarwinPeer:
    """Darwin Security/CoreFoundation dynamic code identity and console owner.

    This backend uses fixed Apple framework paths, no shell or prompt. The
    platform must typecheck/test against macOS; Linux initialization fails closed.
    """
    def __init__(self):
        if sys.platform!='darwin':raise RuntimeError('Darwin code identity required')
        self.cf=C.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
        self.sec=C.CDLL('/System/Library/Frameworks/Security.framework/Security')
        self.sc=C.CDLL('/System/Library/Frameworks/SystemConfiguration.framework/SystemConfiguration')
        def sig(lib,name,result,*args):
            f=getattr(lib,name);f.restype=result;f.argtypes=list(args);return f
        p=C.c_void_p;i=C.c_int32;u=C.c_uint32;z=C.c_long
        self.release=sig(self.cf,'CFRelease',None,p)
        self.make_string=sig(self.cf,'CFStringCreateWithCString',p,p,C.c_char_p,u)
        self.get_string=sig(self.cf,'CFStringGetCString',C.c_bool,p,C.c_char_p,z,u)
        self.number=sig(self.cf,'CFNumberCreate',p,p,z,p)
        self.dictionary=sig(self.cf,'CFDictionaryCreate',p,p,C.POINTER(p),C.POINTER(p),z,p,p)
        self.url=sig(self.cf,'CFURLCreateFromFileSystemRepresentation',p,p,C.c_char_p,z,C.c_bool)
        self.req=sig(self.sec,'SecRequirementCreateWithString',i,p,u,C.POINTER(p))
        self.static=sig(self.sec,'SecStaticCodeCreateWithPath',i,p,u,C.POINTER(p))
        self.static_check=sig(self.sec,'SecStaticCodeCheckValidity',i,p,u,p)
        self.guest=sig(self.sec,'SecCodeCopyGuestWithAttributes',i,p,p,u,C.POINTER(p))
        self.guest_check=sig(self.sec,'SecCodeCheckValidity',i,p,u,p)
        self.console=sig(self.sc,'SCDynamicStoreCopyConsoleUser',p,p,C.POINTER(u),C.POINTER(u))
        self.pid_key=C.c_void_p.in_dll(self.sec,'kSecGuestAttributePid').value
        if not self.pid_key:raise RuntimeError('missing macOS audit identity key')
    def active_console_uid(self):
        uid=C.c_uint32();gid=C.c_uint32()
        s=self.console(None,C.byref(uid),C.byref(gid))
        if not s:return None
        try:
            b=C.create_string_buffer(256)
            if not self.get_string(s,b,len(b),0x08000100):return None
            if b.value in (b'',b'loginwindow',b'root',b'_mbsetupuser') or uid.value==0:return None
            return uid.value
        finally:self.release(s)
    def _requirement(self,pin):
        s=self.make_string(None,pin.requirement().encode('ascii'),0x08000100); r=C.c_void_p()
        if not s:raise ValueError('code-signing requirement unavailable')
        try:
            if self.req(s,0,C.byref(r))!=0 or not r.value:raise ValueError('code-signing requirement rejected')
            return r
        finally:self.release(s)
    def static_identity(self,pin):
        r=self._requirement(pin);p=os.fsencode(pin.path);u=None;code=C.c_void_p()
        try:
            u=self.url(None,p,len(p),False)
            return bool(u and self.static(u,0,C.byref(code))==0 and code.value and self.static_check(code,0,r)==0)
        finally:
            if code.value:self.release(code)
            if u:self.release(u)
            self.release(r)
    def peer_identity(self,pid,pin):
        if type(pid) is not int or not 0<pid<2**31:return False
        r=self._requirement(pin);n=None;d=None;code=C.c_void_p()
        try:
            val=C.c_int32(pid)
            n=self.number(None,3,C.byref(val)) # kCFNumberSInt32Type
            if not n:return False
            keys=(C.c_void_p*1)(self.pid_key);vals=(C.c_void_p*1)(n)
            # Both entries outlive this dictionary; null callbacks do not retain.
            d=self.dictionary(None,keys,vals,1,None,None)
            return bool(d and self.guest(None,d,0,C.byref(code))==0 and code.value and self.guest_check(code,0,r)==0)
        finally:
            if code.value:self.release(code)
            if d:self.release(d)
            if n:self.release(n)
            self.release(r)

def _reject_duplicates(pairs):
    out={}
    for k,v in pairs:
        if k in out:raise ValueError('duplicate helper result')
        out[k]=v
    return out

def _proof(raw,challenge,uid):
    if type(raw) is not bytes or not 0<len(raw)<=MAX_RESULT:raise ValueError('invalid helper result length')
    d=json.loads(raw.decode('ascii'),object_pairs_hook=_reject_duplicates)
    if (type(d) is not dict or set(d)!={'schema','challenge','owner_uid','os_authentication'}
            or type(d['schema']) is not int or d['schema']!=1
            or d['challenge']!=challenge or type(d['owner_uid']) is not int or d['owner_uid']!=uid
            or d['os_authentication'] is not True):raise ValueError('invalid helper result')
    return True

def _read_bounded(p,deadline):
    buf=bytearray()
    with selectors.DefaultSelector() as sel:
        sel.register(p.stdout,selectors.EVENT_READ)
        while True:
            left=deadline-time.monotonic()
            if left<=0:raise TimeoutError('local helper timed out')
            if not sel.select(left):raise TimeoutError('local helper timed out')
            b=os.read(p.stdout.fileno(),min(256,MAX_RESULT+1-len(buf)))
            if not b:break
            buf.extend(b)
            if len(buf)>MAX_RESULT:raise ValueError('oversized local helper result')
    if p.wait(timeout=max(0.001,deadline-time.monotonic()))!=0:raise ValueError('local helper declined')
    return bytes(buf)

def run_pinned_native(pin,challenge,uid,peer):
    """Only future explicitly owner-launched native app may call this.

    Validate static bytes and signature before launching the one fixed helper;
    attest live child's expected code identity while it is still blocked on
    inherited private stdin; send challenge only after identity success.
    Result is bounded, private, one process, no shell, no retry of OS auth.
    """
    if (type(uid) is not int or uid<=0 or uid!=os.getuid() or uid!=os.geteuid()
            or not isinstance(challenge,str) or not HEX64.fullmatch(challenge)
            or peer.active_console_uid()!=uid):raise ValueError('no verified active local owner')
    before=_snapshot(pin,uid)
    if peer.static_identity(pin) is not True:raise ValueError('helper static code identity rejected')
    if _snapshot(pin,uid)!=before:raise ValueError('helper changed before launch')
    p=subprocess.Popen([pin.path],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                       shell=False,close_fds=True,cwd='/',env={'PATH':'/usr/bin:/bin'},bufsize=0)
    try:
        # Popen waits for exec success. No authentication prompt occurs in
        # exact helper until the inherited pipe receives the challenge.
        if (p.poll() is not None or peer.peer_identity(p.pid,pin) is not True
                or p.poll() is not None or _snapshot(pin,uid)!=before
                or peer.active_console_uid()!=uid):raise ValueError('live helper code identity rejected')
        p.stdin.write(challenge.encode('ascii'));p.stdin.close()
        raw=_read_bounded(p,time.monotonic()+MAX_HELPER_SECONDS)
        if peer.active_console_uid()!=uid or _snapshot(pin,uid)!=before:raise ValueError('helper or active owner changed')
        _proof(raw,challenge,uid)
        return raw
    finally:
        if p.poll() is None:
            p.terminate()
            try:p.wait(timeout=2)
            except subprocess.TimeoutExpired:p.kill();p.wait(timeout=2)
        for stream in (p.stdin,p.stdout):
            if stream and not stream.closed:stream.close()

class NativeTransport:
    """One-use opaque object handoff to retained PresenceBinding.

    Must be constructed only by separately trusted local owner application's
    native code; not from any browser route. Actual installed running updater
    observer remains independently required (a selected path/hash is not it).
    """
    def __init__(self,pin,owner_uid,updater_sha,*,peer=None,observe_loaded_updater=None,runner=run_pinned_native):
        pin.requirement()
        if type(owner_uid) is not int or owner_uid<=0 or not isinstance(updater_sha,str) or not HEX64.fullmatch(updater_sha):raise ValueError('invalid local owner/updater identity')
        self.pin=pin;self.uid=owner_uid;self.updater_sha=updater_sha
        self.peer=peer;self.observe=observe_loaded_updater;self.runner=runner
        self.lock=threading.Lock();self.attempt=threading.Lock();self.result=None
    def console(self):
        try:
            v=self.peer.active_console_uid();source=self.observe()
            return v if type(v) is int and v==self.uid and type(source) is str and source==self.updater_sha else None
        except Exception:return None
    def _current(self):
        return self.console()==self.uid
    def create_binding(self,clock=time.monotonic):
        return PresenceBinding(owner_uid=self.uid,helper_sha=self.pin.file_sha256,updater_sha=self.updater_sha,
            verify_private_native_proof=self.consume,active_console_uid=self.console,clock=clock)
    def owner_started(self,binding):
        """Owner-initiated private, synchronous action only, no HTTP exposure.

        Returns session secret only to native presentation; future ephemeral
        webview transport still separately required. No native helper runs if
        exact local runtime/console proof missing.
        """
        if (type(binding) is not PresenceBinding or binding.verify_private_native_proof!=self.consume
                or binding.active_console_uid!=self.console):return None
        if not self.attempt.acquire(blocking=False):return None
        try:
            with self.lock:self.result=None
            if not self._current():binding.close_native();return None
            ch=binding.begin_native()
            if ch is None:return None
            raw=self.runner(self.pin,ch,self.uid,self.peer)
            if not self._current():raise ValueError('updater changed')
            _proof(raw,ch,self.uid)
            opaque=object()
            proof=NativeProof(ch,self.uid,self.uid,self.pin.file_sha256,self.updater_sha,True,True,True)
            with self.lock:self.result=(opaque,proof)
            return binding.complete_native(opaque)
        except Exception:
            binding.close_native()
            return None
        finally:
            with self.lock:self.result=None
            self.attempt.release()
    def consume(self,channel,challenge):
        with self.lock:
            r=self.result;self.result=None
        if r is None or channel is not r[0] or challenge!=r[1].challenge or not self._current():return None
        return r[1]
