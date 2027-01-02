#!/usr/bin/env python3
"""Install only the pinned signed-receipt updater. No dashboard or recorder restart."""
import base64, hashlib, json, os, plistlib, re, stat, subprocess, sys, tempfile, time, urllib.request, zlib
from pathlib import Path

PAYLOAD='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'
NEW_SHA='8bc0dea93c91a21175b910d1fbfe1ce8b407fd2296f9bb6ddcfc3cf7d3d3fbd5'
OLD_SHA='b6a4887c8d7dc73c6213f1d6a227a0aec17818438bd2d06b8679fdbe3ab1979d'
KEY_SHA='0a6b2449edb15123cb2f60ed1444ea9408925097fd8372550054924a86543360'
def sha(b):return hashlib.sha256(b).hexdigest()
def regular(path,limit):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    try:
        s=os.fstat(fd)
        if not stat.S_ISREG(s.st_mode) or s.st_uid!=os.getuid() or not 0<s.st_size<=limit:
            raise ValueError('Unsafe file '+path.name)
        with os.fdopen(os.dup(fd),'rb') as f:b=f.read(limit+1)
        if len(b)!=s.st_size:raise ValueError('File changed')
        return b
    finally:os.close(fd)
def ctl(*args):
    return subprocess.run(['/bin/launchctl',*args],capture_output=True,text=True,timeout=30)
def atomic(path,data,mode):
    fd,tmp=tempfile.mkstemp(prefix='.barkmonitor-updater-',dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as f:
            os.fchmod(f.fileno(),mode);f.write(data);f.flush();os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
def running(target):
    r=ctl('print',target)
    return r.returncode==0 and 'state = running' in r.stdout
def health(target):
    for _ in range(25):
        try:
            if running(target):
                with urllib.request.urlopen('http://127.0.0.1:8767/',timeout=2) as r:
                    if r.status==200 and b'BarkMonitor' in r.read(65536):return True
        except (OSError,ValueError):pass
        time.sleep(1)
    return False
def main():
    home=Path.home(); app=home/'BarkMonitor-App'; dest=app/'dashboard_updater.py'
    if app.is_symlink() or not app.is_dir():raise ValueError('Unsafe app directory')
    pinroot=home/'.barkmonitor-release-trust-v1'
    s=pinroot.lstat()
    if not stat.S_ISDIR(s.st_mode) or s.st_uid!=os.getuid() or stat.S_IMODE(s.st_mode)!=0o700:raise ValueError('Unsafe pin directory')
    pin=json.loads(regular(pinroot/'publisher-pin.json',4096))
    if pin.get('key_sha256')!=KEY_SHA or sha(base64.b64decode(pin['public_key'].split()[1],validate=True))!=KEY_SHA:
        raise ValueError('Publisher pin mismatch')
    old=regular(dest,2*1024*1024)
    if sha(old)==NEW_SHA:
        print('Verified updater already installed.');return
    if sha(old)!=OLD_SHA:raise ValueError('Installed updater differs from verified baseline; nothing changed')
    data=zlib.decompress(base64.b64decode(PAYLOAD,validate=True))
    if sha(data)!=NEW_SHA:raise ValueError('Updater payload mismatch')
    compile(data,'dashboard_updater.py','exec')
    agents=home/'Library/LaunchAgents'; matches=[]
    for p in agents.glob('*.plist'):
        try:
            d=plistlib.loads(regular(p,1024*1024))
            args=d.get('ProgramArguments',[])
            if isinstance(args,list) and str(dest) in args and args.index(str(dest))==1 and d.get('Label'):
                matches.append(d['Label'])
        except (OSError,ValueError,plistlib.InvalidFileException):continue
    if len(matches)!=1 or not re.fullmatch(r'[A-Za-z0-9._-]+',matches[0]):
        raise ValueError('Cannot identify one updater LaunchAgent; nothing changed')
    target='gui/'+str(os.getuid())+'/'+matches[0]
    if not running(target) or not health(target):raise ValueError('Existing updater health unverified; nothing changed')
    mode=stat.S_IMODE(dest.lstat().st_mode)
    backup=app/('dashboard_updater.py.backup-'+OLD_SHA[:16])
    try:
        fd=os.open(backup,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
        with os.fdopen(fd,'wb') as f:f.write(old);f.flush();os.fsync(f.fileno())
    except FileExistsError:
        if sha(regular(backup,2*1024*1024))!=OLD_SHA:raise ValueError('Backup conflict')
    if sha(regular(dest,2*1024*1024))!=OLD_SHA:raise ValueError('Updater changed before install')
    atomic(dest,data,mode)
    try:
        r=ctl('kickstart','-k',target)
        if r.returncode or not health(target):raise RuntimeError('Updater restart failed')
        if sha(regular(dest,2*1024*1024))!=NEW_SHA:raise RuntimeError('Updater readback failed')
    except BaseException:
        atomic(dest,old,mode)
        ctl('kickstart','-k',target)
        if not health(target):print('Previous updater restored; health requires attention.',file=sys.stderr)
        raise
    print('Signed-receipt updater installed and responding. Dashboard and recorders were not restarted.')
    print('Backup:',backup)
if __name__=='__main__':
    try:main()
    except Exception as e:print('Stopped:',str(e),file=sys.stderr);sys.exit(1)
