"""Compose inert owner form hooks against the exact archived updater seed.

No installation or local binding. Existing manual routes remain unchanged.
A future trusted local integration must supply OwnerMode with independently
verified owner and readiness callbacks; the default None exposes no forms or
mutations. No request handler accepts configuration or key material.
"""
import hashlib
from exact_fetch import SEED_SHA, compose as compose_fetch

def _replace_once(src,old,new):
    if src.count(old)!=1:raise ValueError('updater source anchor changed')
    return src.replace(old,new,1)

def compose(seed):
    if type(seed) is not bytes or hashlib.sha256(seed).hexdigest()!=SEED_SHA:
        raise ValueError('unexpected updater seed')
    s=compose_fetch(seed).decode('utf-8')
    s=_replace_once(s,'TOKEN=secrets.token_urlsafe(32); CANDIDATE=None; LAST=\'No update staged.\'','TOKEN=secrets.token_urlsafe(32); CANDIDATE=None; LAST=\'No update staged.\'\n# Deliberately inert until trusted local owner authentication and readiness are bound.\nOWNER_MODE=None')
    s=_replace_once(s,"        body+='<p><a href=", "        if OWNER_MODE is not None:\n            body+=OWNER_MODE.render(self,TOKEN)\n        body+='<p><a href=")
    s=_replace_once(s,"        global CANDIDATE,LAST\n        if not self.local()", """        global CANDIDATE,LAST
        if self.path in ('/owner-mode/enable','/owner-mode/revoke'):
            if OWNER_MODE is None:return self.send_error(403)
            from owner_ui import MESSAGES
            result=OWNER_MODE.submit(self,TOKEN)
            if result=='OWNER_REQUEST_REJECTED':return self.send_error(403)
            LAST=MESSAGES[result]
            return self.send_page()
        if not self.local()""")
    result=s.encode()
    compile(result,'<source-only updater>','exec')
    return result
