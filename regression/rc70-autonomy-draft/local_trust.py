"""Local, pinned Ed25519 release receipt verification; source-only integration.
No key enrollment, signing service, network, installer or remote authorization.
A receipt's signer must be separately authorized to attest successful exact CI.
"""
import base64, hashlib, json, os, re, stat, struct, subprocess, tempfile
from pathlib import Path
from eligibility import SHA, COMMIT, CHANNEL, SCOPE, has
from pinned_package import Receipt, canonical, no_duplicate, no_constant

NAMESPACE='barkmonitor-dashboard-release-v1'
PRINCIPAL='barkmonitor-release'
REPO='TokyoWars/BarkMonitor'
FIELDS={'schema','repository','channel','scope','commit','package_sha','source_sha',
        'base_sha','dependencies_sha','rc','ci_run','ci_commit','ci_passed',
        'release_gate_passed','issued','expires'}
GRANT_FIELDS={'schema','repository','channel','scope','enabled','public_key','key_sha256'}
def key_blob(key):
    if not isinstance(key,str) or not re.fullmatch(r'ssh-ed25519 [A-Za-z0-9+/]+={0,2}',key):
        raise ValueError('Ed25519 key required')
    b=base64.b64decode(key.split(' ')[1],validate=True)
    if len(b)!=51 or b[:19]!=struct.pack('>I',11)+b'ssh-ed25519'+struct.pack('>I',32):
        raise ValueError('invalid Ed25519 key blob')
    return b
def key_digest(key):
    return hashlib.sha256(key_blob(key)).hexdigest()
def decode(raw,max_size):
    if type(raw) is not bytes or not 0<len(raw)<=max_size:
        raise ValueError('invalid local data length')
    d=json.loads(raw,object_pairs_hook=no_duplicate,parse_constant=no_constant)
    if type(d) is not dict or canonical(d)!=raw:
        raise ValueError('noncanonical JSON')
    return d
def read_grant(root):
    # This is a local-only trust root and must be created by the Mac owner's
    # separately protected enrollment flow, never by a downloaded manifest.
    root=Path(root)
    flags=os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW
    fd=os.open(root,flags)
    try:
        s=os.fstat(fd)
        if s.st_uid!=os.getuid() or stat.S_IMODE(s.st_mode)!=0o700:
            raise ValueError('insecure grant directory')
        g=os.open('owner-grant.json',os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd)
        try:
            s=os.fstat(g)
            if not stat.S_ISREG(s.st_mode) or s.st_uid!=os.getuid() or stat.S_IMODE(s.st_mode)!=0o600 or s.st_nlink!=1 or not 0<s.st_size<=4096:
                raise ValueError('insecure owner grant')
            with os.fdopen(os.dup(g),'rb') as f:raw=f.read(4097)
            if len(raw)!=s.st_size:raise ValueError('grant changed')
        finally:os.close(g)
    finally:os.close(fd)
    d=decode(raw,4096)
    if set(d)!=GRANT_FIELDS or type(d['schema']) is not int or d['schema']!=1 or (d['repository'],d['channel'],d['scope'])!=(REPO,CHANNEL,SCOPE) or d['enabled'] is not True or d['key_sha256']!=key_digest(d['public_key']):
        raise ValueError('missing or invalid owner opt-in')
    return d
def verify(raw,signature,root,*,now,expected_commit):
    grant=read_grant(root)
    d=decode(raw,8192)
    if set(d)!=FIELDS or type(d['schema']) is not int or d['schema']!=1 or (d['repository'],d['channel'],d['scope'])!=(REPO,CHANNEL,SCOPE):
        raise ValueError('receipt scope mismatch')
    if not has(COMMIT,expected_commit) or d['commit']!=expected_commit or d['ci_commit']!=expected_commit or not all(has(SHA,d[k]) for k in ('package_sha','source_sha','base_sha','dependencies_sha')):
        raise ValueError('receipt identity mismatch')
    if any(type(d[k]) is not int for k in ('rc','ci_run','issued','expires')) or type(now) is not int or d['rc']<=1 or d['ci_run']<=0 or not 0<=d['issued']<=now<d['expires']<=d['issued']+1800 or d['source_sha']==d['base_sha']:
        raise ValueError('receipt stale or invalid')
    if d['ci_passed'] is not True or d['release_gate_passed'] is not True:
        raise ValueError('receipt gates failed')
    if type(signature) is not bytes or not 0<len(signature)<=4096 or not re.fullmatch(rb'-----BEGIN SSH SIGNATURE-----\n(?:[A-Za-z0-9+/=]+\n)+-----END SSH SIGNATURE-----\n',signature):
        raise ValueError('invalid signature format')
    with tempfile.TemporaryDirectory() as tmp:
        p=Path(tmp)
        allowed=p/'allowed'
        allowed.write_text(f'{PRINCIPAL} namespaces="{NAMESPACE}" {grant["public_key"]}\n',encoding='ascii')
        sig=p/'receipt.sig';sig.write_bytes(signature)
        r=subprocess.run(['/usr/bin/ssh-keygen','-Y','verify','-f',str(allowed),'-I',PRINCIPAL,'-n',NAMESPACE,'-s',str(sig)],input=raw,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=5,check=False)
        if r.returncode!=0:raise ValueError('publisher signature not verified')
    # Reject a revocation or key replacement that occurred during verification.
    if read_grant(root)!=grant:raise ValueError('owner grant changed')
    return Receipt(d['commit'],d['package_sha'],d['source_sha'],d['base_sha'],d['dependencies_sha'],CHANNEL,SCOPE,d['rc'],True,True,True)
