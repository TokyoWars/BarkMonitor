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
