"""Local browser approval adapter for the existing BarkPrint LaunchAgent.
No remote execution or new agent. Does not modify the v0.4 script or evidence.
"""
import datetime as dt, hashlib, json, os, plistlib, re, shutil, subprocess, sys, tempfile, time
from pathlib import Path

LABEL='local.barkprint.live.v04'
BASE_SHA='610ee37caf53e665f7b2b10300b3fbc24a712c65535e40badc8eb8c38c4fc0bb'
MODEL_ID='0.5-dev1-20261216T222710Z'
MODEL_SHA='d90fb80faa02dd2321e9ca8d844de4d159679bcc23cda8094608b09abf4391b8'
REF_SHA='a5e4c29be35beee08247ec051439f18cb03f9c0330a5f9a0d1fa893cd4c1dfdc'
CAPTURE_SHA='fe4394fd4c499716e80ff07743a4cb96a088d22fe869fb4810dd9988e18dc988'
RUN_RE=re.compile(r'\d{8}T\d{6}Z-[0-9a-f]{8}\Z')

def sha(b):return hashlib.sha256(b).hexdigest()
def read(path,limit=1024*1024):
    if path.is_symlink() or path.parent.is_symlink() or not path.is_file():raise ValueError('Unsafe/missing '+path.name)
    with path.open('rb') as f:data=f.read(limit+1)
    if len(data)>limit:raise ValueError('Oversized '+path.name)
    return data

def recent(s,limit=30):
    try:return -2<=time.time()-dt.datetime.fromisoformat(s['updated_utc']).timestamp()<=limit
    except (ValueError,KeyError,TypeError):return False

def replace(path,data,mode=0o600):
    if path.is_symlink() or path.parent.is_symlink():raise ValueError('Unsafe destination')
    fd,name=tempfile.mkstemp(prefix='.shadow-control-',dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as f:f.write(data);f.flush();os.fsync(f.fileno())
        os.chmod(name,mode);os.replace(name,path)
    finally:
        if os.path.exists(name):os.unlink(name)

class ShadowControl:
    def __init__(self,home,wrapper_code,wrapper_sha):
        self.home=Path(home);self.live=self.home/'BarkPrint-Live';self.base=self.live/'barkprint-v04.py';self.wrapper=self.live/'barkprint-v05-shadow.py'
        self.plist=self.home/'Library'/'LaunchAgents'/(LABEL+'.plist');self.domain=f'gui/{os.getuid()}';self.target=self.domain+'/'+LABEL
        self.code=wrapper_code;self.wrapper_sha=wrapper_sha
    def status(self):
        try:
            s=json.loads(read(self.live/'status.json'));run=s['run_id']
            if not RUN_RE.fullmatch(run):raise ValueError('Unexpected run')
            p=plistlib.loads(read(self.plist));enabled=p.get('ProgramArguments',[None,None])[1]==str(self.wrapper)
            r=self.live/'runs'/run/'v05-shadow-status.json'
            info={'enabled':enabled,'original_barkprint_fresh':recent(s) and s.get('status')=='running','state':'off' if not enabled else 'waiting_or_unavailable','model_sha256':MODEL_SHA,'run_id':run}
            if enabled and r.exists():
                w=json.loads(read(r,256*1024))
                if w.get('run_id')==run and w.get('pid')==s.get('pid') and w.get('model_sha256')==MODEL_SHA and w.get('mode')=='metadata_only_live_shadow':
                    info.update(worker=w,state=w['state'] if recent(w) else 'stale')
            return info
        except (ValueError,OSError,KeyError,TypeError,IndexError,plistlib.InvalidFileException) as e:return {'state':'unavailable','error':str(e)[:200]}
    def command(self,*args):return subprocess.run(['/bin/launchctl',*args],capture_output=True,text=True,timeout=45)
    def pid(self):
        r=self.command('print',self.target);m=re.search(r'(?m)^\s*pid = (\d+)\s*$',r.stdout)
        return int(m[1]) if r.returncode==0 and m else None
    def unload(self):
        if self.command('print',self.target).returncode==0:
            self.command('bootout',self.target)
        if self.command('print',self.target).returncode==0:raise RuntimeError('BarkPrint LaunchAgent still loaded')
    def idle_lock(self):
        import fcntl
        path=self.live/'service.lock';deadline=time.monotonic()+20
        while time.monotonic()<deadline:
            fd=os.open(path,os.O_RDWR|os.O_NOFOLLOW)
            try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB);return os.fdopen(fd,'r+')
            except BlockingIOError:os.close(fd);time.sleep(.5)
        raise RuntimeError('BarkPrint service lock remains busy')
    def start(self):
        r=self.command('bootstrap',self.domain,str(self.plist))
        if r.returncode!=0:raise RuntimeError('BarkPrint bootstrap failed: '+r.stderr[:200])
    def check(self,enable):
        if sys.platform!='darwin' or os.getuid()==0:raise ValueError('Local logged-in Mac required')
        hold=json.loads(read(self.home/'BarkMonitor'/'retention-v05.json'))
        if hold.get('hold') is not True or hold.get('enabled') is not False:raise ValueError('Evidence hold / disabled cleanup required')
        if sha(read(self.base))!=BASE_SHA:raise ValueError('v0.4 source mismatch')
        old=read(self.plist);p=plistlib.loads(old);a=p.get('ProgramArguments')
        if p.get('Label')!=LABEL or p.get('Program') is not None or not isinstance(a,list) or len(a)!=3 or a[1] not in (str(self.base),str(self.wrapper)) or a[2]!='--run' or not Path(a[0]).is_file():raise ValueError('Unexpected LaunchAgent arguments')
        s=json.loads(read(self.live/'status.json'));cfg=json.loads(read(self.live/'config.json'))
        if not recent(s) or s.get('status')!='running' or self.pid()!=s.get('pid') or not RUN_RE.fullmatch(s.get('run_id','')):raise ValueError('Current BarkPrint health not verified')
        if s.get('script_sha256')!=BASE_SHA or s.get('reference_sha256')!=REF_SHA or s.get('capture_sha256')!=CAPTURE_SHA or cfg.get('reference_sha256')!=REF_SHA or cfg.get('capture_sha256')!=CAPTURE_SHA or sha(read(self.live/'reference.npz',32*1024**2))!=REF_SHA or sha(read(self.live/'capture',32*1024**2))!=CAPTURE_SHA:raise ValueError('Capture provenance mismatch')
        if s.get('audio_budget_bytes')!=10*1024**3 or s.get('minimum_free_bytes')!=10*1024**3:raise ValueError('Unexpected capture storage limits')
        if enable:
            if shutil.disk_usage(self.live).free<20*1024**3:raise ValueError('Insufficient disk reserve')
            if sha(self.code)!=self.wrapper_sha:raise ValueError('Wrapper checksum mismatch')
            compile(self.code,'barkprint-v05-shadow.py','exec')
            if sha(read(self.home/'BarkPrint-Development'/MODEL_ID/'prototype.npz',32*1024**2))!=MODEL_SHA:raise ValueError('Frozen model mismatch')
        return old,p,s
    def verify(self,oldrun,enable):
        deadline=time.monotonic()+90
        while time.monotonic()<deadline:
            try:
                s=json.loads(read(self.live/'status.json'));info=self.status()
                if s['run_id']!=oldrun and s.get('status')=='running' and recent(s) and s.get('capture_seconds',0)>=4 and s.get('script_sha256')==BASE_SHA and s.get('reference_sha256')==REF_SHA and s.get('capture_sha256')==CAPTURE_SHA and self.pid()==s.get('pid') and info.get('enabled') is enable:
                    if not enable or (info.get('state')=='running' and info.get('worker',{}).get('scored_blocks',0)>0):return info
            except (ValueError,OSError,KeyError,TypeError):pass
            time.sleep(1)
        raise RuntimeError('New capture / shadow heartbeat did not verify')
    def change(self,enable):
        old,p,s=self.check(enable);was_enabled=p['ProgramArguments'][1]==str(self.wrapper)
        if was_enabled==enable:return {'state':'unchanged','status':self.status()}
        if enable:
            # Never overwrite a different wrapper silently.
            if self.wrapper.exists() or self.wrapper.is_symlink():
                if sha(read(self.wrapper))!=self.wrapper_sha:raise ValueError('Unexpected existing wrapper')
            else:replace(self.wrapper,self.code)
        p['ProgramArguments'][1]=str(self.wrapper if enable else self.base);new=plistlib.dumps(p)
        backup=self.plist.with_name(self.plist.name+'.before-shadow-'+dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
        with backup.open('xb') as f:f.write(old);f.flush();os.fsync(f.fileno())
        os.chmod(backup,0o600)
        mode=self.plist.stat().st_mode&0o777
        try:
            self.unload()
            with self.idle_lock():replace(self.plist,new,mode)
            self.start();info=self.verify(s['run_id'],enable)
            return {'state':'complete','backup':backup.name,'status':info}
        except Exception as error:
            try:
                try:oldrun=json.loads(read(self.live/'status.json'))['run_id']
                except Exception:oldrun=s['run_id']
                self.unload()
                with self.idle_lock():replace(self.plist,old,mode)
                self.start();info=self.verify(oldrun,was_enabled)
            except Exception as rollback:raise RuntimeError('Change failed and rollback could not be verified: '+str(error)+'; '+str(rollback)) from rollback
            return {'state':'rolled_back','error':str(error)[:200],'status':info,'backup':backup.name}
