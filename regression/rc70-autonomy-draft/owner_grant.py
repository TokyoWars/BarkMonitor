"""Owner-controlled local enrollment and revocation, under the updater lock.

A separately provisioned, trusted local publisher pin is required. No network,
key provisioning, credentials, remote route, implicit consent, or auto-install.
Only the exact future updater's same-origin protected owner form may invoke
these methods after authenticating the local user. That form's submitted value
is a confirmation of the local pin, not a supplied signing key.
"""
import os, stat, secrets
from local_trust import REPO,CHANNEL,SCOPE,key_digest,decode,canonical,read_grant
from shared_lock import open_root

PIN_FIELDS={'schema','repository','channel','scope','public_key','key_sha256'}
PIN_NAME='publisher-pin.json'
GRANT_NAME='owner-grant.json'
def read_small(rootfd,name):
    f=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=rootfd)
    try:
        s=os.fstat(f)
        if not stat.S_ISREG(s.st_mode) or s.st_uid!=os.getuid() or stat.S_IMODE(s.st_mode)!=0o600 or s.st_nlink!=1 or not 0<s.st_size<=4096:
            raise ValueError('insecure local owner metadata')
        with os.fdopen(os.dup(f),'rb') as p:raw=p.read(4097)
        if len(raw)!=s.st_size:raise ValueError('local owner metadata changed')
        return decode(raw,4096)
    finally:os.close(f)

def read_pin(rootfd):
    p=read_small(rootfd,PIN_NAME)
    if set(p)!=PIN_FIELDS or type(p['schema']) is not int or p['schema']!=1 or (p['repository'],p['channel'],p['scope'])!=(REPO,CHANNEL,SCOPE) or p['key_sha256']!=key_digest(p['public_key']):
        raise ValueError('invalid pinned publisher')
    return p
def atomic_record(rootfd,name,raw):
    tmp='.owner-grant-'+secrets.token_hex(16)+'.tmp'
    f=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=rootfd)
    try:
        with os.fdopen(f,'wb') as out:out.write(raw);out.flush();os.fsync(out.fileno())
        os.rename(tmp,name,src_dir_fd=rootfd,dst_dir_fd=rootfd)
        os.fsync(rootfd)
    finally:
        try:os.unlink(tmp,dir_fd=rootfd)
        except FileNotFoundError:pass
def enable(lock,confirmed_pin,*,confirmed,implementation_ready):
    lock.assert_update()
    if confirmed is not True or implementation_ready is not True:raise ValueError('explicit local owner enrollment and ready implementation required')
    rootfd=open_root(lock.grant_root)
    try:
        a=os.fstat(rootfd);b=os.fstat(lock.rootfd)
        if (a.st_dev,a.st_ino)!=(b.st_dev,b.st_ino):raise ValueError('owner root changed')
        pin=read_pin(rootfd)
        if not isinstance(confirmed_pin,str) or confirmed_pin!=pin['key_sha256']:raise ValueError('publisher fingerprint not confirmed')
        grant=dict(pin,enabled=True)
        # Read an existing valid same-key opt-in idempotently; never change a
        # key implicitly under an existing grant. Revoke and re-enroll if needed.
        try:old=read_small(rootfd,GRANT_NAME)
        except FileNotFoundError:old=None
        if old is not None:
            if old!=grant:raise ValueError('existing grant differs; revoke first')
        else:atomic_record(rootfd,GRANT_NAME,canonical(grant))
        lock.assert_update()
        if read_pin(rootfd)!=pin or read_grant(lock.grant_root)!=grant:raise ValueError('local enrollment readback failed')
        return {'enabled':True,'key_sha256':pin['key_sha256'],'scope':SCOPE}
    finally:os.close(rootfd)
def revoke(lock):
    lock.assert_update()
    try:os.unlink(GRANT_NAME,dir_fd=lock.rootfd)
    except FileNotFoundError:pass
    os.fsync(lock.rootfd)
    lock.assert_update()
    try:os.stat(GRANT_NAME,dir_fd=lock.rootfd,follow_symlinks=False)
    except FileNotFoundError:return {'enabled':False}
    raise ValueError('revocation readback failed')
