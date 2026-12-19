"""RC12: bounded, locally approved BarkPrint transition including stopped-service recovery."""
import datetime as dt, hashlib, json, os, plistlib, re, shutil, subprocess, sys, tempfile, time
from pathlib import Path

LABEL='local.barkprint.live.v04'
BASE_SHA='610ee37caf53e665f7b2b10300b3fbc24a712c65535e40badc8eb8c38c4fc0bb'
MODEL_ID='0.5-dev1-20261216T222710Z'
MODEL_SHA='d90fb80faa02dd2321e9ca8d844de4d159679bcc23cda8094608b09abf4391b8'
REF_SHA='a5e4c29be35beee08247ec051439f18cb03f9c0330a5f9a0d1fa893cd4c1dfdc'
CAPTURE_SHA='fe4394fd4c499716e80ff07743a4cb96a088d22fe869fb4810dd9988e18dc988'
RUN_RE=re.compile(r'\d{8}T\d{6}Z-[0-9a-f]{8}\Z')
TERMINAL=('stopped_by_user','completed','failed')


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
        self.code=wrapper_code;self.wrapper_sha=wrapper_sha;self.actions=[]
    def status(self):
        try:
            s=json.loads(read(self.live/'status.json'));run=s['run_id']
            if not RUN_RE.fullmatch(run):raise ValueError('Unexpected run')
            p=plistlib.loads(read(self.plist));a=p.get('ProgramArguments',[])
            if p.get('Label')!=LABEL or len(a)!=3 or a[1] not in (str(self.base),str(self.wrapper)) or a[2]!='--run':raise ValueError('Unexpected LaunchAgent configuration')
            enabled=a[1]==str(self.wrapper);fresh=recent(s) and s.get('status')=='running';recoverable=s.get('status') in TERMINAL
            info={'enabled':enabled,'original_barkprint_fresh':fresh,'recovery_eligible':recoverable,'barkprint_status':s.get('status'),'state':('stopped' if recoverable else 'stale') if not fresh else ('off' if not enabled else 'waiting_or_unavailable'),'model_sha256':MODEL_SHA,'run_id':run}
            r=self.live/'runs'/run/'v05-shadow-status.json'
            if fresh and enabled and r.exists():
                w=json.loads(read(r,256*1024))
                if w.get('run_id')==run and w.get('pid')==s.get('pid') and w.get('model_sha256')==MODEL_SHA and w.get('mode')=='metadata_only_live_shadow':
                    info.update(worker=w,state=w['state'] if recent(w) else 'stale')
            return info
        except (ValueError,OSError,KeyError,TypeError,IndexError,plistlib.InvalidFileException) as e:return {'state':'unavailable','error':str(e)[:200]}
    def command(self,*args):return subprocess.run(['/bin/launchctl',*args],capture_output=True,text=True,timeout=30)
    def action(self,*args):
        try:
            r=self.command(*args);self.actions.append({'action':args[0],'target':args[-1],'exit':r.returncode,'detail':(r.stderr or r.stdout or '').strip()[:500]});return r
        except (OSError,subprocess.TimeoutExpired) as e:
            self.actions.append({'action':args[0],'target':args[-1],'detail':str(e)[:500]});raise
    def registered(self):
        r=self.command('print',self.target)
        if r.returncode==0:return True
        # Do not mistake failure to access the GUI domain for an unloaded job.
        d=self.command('print',self.domain)
        if d.returncode!=0:raise RuntimeError('Cannot inspect BarkPrint GUI domain: '+(d.stderr or '')[:300])
        msg=(r.stderr+' '+r.stdout).lower()
        if not any(x in msg for x in ('could not find service','service not found','no such process','could not find specified service')):raise RuntimeError('Cannot determine LaunchAgent registration: '+msg[:300])
        return False
    def pid(self):
        r=self.command('print',self.target);m=re.search(r'(?m)^\s*pid = (\d+)\s*$',r.stdout)
        return int(m[1]) if r.returncode==0 and m else None
    def wait_unloaded(self,seconds):
        deadline=time.monotonic()+seconds
        while True:
            if not self.registered():return True
            if time.monotonic()>=deadline:return False
            time.sleep(.5)
    def unload(self):
        if not self.registered():return
        # macOS may acknowledge bootout before the recorder exits and flushes its files.
        for args in [('bootout',self.target),('bootout',self.domain,str(self.plist))]:
            try:self.action(*args)
            except (OSError,subprocess.TimeoutExpired):pass
            if self.wait_unloaded(30):return
        raise RuntimeError('BarkPrint LaunchAgent still registered after both bounded unload attempts: '+json.dumps(self.actions[-2:])[:1200])
    def idle_lock(self):
        import fcntl
        path=self.live/'service.lock';deadline=time.monotonic()+30
        while time.monotonic()<deadline:
            fd=os.open(path,os.O_RDWR|os.O_NOFOLLOW)
            try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB);return os.fdopen(fd,'r+')
            except BlockingIOError:os.close(fd);time.sleep(.5)
        raise RuntimeError('BarkPrint service lock remains busy; no duplicate recorder started')
    def start(self):
        if not self.registered():
            r=self.action('bootstrap',self.domain,str(self.plist))
            if r.returncode!=0 and not self.registered():raise RuntimeError('BarkPrint bootstrap failed: '+r.stderr[:500])
        if self.pid() is None:
            # Never use kickstart -k; do not kill an already running recorder.
            r=self.action('kickstart',self.target)
            if r.returncode!=0 and self.pid() is None:raise RuntimeError('BarkPrint kickstart failed: '+r.stderr[:500])
    def check(self,enable):
        if sys.platform!='darwin' or os.getuid()==0:raise ValueError('Local logged-in Mac required')
        hold=json.loads(read(self.home/'BarkMonitor'/'retention-v05.json'))
        if hold.get('hold') is not True or hold.get('enabled') is not False:raise ValueError('Evidence hold / disabled cleanup required')
        if sha(read(self.base))!=BASE_SHA:raise ValueError('v0.4 source mismatch')
        old=read(self.plist);p=plistlib.loads(old);a=p.get('ProgramArguments')
        if p.get('Label')!=LABEL or p.get('Program') is not None or not isinstance(a,list) or len(a)!=3 or a[1] not in (str(self.base),str(self.wrapper)) or a[2]!='--run' or not Path(a[0]).is_file():raise ValueError('Unexpected LaunchAgent arguments')
        s=json.loads(read(self.live/'status.json'));cfg=json.loads(read(self.live/'config.json'))
        if not RUN_RE.fullmatch(s.get('run_id','')):raise ValueError('Unexpected BarkPrint run')
        pid=self.pid();fresh=recent(s) and s.get('status')=='running' and pid==s.get('pid') and pid is not None
        stopped=s.get('status') in TERMINAL and (pid is None or pid==s.get('pid'))
        if not (fresh or stopped):raise ValueError('Unknown BarkPrint process state; no transition attempted')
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
                s=json.loads(read(self.live/'status.json'));info=self.status();pid=self.pid()
                if s['run_id']!=oldrun and s.get('status')=='running' and recent(s) and s.get('capture_seconds',0)>=4 and s.get('script_sha256')==BASE_SHA and s.get('reference_sha256')==REF_SHA and s.get('capture_sha256')==CAPTURE_SHA and pid is not None and pid==s.get('pid') and info.get('enabled') is enable:
                    if not enable or (info.get('state')=='running' and info.get('worker',{}).get('scored_blocks',0)>0):return info
            except (ValueError,OSError,KeyError,TypeError):pass
            time.sleep(1)
        raise RuntimeError('New capture / shadow heartbeat did not verify')
    def change(self,enable):
        old,p,s=self.check(enable);was_enabled=p['ProgramArguments'][1]==str(self.wrapper);info=self.status()
        if was_enabled==enable and info.get('original_barkprint_fresh') and (not enable or info.get('state')=='running'):
            return {'state':'unchanged','status':info}
        if enable:
            if self.wrapper.exists() or self.wrapper.is_symlink():
                if sha(read(self.wrapper))!=self.wrapper_sha:raise ValueError('Unexpected existing wrapper')
            else:replace(self.wrapper,self.code)
        # Always preserve the exact pre-transition plist; fallback is explicitly v0.4 only.
        p['ProgramArguments'][1]=str(self.base);baseline=old if not was_enabled else plistlib.dumps(p)
        p['ProgramArguments'][1]=str(self.wrapper if enable else self.base);new=plistlib.dumps(p)
        backup=self.plist.with_name(self.plist.name+'.before-shadow-'+dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
        with backup.open('xb') as f:f.write(old);f.flush();os.fsync(f.fileno())
        os.chmod(backup,0o600);mode=self.plist.stat().st_mode&0o777
        try:
            self.unload()
            with self.idle_lock():replace(self.plist,new,mode)
            self.start();info=self.verify(s['run_id'],enable)
            return {'state':'complete','backup':backup.name,'status':info,'actions':self.actions}
        except Exception as error:
            try:
                # If the known baseline plist was never changed, try starting that exact
                # registered job directly instead of repeating the failed unload.
                if read(self.plist)!=baseline:
                    self.unload()
                    with self.idle_lock():replace(self.plist,baseline,mode)
                if not self.registered():
                    with self.idle_lock():pass
                self.start();info=self.verify('',False)
            except Exception as rollback:raise RuntimeError('Change failed; baseline recovery unverified: '+str(error)[:500]+'; '+str(rollback)[:500]+'; commands '+json.dumps(self.actions[-4:])[:1200]) from rollback
            return {'state':'rolled_back','error':str(error)[:500],'status':info,'backup':backup.name,'actions':self.actions}

LEGACY_WRAPPER_SHA = "9c9bd922278755632c7201fa6654c4eb2f874529438472a830afdb635165d64c"
"""RC14 extension for the exact RC12 controller; local browser approval only.
Use a new wrapper path and preserve the running metadata-only wrapper as fallback.
"""
LegacyShadowControl = ShadowControl

class ShadowControl(LegacyShadowControl):
    def __init__(self,home,wrapper_code,wrapper_sha):
        super().__init__(home,wrapper_code,wrapper_sha)
        self.legacy=self.wrapper;self.wrapper=self.live/'barkprint-v05-audio.py'

    def mode_for(self,path):
        return 'audio_linked_live_shadow' if path==str(self.wrapper) else 'metadata_only_live_shadow' if path==str(self.legacy) else None

    def status(self):
        try:
            s=json.loads(read(self.live/'status.json'));run=s['run_id']
            if not RUN_RE.fullmatch(run):raise ValueError('Unexpected run')
            p=plistlib.loads(read(self.plist));a=p.get('ProgramArguments',[])
            if p.get('Label')!=LABEL or len(a)!=3 or a[1] not in (str(self.base),str(self.legacy),str(self.wrapper)) or a[2]!='--run':raise ValueError('Unexpected LaunchAgent configuration')
            expected=self.mode_for(a[1]);enabled=expected is not None;fresh=recent(s) and s.get('status')=='running';recoverable=s.get('status') in TERMINAL
            info={'enabled':enabled,'audio_enabled':a[1]==str(self.wrapper),'original_barkprint_fresh':fresh,'recovery_eligible':recoverable,'barkprint_status':s.get('status'),'state':('stopped' if recoverable else 'stale') if not fresh else ('off' if not enabled else 'waiting_or_unavailable'),'model_sha256':MODEL_SHA,'run_id':run}
            if fresh and enabled:
                w=json.loads(read(self.live/'runs'/run/'v05-shadow-status.json',256*1024))
                if w.get('run_id')==run and w.get('pid')==s.get('pid') and w.get('model_sha256')==MODEL_SHA and w.get('reference_sha256')==REF_SHA and w.get('mode')==expected and w.get('suppression') is False:
                    info.update(worker=w,state=w['state'] if recent(w) else 'stale')
            return info
        except (ValueError,OSError,KeyError,TypeError,IndexError,plistlib.InvalidFileException) as e:return {'state':'unavailable','error':str(e)[:200]}

    def check(self,enable):
        # Reuse the complete RC12 preflight unchanged, including hold, disk,
        # capture and model fingerprints; accept only the known existing paths.
        old=read(self.plist);p=plistlib.loads(old);a=p.get('ProgramArguments',[])
        if len(a)!=3:raise ValueError('Unexpected LaunchAgent arguments')
        path=a[1]
        if path==str(self.legacy):
            if sha(read(self.legacy))!=LEGACY_WRAPPER_SHA:raise ValueError('Legacy wrapper checksum mismatch')
            self.wrapper=self.legacy
            try:result=super().check(enable)
            finally:self.wrapper=self.live/'barkprint-v05-audio.py'
        else:
            if path==str(self.wrapper) and sha(read(self.wrapper))!=self.wrapper_sha:raise ValueError('Audio wrapper checksum mismatch')
            result=super().check(enable)
        if result[0]!=old:raise ValueError('LaunchAgent changed during preflight')
        return result

    def verify_path(self,oldrun,path):
        expected=self.mode_for(path);deadline=time.monotonic()+90
        while time.monotonic()<deadline:
            try:
                s=json.loads(read(self.live/'status.json'));info=self.status();pid=self.pid();p=plistlib.loads(read(self.plist))
                if p['ProgramArguments'][1]==path and s['run_id']!=oldrun and s.get('status')=='running' and recent(s) and s.get('capture_seconds',0)>=4 and s.get('script_sha256')==BASE_SHA and s.get('reference_sha256')==REF_SHA and s.get('capture_sha256')==CAPTURE_SHA and pid is not None and pid==s.get('pid'):
                    w=info.get('worker',{})
                    if expected is None or (info.get('state')=='running' and w.get('mode')==expected and w.get('scored_blocks',0)>0 and w.get('errors')==0 and w.get('dropped_blocks')==0):return info
            except (ValueError,OSError,KeyError,TypeError):pass
            time.sleep(1)
        raise RuntimeError('New capture / expected shadow mode did not verify')

    def change(self,enable):
        if type(enable) is not bool:raise ValueError('Fixed local action required')
        old,p,s=self.check(enable);previous=p['ProgramArguments'][1];info=self.status()
        desired=str(self.wrapper if enable else self.base)
        if previous==desired and info.get('original_barkprint_fresh') and (not enable or info.get('state')=='running'):
            return {'state':'unchanged','status':info}
        if enable:
            if self.wrapper.exists() or self.wrapper.is_symlink():
                if sha(read(self.wrapper))!=self.wrapper_sha:raise ValueError('Unexpected existing audio wrapper')
            else:replace(self.wrapper,self.code)
        # Always prefer restoring the previously verified working mode on failure.
        p['ProgramArguments'][1]=str(self.base);baseline=plistlib.dumps(p)
        p['ProgramArguments'][1]=desired;new=plistlib.dumps(p)
        fallback=[(old,previous)] if info.get('original_barkprint_fresh') and (previous==str(self.base) or info.get('state')=='running') else []
        if not fallback or fallback[0][1]!=str(self.base):fallback.append((baseline,str(self.base)))
        backup=self.plist.with_name(self.plist.name+'.before-audio-'+dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
        with backup.open('xb') as f:f.write(old);f.flush();os.fsync(f.fileno())
        os.chmod(backup,0o600);mode=self.plist.stat().st_mode&0o777
        if read(self.plist)!=old:raise ValueError('LaunchAgent changed before transition')
        try:
            self.unload()
            with self.idle_lock():replace(self.plist,new,mode)
            self.start();verified=self.verify_path(s['run_id'],desired)
            return {'state':'complete','backup':backup.name,'status':verified,'actions':self.actions}
        except Exception as error:
            failures=[]
            for restore,path in fallback:
                try:
                    if read(self.plist)!=restore:
                        self.unload()
                        with self.idle_lock():replace(self.plist,restore,mode)
                    if not self.registered():
                        with self.idle_lock():pass
                    self.start();verified=self.verify_path('',path)
                    return {'state':'rolled_back','error':str(error)[:500],'status':verified,'backup':backup.name,'actions':self.actions}
                except Exception as rollback:failures.append(str(rollback)[:500])
            raise RuntimeError('Audio transition failed; fallback unverified: '+str(error)[:500]+'; '+'; '.join(failures)+'; commands '+json.dumps(self.actions[-4:])[:1200]) from error
# RC18: fixed locally approved BarkPrint-only standalone transition.
RC17_CORE_SHA='345ad23ce55618b8f049e3a03f07463eab3789efae05c697a177817b3d565d56'
RC18_MODE='v05_independent_live'
RC18_VERSION='0.5-dev1-independent'
RC18_BACKUP_RE=re.compile(r'local\.barkprint\.live\.v04\.plist\.before-standalone-\d{8}T\d{12}Z\Z')
class StandaloneTransition(ShadowControl):
    def __init__(self,home,wrapper_code,wrapper_sha,live_code,live_sha):
        super().__init__(home,wrapper_code,wrapper_sha)
        self.live_code=live_code;self.live_sha=live_sha;self.independent=self.live/'barkprint-v05-standalone.py'
        self.dev=self.home/'BarkPrint-Development';self.journal=self.dev/'standalone-v05-transition.json';self.jobpath=self.dev/'browser-training.json'
    def record(self,d):
        replace(self.journal,json.dumps(d,allow_nan=False).encode())
    def progress(self,message):
        replace(self.jobpath,json.dumps({'state':'running','operation':'standalone_cutover','message':message,'updated':dt.datetime.now(dt.timezone.utc).isoformat()},allow_nan=False).encode())
    def local_health(self):
        # Read-only fixed diagnostic subprocess. Never call any control tools.
        server=self.home/'BarkMonitor-App'/'barkmonitor-plugin'/'server.py'
        read(server)
        msg={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'get_system_health','arguments':{}}}
        p=subprocess.run([sys.executable,'-B',str(server)],input=(json.dumps(msg)+'\n').encode(),capture_output=True,timeout=30)
        if p.returncode or len(p.stdout)>1024*1024:raise ValueError('Local diagnostic health probe failed')
        response=json.loads(p.stdout);r=response['result']
        if r.get('isError'):raise ValueError('Local diagnostic health probe returned error')
        return json.loads(r['content'][0]['text'])
    def apple(self,h=None):
        h=h or self.local_health();l=h.get('live',{});c=h.get('settings',{});r=h.get('retention',{})
        if h.get('recent_status') is not True or not h.get('latest_session') or l.get('micState')!='signal_present' or l.get('suppressed')!=0 or r.get('hold') is not True or r.get('enabled') is not False:raise ValueError('Apple recorder or evidence protection not healthy')
        return {'session':h['latest_session'],'version':l.get('recorderVersion'),'threshold':c.get('threshold'),'gap':c.get('gap'),'debug':c.get('debug')}
    def preflight(self):
        old,p,s=self.check(True)
        if p['ProgramArguments'][1]!=str(self.wrapper) or self.status().get('state')!='running':raise ValueError('Verified audio-linked v0.4/v0.5 baseline required')
        if p.get('KeepAlive') is not True or p.get('RunAtLoad') is not True:raise ValueError('Unexpected LaunchAgent supervision')
        if not json.loads(read(self.live/'config.json')).get('audit') is True:raise ValueError('Independent periodic audits must be enabled')
        pre=json.loads(read(self.dev/'standalone-v05-preflight.json',128*1024))
        if pre.get('state')!='passed' or pre.get('source_sha256')!=RC17_CORE_SHA or pre.get('model_sha256')!=MODEL_SHA or sha(read(self.dev/('standalone-v05-'+RC17_CORE_SHA[:16]+'.py')))!=RC17_CORE_SHA:raise ValueError('RC17 standalone preflight or staged core not verified')
        if sha(self.live_code)!=self.live_sha:raise ValueError('Standalone live source fingerprint mismatch')
        compile(self.live_code,'standalone_live.py','exec')
        # Run the same approved model and capture-helper checks in the exact science interpreter.
        pcheck=subprocess.run(['/usr/bin/nice','-n','10',p['ProgramArguments'][0],'-B','-','--preflight'],input=self.live_code,capture_output=True,timeout=180)
        if pcheck.returncode or len(pcheck.stdout)>128*1024:raise ValueError('Live-source offline preflight failed: '+pcheck.stderr.decode(errors='replace')[-200:])
        r=json.loads(pcheck.stdout)
        if r.get('state')!='passed' or r.get('model_sha256')!=MODEL_SHA or r.get('checks',{}).get('no_live_capture') is not True:raise ValueError('Live-source offline preflight not verified')
        h=self.local_health();a=self.apple(h);w=h.get('barkprint',{}).get('v05_shadow',{})
        if w.get('diagnostics_adapter')!='rc18' or not w.get('fresh_running_report'):raise ValueError('Install RC18 read-only diagnostics before cutover')
        if read(self.plist)!=old:raise ValueError('LaunchAgent changed during preflight')
        return old,p,s,a,r
    def confirm_audit(self,run):
        import io,wave
        root=self.live/'runs'/run
        raw=read(root/'audits.jsonl',4*1024**2)
        rows=[json.loads(x) for x in raw.splitlines() if x.strip()]
        if not rows:raise ValueError('Audit not saved yet')
        r=rows[-1];rel=r.get('audio')
        if not isinstance(rel,str) or not re.fullmatch(r'audio/\d{4}-\d{2}-\d{2}/audit-\d+-\d+\.wav',rel):raise ValueError('Independent audit unavailable')
        path=root/rel
        if any(x.is_symlink() for x in (root,root/'audio',path.parent,path)):raise ValueError('Unsafe audit path')
        b=read(path,2*1024**2)
        if sha(b)!=r['sha256']:raise ValueError('Audit original PCM hash mismatch')
        with wave.open(io.BytesIO(b),'rb') as w:
            if (w.getnchannels(),w.getsampwidth(),w.getframerate(),w.getnframes(),w.getcomptype())!=(1,2,48000,480000,'NONE') or len(w.readframes(480000))!=960000:raise ValueError('Audit PCM format/duration mismatch')
        return {'sha256':r['sha256'],'frames':480000,'verified':True}
    def verify_independent(self,oldrun,apple,timeout=390):
        deadline=time.monotonic()+timeout;start=time.monotonic();run=None;last_capture=-1;last_scored=-1;last_progress=start;last_apple=0
        while time.monotonic()<deadline:
            now=time.monotonic()
            try:s=json.loads(read(self.live/'status.json'))
            except (OSError,ValueError):time.sleep(1);continue
            if s.get('run_id')==oldrun or s.get('mode')!=RC18_MODE:
                if now-start>50:raise ValueError('Standalone did not start')
                time.sleep(1);continue
            if not RUN_RE.fullmatch(s.get('run_id','')):raise ValueError('Unexpected new run id')
            if run is None:run=s['run_id']
            if s['run_id']!=run:raise ValueError('Standalone restarted during pilot')
            if s.get('status')=='failed':raise ValueError('Standalone reported failed: '+str(s.get('error','')))
            if s.get('status')=='starting':time.sleep(1);continue
            if s.get('script_sha256')!=self.live_sha or s.get('capture_sha256')!=CAPTURE_SHA or s.get('model_sha256')!=MODEL_SHA or s.get('v04_evaluated') is not False or s.get('suppression') is not False:raise ValueError('Standalone provenance mismatch')
            w=json.loads(read(self.live/'runs'/run/'v05-shadow-status.json'))
            if s.get('pid')!=self.pid() or w.get('pid')!=s.get('pid') or w.get('run_id')!=run or w.get('model_sha256')!=MODEL_SHA or w.get('mode')!=RC18_MODE or w.get('v04_evaluated') is not False:raise ValueError('Standalone process provenance mismatch')
            if any(s.get(k,0) for k in ('sample_discontinuities','invalid_sample_timestamps','clock_discontinuities','audit_audio_missing','audit_errors','candidate_audio_missing_windows')) or any(w.get(k,0) for k in ('dropped_blocks','errors','audit_errors','audit_audio_missing','shadow_audio_missing')):raise ValueError('Standalone pilot reported capture, scoring or audio loss')
            if not recent(s) or not recent(w):raise ValueError('Standalone heartbeat stale')
            c=s.get('capture_seconds',0);scored=w.get('scored_blocks',0)
            if c>last_capture and scored>last_scored:last_capture=c;last_scored=scored;last_progress=now
            if now-last_progress>25:raise ValueError('Standalone capture/scoring stopped advancing')
            if now-last_apple>=15:
                if self.apple()!=apple:raise ValueError('Apple session or settings changed during pilot')
                last_apple=now
                self.progress('Standalone capture verified for '+str(round(c))+' seconds; waiting for complete independent 5-minute audit before committing.')
            if c>=300 and s.get('audit_files',0)>0 and w.get('state')=='running' and scored>=149 and w.get('pending_blocks',999)<=4:
                a=self.confirm_audit(run)
                h=self.local_health()
                if self.apple(h)!=apple or not h.get('barkprint',{}).get('v05_shadow',{}).get('fresh_running_report'):raise ValueError('Final Apple or standalone remote health preflight failed')
                return {'run_id':run,'capture_seconds':c,'scored_blocks':scored,'audit':a,'apple':apple,'mode':RC18_MODE,'v04_evaluated':False}
            time.sleep(1)
        raise ValueError('Five-minute independent-audit pilot timed out')
    def restore(self,old,backup_sha,oldrun=''):
        if sha(old)!=backup_sha:raise ValueError('Rollback plist hash mismatch')
        p=plistlib.loads(old)
        if p.get('Label')!=LABEL or p.get('ProgramArguments',[None,None])[1]!=str(self.wrapper) or sha(read(self.wrapper))!=self.wrapper_sha:raise ValueError('Rollback target mismatch')
        actual=read(self.plist)
        journal=json.loads(read(self.journal,256*1024))
        if sha(actual) not in (backup_sha,journal.get('new_plist_sha256')):raise ValueError('Unexpected LaunchAgent modification; no overwrite attempted')
        if actual!=old:
            self.unload()
            with self.idle_lock():replace(self.plist,old,self.plist.stat().st_mode&0o777)
        if not self.registered():
            with self.idle_lock():pass
        self.start();return self.verify_path(oldrun,str(self.wrapper))
    def cutover(self):
        old,p,s,apple,pre=self.preflight()
        if self.independent.exists() or self.independent.is_symlink():
            if sha(read(self.independent))!=self.live_sha:raise ValueError('Unknown existing standalone runtime')
        else:replace(self.independent,self.live_code)
        if sha(read(self.independent))!=self.live_sha:raise ValueError('Standalone runtime readback failed')
        p['ProgramArguments'][1]=str(self.independent);new=plistlib.dumps(p)
        stamp=dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ');backup=self.plist.with_name(self.plist.name+'.before-standalone-'+stamp)
        with backup.open('xb') as f:f.write(old);f.flush();os.fsync(f.fileno())
        mode=self.plist.stat().st_mode&0o777
        journal={'state':'prepared','backup':backup.name,'backup_sha256':sha(old),'new_plist_sha256':sha(new),'previous_run':s['run_id'],'live_sha256':self.live_sha,'apple_before':apple,'started':dt.datetime.now(dt.timezone.utc).isoformat()}
        self.record(journal)
        if read(self.plist)!=old:raise ValueError('LaunchAgent changed before cutover')
        try:
            self.unload()
            with self.idle_lock():replace(self.plist,new,mode)
            journal['state']='pilot';self.record(journal)
            self.start();result=self.verify_independent(s['run_id'],apple)
            if read(self.plist)!=new:raise ValueError('LaunchAgent changed during pilot')
            journal.update(state='complete',result=result,finished=dt.datetime.now(dt.timezone.utc).isoformat());self.record(journal)
            return journal
        except Exception as e:
            journal.update(state='rolling_back',error=str(e)[:500])
            # Do not let a failed progress journal write prevent recovery.
            try:self.record(journal)
            except OSError:pass
            try:info=self.restore(old,sha(old))
            except Exception as r:
                journal.update(state='rollback_unverified',rollback_error=str(r)[:500])
                try:self.record(journal)
                except OSError:pass
                raise RuntimeError('Cutover failed; rollback not verified: '+str(r)[:500]) from e
            journal.update(state='rolled_back',rollback=info,finished=dt.datetime.now(dt.timezone.utc).isoformat())
            try:self.record(journal)
            except OSError:journal['journal_write_failed']=True
            return journal
    def rollback(self):
        journal=json.loads(read(self.journal,256*1024));name=journal.get('backup','')
        if not RC18_BACKUP_RE.fullmatch(name):raise ValueError('Invalid rollback backup identity')
        old=read(self.plist.with_name(name));actual=read(self.plist)
        if sha(old)!=journal.get('backup_sha256') or sha(actual) not in (journal.get('new_plist_sha256'),journal.get('backup_sha256')):raise ValueError('Unexpected rollback configuration')
        info=self.restore(old,journal['backup_sha256'])
        journal.update(state='rolled_back',rollback=info,finished=dt.datetime.now(dt.timezone.utc).isoformat());self.record(journal);return journal
