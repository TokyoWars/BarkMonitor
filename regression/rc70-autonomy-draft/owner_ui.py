"""Source-only owner-mode forms for the existing loopback updater.

This adds no installer, remote control or trust bootstrap. The existing protected
updater boundary (loopback client, exact Host and Origin, no forwarded headers)
and its process CSRF token are required. Only local provisioning can bind a
readiness verifier, an owner identity check and secure roots. No network/HTTP
request can do so. The default composition is inert.
"""
import html, re, secrets, threading, time
from urllib.parse import parse_qs
from local_trust import read_grant
from owner_grant import enable, revoke, read_pin, GRANT_NAME
from shared_lock import UpdateLock, open_root
import os

ENABLE='/owner-mode/enable'
REVOKE='/owner-mode/revoke'
PATHS=(ENABLE,REVOKE)
HOST='127.0.0.1:8767'
ORIGIN='http://'+HOST
MAX_FORM=1024
TTL=300

def _headers(h,name):
    return h.headers.get_all(name,[])

def _loopback(h):
    # In addition to exact original Handler.local(), reject duplicate/surprising
    # browser fetch metadata for mutations. Loopback is NOT an OS identity proof.
    return (h.local() and h.client_address[0]=='127.0.0.1'
            and _headers(h,'Host')==[HOST])

def _form_values(h,csrf):
    if (h.command!='POST' or h.path not in PATHS or not _loopback(h)
            or _headers(h,'Origin')!=[ORIGIN]
            or _headers(h,'Sec-Fetch-Site') not in ([],['same-origin'])
            or _headers(h,'Transfer-Encoding') or _headers(h,'Expect')
            or _headers(h,'Content-Type')!=['application/x-www-form-urlencoded']):
        raise ValueError('request rejected')
    lengths=_headers(h,'Content-Length')
    if len(lengths)!=1 or not re.fullmatch(r'[1-9][0-9]{0,3}',lengths[0]):
        raise ValueError('request rejected')
    n=int(lengths[0])
    if n>MAX_FORM:raise ValueError('request rejected')
    data=h.rfile.read(n)
    if len(data)!=n:raise ValueError('request rejected')
    q=parse_qs(data.decode('ascii'),keep_blank_values=True,strict_parsing=True,
               errors='strict',max_num_fields=4)
    fields={'token','challenge','confirm'}
    if h.path==ENABLE:fields.add('pin')
    if (set(q)!=fields or any(len(v)!=1 for v in q.values())
            or not isinstance(csrf,str)
            or not secrets.compare_digest(q['token'][0],csrf)
            or q['confirm'][0]!=('enable' if h.path==ENABLE else 'revoke')
            or not re.fullmatch(r'[A-Za-z0-9_-]{43}',q['challenge'][0])):
        raise ValueError('request rejected')
    return {k:v[0] for k,v in q.items()}

class OwnerMode:
    """Bind only from independently trusted local installer configuration.

    check_owner receives the current request for local owner authentication;
    check_ready independently verifies the real opt-in prerequisites (not any
    form value). Both must return literal True. Neither is implemented here.
    No readiness or owner identity claim follows from rendering these forms.
    """
    def __init__(self,grant_root,training_root,*,check_owner,check_ready,clock=time.monotonic):
        self.grant_root=grant_root
        self.training_root=training_root
        self.check_owner=check_owner
        self.check_ready=check_ready
        self.clock=clock
        self.challenges={}
        self.mutex=threading.Lock()
    def _status(self):
        fd=open_root(self.grant_root)
        try:
            try:pin=read_pin(fd)['key_sha256']
            except (OSError,ValueError):pin=None
            try:grant=read_grant(self.grant_root)
            except FileNotFoundError:
                # Distinguish missing root from missing grant; open_root succeeded.
                return pin,'disabled'
            except (OSError,ValueError):return pin,'invalid'
            return pin,'enabled' if grant['key_sha256']==pin else 'invalid'
        finally:os.close(fd)
    @staticmethod
    def _true(fn,*args):
        try:return callable(fn) and fn(*args) is True
        except Exception:return False
    def render(self,h,csrf):
        """Read-only rendering, no grant/lock file creation and no installer."""
        if not _loopback(h) or not self._true(self.check_owner,h):
            return ''
        with self.mutex:
            self.challenges.clear()
            try:pin,status=self._status()
            except (OSError,ValueError):pin,status=None,'unavailable'
            ready=self._true(self.check_ready)
            esc=html.escape
            body='<section><h2>Unattended dashboard updates</h2><p>'
            body+=esc({'disabled':'Off · local approval stays required.','enabled':'Local opt-in recorded; actual operating status requires independent verification.','invalid':'Local enrollment invalid; unattended updates must stop.','unavailable':'Local enrollment unavailable; unattended updates must stop.'}[status])+'</p>'
            if not ready:body+='<p>Implementation not independently ready. Enabling is unavailable.</p>'
            def form(path,fields,label):
                challenge=secrets.token_urlsafe(32)
                # Each newly rendered page invalidates prior page challenges.
                self.challenges[challenge]=(path,self.clock()+TTL,pin)
                return ('<form method="post" action="'+path+'"><input type="hidden" name="token" value="'+esc(csrf,quote=True)+'"><input type="hidden" name="challenge" value="'+challenge+'">'+fields+'<button>'+label+'</button></form>')
            if ready and pin and status=='disabled':
                body+='<p>Only the pinned, tested dashboard release channel is eligible. Evidence, recorder, model, capture and audit protections remain unchanged.</p><p>Publisher key SHA-256: <code>'+esc(pin)+'</code></p>'
                body+=form(ENABLE,'<label>Confirm publisher fingerprint <input type="text" name="pin" maxlength="64" required autocomplete="off"></label><p><label><input type="checkbox" name="confirm" value="enable" required> I opt in to eligible unattended dashboard updates.</label></p>','Enable unattended mode')
            if status in ('enabled','invalid'):
                body+=form(REVOKE,'<label><input type="checkbox" name="confirm" value="revoke" required> Revert to local approval.</label>','Revoke unattended mode')
            return body+'</section>'
    def submit(self,h,csrf):
        """One bounded owner mutation under the exact existing update lock."""
        try:
            q=_form_values(h,csrf)
            if not self._true(self.check_owner,h):return 'OWNER_REQUEST_REJECTED'
        except Exception:return 'OWNER_REQUEST_REJECTED'
        with self.mutex:
            challenge=self.challenges.pop(q['challenge'],None)
            if challenge is None or challenge[0]!=h.path or not self.clock()<challenge[1]:
                return 'OWNER_REQUEST_REJECTED'
            # No retry with the same challenge, including a busy update lock.
            self.challenges.clear()
            try:
                with UpdateLock(self.grant_root,self.training_root) as lock:
                    if not self._true(self.check_owner,h):return 'OWNER_REQUEST_REJECTED'
                    if h.path==REVOKE:
                        revoke(lock)
                        return 'OWNER_REVOKED'
                    if (not self._true(self.check_ready) or q['pin']!=challenge[2]
                            or not re.fullmatch(r'[0-9a-f]{64}',q['pin'])):
                        return 'OWNER_NOT_READY_OR_PIN_CHANGED'
                    enable(lock,q['pin'],confirmed=True,implementation_ready=True)
                    return 'OWNER_ENROLLED'
            except BlockingIOError:return 'OWNER_UPDATE_BUSY'
            except (OSError,ValueError):return 'OWNER_LOCAL_STATE_REJECTED'
            except Exception:return 'OWNER_LOCAL_STATE_REJECTED'

MESSAGES={
    'OWNER_REQUEST_REJECTED':'Owner request rejected. No owner setting changed by this request.',
    'OWNER_NOT_READY_OR_PIN_CHANGED':'Owner opt-in unavailable: readiness or publisher fingerprint not verified.',
    'OWNER_REVOKED':'Unattended mode revoked; per-release local approval remains required.',
    'OWNER_ENROLLED':'Local opt-in recorded. Actual unattended operation is not established by enrollment.',
    'OWNER_UPDATE_BUSY':'Owner setting not changed: another update transaction holds the lock.',
    'OWNER_LOCAL_STATE_REJECTED':'Owner setting could not be verified. Check local state before continuing.',
}
