#!/usr/bin/env python3
"""Locally approved path-only BarkPrint migration. Never deletes evidence or Downloads."""
import datetime as dt, fcntl, hashlib, json, os, plistlib, re, shutil, subprocess, sys, tempfile, time
from pathlib import Path
H=Path.home(); APP=H/'BarkMonitor-App'; LIVE=H/'BarkPrint-Live'; OLD=H/'Downloads'/'BarkMonitor-Management-0.4.2'; NEW=APP/'shared-analysis'; SCRIPT=LIVE/'barkprint-v04.py'
LABEL='local.barkprint.live.v04'; DOMAIN=f'gui/{os.getuid()}'; TARGET=DOMAIN+'/'+LABEL; PLIST=H/'Library/LaunchAgents'/(LABEL+'.plist')
BEFORE='84a21286b75085e84bbf04cd40ad52e3059b8e928e8e8857f28f77df6257c7b4'; AFTER='610ee37caf53e665f7b2b10300b3fbc24a712c65535e40badc8eb8c38c4fc0bb'; REF='a5e4c29be35beee08247ec051439f18cb03f9c0330a5f9a0d1fa893cd4c1dfdc'; CAPTURE='fe4394fd4c499716e80ff07743a4cb96a088d22fe869fb4810dd9988e18dc988'; GIB=1024**3
FILES={'episode_review.py':'1e60ce25499e54e61bcc30ef648b46c1b179d71acde0b486377a2147214afc08','yamnet_common.py':'7091f3a5875f92631971760504b0a0c6879da28f8d8b8fb0afb1d5f06339c78d','context_experiment.py':None,'research.py':None}
def require(v,msg):
    if not v:raise RuntimeError(msg)
def sha(b):return hashlib.sha256(b).hexdigest()
def read(p):
    require(p.is_file() and not p.is_symlink() and p.stat().st_nlink==1,'Unsafe or missing file: '+str(p));return p.read_bytes()
def patched(data):
    require(sha(data)==BEFORE,'Unexpected BarkPrint source')
    for a,b in [(b"HOME/'Downloads'/'BarkMonitor-Management-0.4.2'",b"HOME/'BarkMonitor-App'/'shared-analysis'"),(b"HOME/'Downloads'/'BarkPrint-v02-20261213-145945-254062'/'reference.npz'",b"BASE/'reference.npz'")]:
        require(data.count(a)==1,'Unexpected path');data=data.replace(a,b)
    require(sha(data)==AFTER,'Candidate hash mismatch');compile(data,str(SCRIPT),'exec');return data
def write(p,data,mode=0o600):
    fd,tmp=tempfile.mkstemp(dir=p.parent,prefix='.relocate-')
    try:
        with os.fdopen(fd,'wb') as f:f.write(data);f.flush();os.fsync(f.fileno())
        os.chmod(tmp,mode);os.replace(tmp,p)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
def cmd(*args):return subprocess.run(['/bin/launchctl',*args],capture_output=True,text=True,timeout=45)
def loaded():return cmd('print',TARGET).returncode==0
def epoch(s):return dt.datetime.fromisoformat(s.replace('Z','+00:00')).timestamp()
def status():return json.loads(read(LIVE/'status.json'))
def stop():
    if loaded():cmd('bootout',TARGET)
    for _ in range(60):
        if not loaded():return
        time.sleep(1)
    raise RuntimeError('BarkPrint did not unload')
def lock():
    for _ in range(40):
        f=(LIVE/'service.lock').open('a')
        try:fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB);return f
        except BlockingIOError:f.close();time.sleep(.5)
    raise RuntimeError('BarkPrint lock remains held')
def start():
    if not loaded():
        r=cmd('bootstrap',DOMAIN,str(PLIST));require(r.returncode==0 or loaded(),'BarkPrint bootstrap failed')
def verify(digest,oldrun):
    for _ in range(75):
        try:
            s=status();p=cmd('print',TARGET);m=re.search(r'(?m)^\s*pid = (\d+)\s*$',p.stdout)
            if s['run_id']!=oldrun and s['status']=='running' and s['script_sha256']==digest and s['reference_sha256']==REF and s['capture_sha256']==CAPTURE and s['audio_budget_bytes']==s['minimum_free_bytes']==10*GIB and s['capture_seconds']>=4 and 0<=time.time()-epoch(s['updated_utc'])<25 and 0<=time.time()-epoch(s['last_packet_utc'])<25 and p.returncode==0 and m and int(m.group(1))==s['pid']:return s
        except (OSError,ValueError,KeyError,RuntimeError):pass
        time.sleep(1)
    raise RuntimeError('Fresh audio capture not verified')
PROBE=r'''
import sys,json,hashlib
from pathlib import Path
p=Path(sys.argv[1]).resolve(); old=Path(sys.argv[2]).resolve(); sys.path.insert(0,str(p))
import episode_review as er
mods={}
for k in ('episode_review','context_experiment','yamnet_common','research'):
    f=Path(sys.modules[k].__file__).resolve()
    if f.parent!=p:raise RuntimeError('Unexpected module location: '+k+' '+str(f))
    mods[f.name]=hashlib.sha256(f.read_bytes()).hexdigest()
for k,v in list(sys.modules.items()):
    f=getattr(v,'__file__',None)
    if f:
        f=Path(f).resolve()
        if (f.is_relative_to(p) or f.is_relative_to(old)) and f.name not in mods:raise RuntimeError('Unexpected local dependency: '+str(f))
        if p!=old and f.is_relative_to(Path.home()/'Downloads'):raise RuntimeError('Remaining Downloads import: '+str(f))
rows,excluded=er.inventory(Path.home()/'BarkMonitor')
print(json.dumps({'modules':mods,'closed_inventory':len(rows),'exclusions':dict(excluded)}))
'''
def probe(py,folder):
    r=subprocess.run([py,'-I','-B','-c',PROBE,str(folder),str(OLD)],cwd=LIVE,capture_output=True,text=True,timeout=120)
    require(r.returncode==0,'Dependency probe failed: '+r.stderr[-1800:]);return json.loads(r.stdout.strip())
def main():
    require(sys.platform=='darwin' and os.getuid()!=0,'Run on recorder Mac as logged-in user');os.umask(0o077)
    require(sys.argv[1:] in ([],['--apply']),'Use --apply or no arguments for preflight only')
    for p in (APP,LIVE,OLD):require(p.is_dir() and not p.is_symlink(),'Unsafe directory: '+str(p))
    plist=plistlib.loads(read(PLIST));args=plist['ProgramArguments'];require(plist['Label']==LABEL and len(args)==3 and args[1:]==[str(SCRIPT),'--run'],'Unexpected LaunchAgent');py=args[0];require(Path(py).is_file(),'Interpreter missing')
    data=read(SCRIPT);candidate=patched(data);s=status();cfg=json.loads(read(LIVE/'config.json'));p=cmd('print',TARGET);m=re.search(r'(?m)^\s*pid = (\d+)\s*$',p.stdout)
    require(p.returncode==0 and m and int(m.group(1))==s['pid'] and s['status']=='running' and s['script_sha256']==BEFORE and 0<=time.time()-epoch(s['updated_utc'])<30,'BarkPrint not verifiably running')
    require(sha(read(LIVE/'reference.npz'))==cfg['reference_sha256']==s['reference_sha256']==REF,'Reference mismatch');require(sha(read(LIVE/'capture'))==cfg['capture_sha256']==s['capture_sha256']==CAPTURE,'Capture mismatch');require(s['audio_budget_bytes']==s['minimum_free_bytes']==10*GIB and shutil.disk_usage(LIVE).free>=20*GIB,'Unexpected storage configuration')
    sources={n:read(OLD/n) for n in FILES}
    for n,b in sources.items():
        require(FILES[n] is None or sha(b)==FILES[n],'Source hash mismatch: '+n);compile(b,n,'exec');print('Source:',n,sha(b),flush=True)
    old=probe(py,OLD);require(old['modules']=={n:sha(b) for n,b in sources.items()},'Old import fingerprints differ');print('PASS current imports; inventory count:',old['closed_inventory'],flush=True)
    require(not NEW.is_symlink(),'Unsafe destination');NEW.mkdir(mode=0o700,exist_ok=True)
    require(set(p.name for p in NEW.iterdir())<=set(FILES),'Unexpected destination contents')
    for n,b in sources.items():
        p=NEW/n
        if p.exists() or p.is_symlink():require(read(p)==b,'Existing destination differs: '+n)
        else:
            with p.open('xb') as f:f.write(b);f.flush();os.fsync(f.fileno())
        require(read(p)==b,'Copy verification failed')
    new=probe(py,NEW);require(new['modules']==old['modules'],'Permanent imports differ');print('PASS permanent imports; inventory count:',new['closed_inventory'],flush=True)
    with tempfile.TemporaryDirectory(prefix='.analysis-test-',dir=LIVE) as d:
        p=Path(d)/'barkprint.py';p.write_bytes(candidate);subprocess.run([py,'-B',str(p),'--self-test'],cwd=LIVE,check=True,timeout=120)
    print('PASS path-only candidate replay; no recording or Downloads changed',flush=True)
    if not sys.argv[1:]:print('PREFLIGHT COMPLETE; engine unchanged');return
    require(read(SCRIPT)==data and all(read(NEW/n)==b for n,b in sources.items()),'Source changed during checks');require(status()['run_id']==s['run_id'],'BarkPrint run changed during checks')
    backup=LIVE/('barkprint-v04.py.before-paths-'+dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ'))
    with backup.open('xb') as f:f.write(data);f.flush();os.fsync(f.fileno())
    require(read(backup)==data,'Backup verification failed');mode=SCRIPT.stat().st_mode&0o777
    print('Restarting ONLY BarkPrint; original recorder remains untouched. Backup:',backup,flush=True)
    try:
        stop()
        with lock():write(SCRIPT,candidate,mode)
        start();fresh=verify(AFTER,s['run_id'])
    except BaseException as exc:
        print('Migration failed; restoring previous BarkPrint:',exc,flush=True)
        try:
            stop()
            with lock():write(SCRIPT,data,mode)
            start();verify(BEFORE,s['run_id']);print('Rollback verified',flush=True)
        except Exception as rb:print('ROLLBACK NOT VERIFIED:',rb,'Backup:',backup,flush=True)
        raise
    print(json.dumps({k:fresh.get(k) for k in ('run_id','capture_seconds','script_sha256','reference_sha256','capture_sha256','audio_budget_bytes','candidate_audio_missing_windows','audit_audio_missing','sample_discontinuities')},indent=2));print('SUCCESS: permanent imports and fresh capture verified. Keep Downloads until next comparison succeeds.',flush=True)
if __name__=='__main__':main()
