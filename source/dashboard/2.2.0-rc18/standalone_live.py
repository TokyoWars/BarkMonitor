#!/usr/bin/env python3
"""BarkPrint v0.5 offline standalone preparation. No device opening or service activation.
Offline engine only; unverified clips are separate from baseline evidence. No live activation
without a separately approved, verified local LaunchAgent transaction.
"""
import argparse, datetime as dt, hashlib, importlib.util, io, json, math, os
from pathlib import Path
import queue, re, shutil, sys, tempfile, threading, time, zipfile

BASE_SHA = '610ee37caf53e665f7b2b10300b3fbc24a712c65535e40badc8eb8c38c4fc0bb'
MODEL_ID = '0.5-dev1-20261216T222710Z'
MODEL_SHA = 'd90fb80faa02dd2321e9ca8d844de4d159679bcc23cda8094608b09abf4391b8'
REF_SHA = 'a5e4c29be35beee08247ec051439f18cb03f9c0330a5f9a0d1fa893cd4c1dfdc'
SR = 48000
BLOCK = 2 * SR
WINDOW = SR // 2
HOP = SR // 4
MARGIN = .15
MAX_LOG = 32 * 1024**2
MIN_FREE = 20 * 1024**3
RUN_RE = re.compile(r'\d{8}T\d{6}Z-[0-9a-f]{8}\Z')

def digest(b): return hashlib.sha256(b).hexdigest()
def utc(t=None): return dt.datetime.fromtimestamp(time.time() if t is None else t, dt.timezone.utc).isoformat()

def read_safe(path, limit):
    path = Path(path)
    if any(p.is_symlink() for p in (path, path.parent)) or not path.is_file():
        raise ValueError('Missing or unsafe file: ' + path.name)
    with path.open('rb') as f: data = f.read(limit+1)
    if len(data)>limit: raise ValueError('File exceeds size limit')
    return data

def atomic(path, data):
    fd, tmp = tempfile.mkstemp(prefix='.shadow-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as f:
            json.dump(data, f, allow_nan=False); f.flush(); os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)

def load_model(home, expected=MODEL_SHA):
    import numpy as np
    p = home/'BarkPrint-Development'/MODEL_ID
    raw = read_safe(p/'prototype.npz', 32*1024**2)
    if digest(raw)!=expected: raise ValueError('Frozen model checksum mismatch')
    # Limit expanded arrays before NumPy reads them. Do not allow pickle.
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        if len(z.infolist())>1000 or sum(i.file_size for i in z.infolist())>64*1024**2:
            raise ValueError('Model archive exceeds bounds')
    with np.load(io.BytesIO(raw), allow_pickle=False) as z:
        mu, sd = z['mu'], z['sd']
        if mu.shape!=(64,) or sd.shape!=(64,) or not np.isfinite(mu).all() or not np.isfinite(sd).all() or np.any(sd<=0):
            raise ValueError('Invalid normalization')
        banks={k:[] for k in ('T','N','O')}
        for k in z.files:
            if k in ('mu','sd'): continue
            if not re.fullmatch(r'[TNO]_\d+', k): raise ValueError('Unknown model member')
            a=z[k]
            if a.ndim!=2 or a.shape[1]!=64 or not 1<=len(a)<=96 or not np.isfinite(a).all(): raise ValueError('Invalid reference group')
            banks[k[0]].append(a)
        if min(len(banks['T']),len(banks['N']))<3 or 0<len(banks['O'])<3: raise ValueError('Insufficient reference groups')
        return mu,sd,{k:v for k,v in banks.items() if v}

def predict(raw, extract, model):
    """Same <=2s preceding context, 0.5s window and 0.25s hop as frozen trainer."""
    import numpy as np
    from scipy import signal
    from scipy.spatial.distance import cdist
    if len(raw)!=2*BLOCK: raise ValueError('Expected four seconds of continuous PCM')
    f, _, t = extract(signal.resample_poly(raw.astype(np.float32)/32768,1,3))
    take=(t+.5>2+1e-7)&(t+.5<=4+1e-7)
    f,t=f[take],t[take]
    if not len(f): return []
    mu,sd,banks=model; x=np.clip((f-mu)/sd,-8,8); distances={}
    for k, groups in banks.items():
        v=np.stack([cdist(x,a).min(axis=1) for a in groups],axis=1)
        distances[k]=np.partition(v,2,axis=1)[:,:3].mean(axis=1)
    n=distances['N']; bark=np.minimum(distances['T'],distances['O']) if 'O' in distances else distances['T']
    margin=(n-bark)/(n+bark+1e-9)
    return [(int(round(float(a)*SR)),float(v)) for a,v in zip(t,margin)]

"""Stage 2: exclusive, bounded, original-PCM clips for v0.5-only strong windows."""
import datetime as dt
import hashlib
import io
import math
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import wave

SA_RATE = 48000
SA_FRAMES = 4*SA_RATE
SA_BUDGET = 1024**3
SA_RESERVE = 20*1024**3
SA_RUN = re.compile(r'\d{8}T\d{6}Z-[0-9a-f]{8}\Z')
SA_NAME = re.compile(r'shadow-\d+-\d+\.wav\Z')


def sa_dir(parent, name):
    try:os.mkdir(name,mode=0o700,dir_fd=parent)
    except FileExistsError:pass
    return os.open(name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=parent)


def sa_usage(runs,day):
    # Use current UTC write day, not potentially discontinuous sample clock.
    used=0
    for r in runs.iterdir():
        if not SA_RUN.fullmatch(r.name):continue
        if r.is_symlink():raise ValueError('Symlink run')
        d=r/'shadow-audio'/day
        if (r/'shadow-audio').is_symlink() or d.is_symlink():raise ValueError('Symlink shadow audio directory')
        if not d.exists():continue
        for p in d.iterdir():
            # Interrupted temporary writes count toward the budget too.
            s=p.lstat()
            if not stat.S_ISREG(s.st_mode):raise ValueError('Unsafe shadow audio entry')
            used+=s.st_size
    return used


class ShadowAudio:
    def __init__(self,run,budget=SA_BUDGET,reserve=SA_RESERVE,free=None,clock=None):
        self.run=Path(run);self.budget=budget;self.reserve=reserve;self.free=free or (lambda:shutil.disk_usage(self.run).free);self.clock=clock or (lambda:dt.datetime.now(dt.timezone.utc));self.day=None;self.used=0
        self.saved=0;self.missing=0;self.bytes=0
    def save(self,pcm,segment,end,anchor):
        """Called only on the existing bounded shadow worker, never on capture thread."""
        try:
            if not SA_RUN.fullmatch(self.run.name) or self.run.parent.name!='runs' or self.run.is_symlink() or self.run.parent.is_symlink():raise ValueError('Unsafe run path')
            if type(segment) is not int or segment<0 or type(end) is not int or end<SA_FRAMES or end%96000 or not math.isfinite(anchor) or len(pcm)!=2*SA_FRAMES:raise ValueError('Invalid PCM coverage')
            t=self.clock()
            if t.tzinfo is None:raise ValueError('UTC clock required')
            day=t.astimezone(dt.timezone.utc).date().isoformat()
            if day!=self.day:
                self.used=sa_usage(self.run.parent,day);self.day=day
            buf=io.BytesIO()
            with wave.open(buf,'wb') as w:
                w.setnchannels(1);w.setsampwidth(2);w.setframerate(SA_RATE);w.writeframes(pcm)
            data=buf.getvalue()
            if self.used+len(data)>self.budget:raise ValueError('shadow_audio_daily_budget')
            if self.free()-len(data)<self.reserve:raise ValueError('shadow_audio_free_space_reserve')
            filename=f'shadow-{segment}-{end}.wav'
            root=os.open(self.run,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
            try:
                ad=sa_dir(root,'shadow-audio')
                try:
                    dd=sa_dir(ad,day)
                    try:
                        # Exclusive create: no existing evidence can be overwritten.
                        fd=os.open(filename,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=dd)
                        self.used+=len(data) # conservative reservation even on partial write
                        with os.fdopen(fd,'wb') as f:f.write(data);f.flush();os.fsync(f.fileno())
                        # A link is emitted only after the complete file is durable.
                        os.fsync(dd)
                    finally:os.close(dd)
                finally:os.close(ad)
            finally:os.close(root)
            self.saved+=1;self.bytes+=len(data)
            return {'path':f'shadow-audio/{day}/{filename}','sha256':hashlib.sha256(data).hexdigest(),'start':anchor+(end-SA_FRAMES)/SA_RATE,'end':anchor+end/SA_RATE,'bytes':len(data),'frames':SA_FRAMES}
        except (OSError,ValueError,TypeError,OverflowError) as exc:
            self.missing+=1
            return {'error':str(exc)[:200]}



import numpy as np
from scipy import signal
RATE=16000
FEATURE_WINDOW=.5
FEATURE_HOP=.25
DIM=64
def extract(x, min_start=0):
    # Preserve original spectral features; append noise-relative and harmonic features.
    if len(x)<RATE*FEATURE_WINDOW: return np.empty((0,DIM)),np.empty(0),np.empty(0)
    sos=signal.butter(4,[180,5000],btype='bandpass',fs=RATE,output='sos')
    y=signal.sosfilt(sos,x).astype(np.float32)
    f,t,z=signal.stft(y,fs=RATE,nperseg=512,noverlap=384,boundary=None,padded=False)
    p=np.abs(z)**2
    edges=np.geomspace(180,5100,13)
    bands=np.stack([p[(f>=a)&(f<b)].sum(axis=0) for a,b in zip(edges[:-1],edges[1:])],axis=1)
    energy=bands.sum(axis=1)
    shape=np.maximum(10*np.log10(np.maximum(bands,1e-16)/np.maximum(energy[:,None],1e-16)),-65)
    # Per-clip noise estimate; not suitable as-is for live streaming.
    noise=np.quantile(p,.2,axis=1)[:,None]
    clean=np.maximum(p-noise,0)
    cb=np.stack([clean[(f>=a)&(f<b)].sum(axis=0) for a,b in zip(edges[:-1],edges[1:])],axis=1)
    rel=np.maximum(10*np.log10(np.maximum(cb,1e-16)/np.maximum(cb.sum(axis=1,keepdims=True),1e-16)),-65)
    # Autocorrelation peak in a plausible vocal periodicity range, not a dog identity test.
    ac=np.fft.irfft(clean,n=512,axis=0)
    ac=ac/np.maximum(ac[0:1],1e-16)
    lo,hi=18,107
    peak=np.argmax(ac[lo:hi],axis=0)+lo
    strength=np.clip(ac[peak,np.arange(len(t))],0,1)
    pitch=RATE/peak
    features=[];levels=[];starts=[]
    for k in range(int(round(min_start*RATE)),len(y)-int(RATE*FEATURE_WINDOW)+1,int(RATE*FEATURE_HOP)):
        a=k/RATE;b=a+FEATURE_WINDOW
        i=np.searchsorted(t,a);j=np.searchsorted(t,b)
        if j-i<10:continue
        ss=shape[i:j];e=10*np.log10(np.maximum(energy[i:j],1e-16))
        env=np.array([v.mean() for v in np.array_split(e,4)]);env-=env.mean()
        h=strength[i:j]; pp=pitch[i:j]; voiced=pp[h>.25]
        pv=np.log2(voiced) if len(voiced) else np.array([0.])
        r=rel[i:j]; loud=e>=np.quantile(e,.6)
        extra=np.r_[r[loud].mean(0), h.mean(),h.std(),np.quantile(h,.8),np.mean(h>.25),pv.mean(),pv.std(),np.ptp(e),np.mean(np.maximum(np.diff(e),0)),np.mean(np.maximum(-np.diff(e),0)),np.mean(e>np.max(e)-6),np.argmax(e)/len(e),np.mean(np.abs(np.diff(e)))]
        v=np.r_[ss.mean(0),ss.std(0),np.mean(np.abs(np.diff(ss,axis=0)),axis=0),env,extra]
        features.append(v);levels.append(float(np.quantile(e,.8)));starts.append(a)
    return np.asarray(features,dtype=np.float32).reshape(-1,DIM),np.asarray(levels),np.asarray(starts)


# RC17. Independent v0.5 PCM ingest and scoring core; offline only in this release.
# No microphone or LaunchAgent operation is implemented in this entry point.
import struct
import collections

class PacketDecoder:
    def __init__(self):self.buf=bytearray()
    def feed(self,data):
        if not isinstance(data,(bytes,bytearray)) or len(data)>65536:raise ValueError('Invalid packet read')
        self.buf.extend(data)
        out=[]
        while len(self.buf)>=20:
            n,pos,receipt=struct.unpack_from('<Idd',self.buf)
            if not 0<n<=24000 or n%2:raise ValueError('Invalid capture packet')
            if len(self.buf)<20+n:break
            packet=np.frombuffer(bytes(self.buf[20:20+n]),dtype='<i2')
            del self.buf[:20+n];out.append((packet,pos,receipt))
        if len(self.buf)>24020:raise ValueError('Unbounded capture decoder')
        return out
    def finish(self):
        if self.buf:raise ValueError('Incomplete capture packet')

class Stream:
    """Pure single-stream PCM accounting; no v0.4 inference or import."""
    def __init__(self,submit,audit,audit_every=300*SR):
        self.submit=submit;self.audit=audit;self.audit_every=audit_every;self.segment=0
        self.count=collections.Counter();self.count.update(dict(capture_frames=0,discarded_frames=0,warmup_frames=0,sample_discontinuities=0,invalid_sample_timestamps=0,clock_discontinuities=0,scoring_submissions=0,scoring_dropped=0,scoring_errors=0,audit_attempts=0,audit_missing=0,audit_errors=0))
        self.pending=np.empty(0,dtype=np.int16);self.history=np.empty(0,dtype=np.int16)
        self.anchor=None;self.expected=None;self.end=0;self.next_audit=audit_every
    def reset(self):
        self.count['discarded_frames']+=len(self.pending)
        self.pending=np.empty(0,dtype=np.int16);self.history=np.empty(0,dtype=np.int16)
        self.anchor=None;self.expected=None;self.end=0;self.segment+=1;self.next_audit=self.audit_every
    def accept(self,raw,pos,receipt):
        if raw.dtype!=np.dtype('<i2') or raw.ndim!=1 or not 0<len(raw)<=12000:raise ValueError('Invalid PCM')
        if not math.isfinite(pos) or pos<0 or not math.isfinite(receipt):
            self.count['invalid_sample_timestamps']+=1;self.count['discarded_frames']+=len(raw);self.reset();return
        if self.expected is not None and abs(pos-self.expected)>1:
            self.count['sample_discontinuities']+=1;self.reset()
        if self.anchor is not None and abs(receipt-(self.anchor+(self.end+len(self.pending)+len(raw))/SR))>2:
            self.count['clock_discontinuities']+=1;self.reset()
        if self.anchor is None:self.anchor=receipt-len(raw)/SR
        self.expected=pos+len(raw);self.count['capture_frames']+=len(raw)
        self.pending=np.concatenate((self.pending,raw))
        while len(self.pending)>=BLOCK:
            block=self.pending[:BLOCK];self.pending=self.pending[BLOCK:];self.end+=BLOCK
            self.history=np.concatenate((self.history,block))[-10*SR:]
            if self.end<2*BLOCK:self.count['warmup_frames']+=BLOCK
            else:
                self.count['scoring_submissions']+=1
                try:accepted=self.submit(self.history[-2*BLOCK:].copy(),self.segment,self.end,self.anchor)
                except Exception:self.count['scoring_errors']+=1;accepted=False
                if not accepted:self.count['scoring_dropped']+=1
            # Not detector-triggered and never skipped on a dropped scoring queue.
            if self.end>=self.next_audit:
                self.count['audit_attempts']+=1
                try:saved=self.audit(self.history.copy(),self.segment,self.end,self.anchor)
                except Exception:self.count['audit_errors']+=1;saved=False
                if not saved:self.count['audit_missing']+=1
                self.next_audit+=self.audit_every

def audit_save(base,run,pcm,segment,end,anchor,free=None,budget=10*1024**3,clock=None):
    """Exclusive original-PCM audit; reserve 20 GiB, shared historical daily audit/candidate budget."""
    try:
        if not SA_RUN.fullmatch(run.name) or run.parent!=base/'runs' or run.is_symlink() or run.parent.is_symlink():raise ValueError('Unsafe audit path')
        day=(clock or (lambda:dt.datetime.now(dt.timezone.utc)))().astimezone(dt.timezone.utc).date().isoformat()
        used=0
        for r in run.parent.iterdir():
            if not SA_RUN.fullmatch(r.name):continue
            if r.is_symlink() or (r/'audio').is_symlink() or (r/'audio'/day).is_symlink():raise ValueError('Unsafe historical audit path')
            folder=r/'audio'/day
            if not folder.exists():continue
            for p in folder.iterdir():
                st=p.lstat()
                if not stat.S_ISREG(st.st_mode):raise ValueError('Unsafe historical audio')
                used+=st.st_size
        if len(pcm)>10*SR or not len(pcm) or not math.isfinite(anchor):raise ValueError('Invalid audit coverage')
        data=io.BytesIO()
        with wave.open(data,'wb') as w:
            w.setnchannels(1);w.setsampwidth(2);w.setframerate(SR);w.writeframes(pcm.astype('<i2',copy=False).tobytes())
        b=data.getvalue()
        if used+len(b)>budget:raise ValueError('audit_daily_budget')
        if (free or (lambda:shutil.disk_usage(base).free))()-len(b)<SA_RESERVE:raise ValueError('audit_free_space_reserve')
        name=f'audit-{segment:05d}-{end-len(pcm):016d}.wav'
        root=os.open(run,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            ad=sa_dir(root,'audio')
            try:
                dd=sa_dir(ad,day)
                try:
                    fd=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=dd)
                    with os.fdopen(fd,'wb') as f:f.write(b);f.flush();os.fsync(f.fileno())
                    os.fsync(dd)
                finally:os.close(dd)
            finally:os.close(ad)
        finally:os.close(root)
        return {'audio':f'audio/{day}/{name}','sha256':digest(b),'utc_start_approx':utc(anchor+(end-len(pcm))/SR),'duration_seconds':len(pcm)/SR,'audio_error':None}
    except (OSError,ValueError,TypeError,OverflowError) as e:
        return {'audio':None,'sha256':None,'audio_error':str(e)[:150]}

def candidate_result(pcm,segment,end,anchor,model,archive,scorer=predict):
    # Do not label all v0.5 matches as v0.4 disagreements when v0.4 was not run.
    found=scorer(pcm,extract,model)
    if len(found)>8 or any(type(i) is not int or not 0<=i<=len(pcm)-WINDOW or not math.isfinite(v) or not -1<=v<=1 for i,v in found) or len({i for i,v in found})!=len(found):raise ValueError('Invalid score output')
    starts=[(i,v) for i,v in found if v>=MARGIN]
    row={'schema':1,'mode':'v05_independent_unverified','segment':segment,'block_end_frame':end,'block_end_utc':utc(anchor+end/SR),'v05_strong_windows':len(starts),'v04_evaluated':False,'windows':[{'frame':end-len(pcm)+i,'epoch_approx':anchor+(end-len(pcm)+i)/SR,'duration_seconds':.5,'v05_margin':v} for i,v in starts]}
    if starts:row['audio']=archive.save(pcm.astype('<i2',copy=False).tobytes(),segment,end,anchor)
    return row

def preflight(home):
    """Hash real approved model / helper; offline simulation, no production writes."""
    model=load_model(home)
    helper=home/'BarkPrint-Live'/'capture'
    if digest(read_safe(helper,32*1024**2))!='fe4394fd4c499716e80ff07743a4cb96a088d22fe869fb4810dd9988e18dc988':raise ValueError('Capture helper fingerprint mismatch')
    pcm=np.zeros(4*SR,dtype=np.int16)
    scores=predict(pcm,extract,model)
    if not scores or not all(type(a) is int and math.isfinite(v) for a,v in scores):raise ValueError('Frozen-model scoring preflight failed')
    # Exercise packet framing and independent audit/candidate PCM writers on
    # disposable synthetic data only. Never write files under a live run.
    frame=np.arange(12000,dtype='<i2')
    packet=struct.pack('<Idd',len(frame)*2,0.,1000.25)+frame.tobytes()
    d=PacketDecoder()
    if d.feed(packet[:19]) or len(d.feed(packet[19:]))!=1:raise ValueError('Packet framing check failed')
    d.finish()
    submits=[];audits=[];stream=Stream(lambda *x:submits.append(x) or False,lambda *x:audits.append(x) or True,audit_every=2*SR)
    for i in range(16):stream.accept(frame,i*len(frame),1000+(i+1)*.25)
    if len(submits)!=1 or len(audits)!=2 or stream.count['scoring_dropped']!=1:raise ValueError('Independent capture/audit check failed')
    with tempfile.TemporaryDirectory(prefix='barkprint-rc17-synthetic-') as tmp:
        base=Path(tmp);run=base/'runs'/'20261219T120000Z-12345678';run.mkdir(parents=True)
        free=lambda: 40*1024**3
        original=np.tile(frame,16);arc=ShadowAudio(run,free=free)
        row=candidate_result(original,0,4*SR,1000.,model,arc,scorer=lambda *a:[(3*SR,.5)])
        audit=audit_save(base,run,original,0,4*SR,1000.,free=free)
        for rel,h in ((row['audio']['path'],row['audio']['sha256']),(audit['audio'],audit['sha256'])):
            raw=(run/rel).read_bytes()
            if digest(raw)!=h:raise ValueError('Synthetic audio fingerprint failed')
            with wave.open(io.BytesIO(raw),'rb') as f:
                if f.readframes(f.getnframes())!=original.tobytes():raise ValueError('Synthetic original PCM changed')
        if 'error' not in ShadowAudio(run,budget=1,free=free).save(original.tobytes(),1,4*SR,1000.):raise ValueError('Storage budget check failed')
    return {'state':'passed','model_sha256':MODEL_SHA,'checks':{'capture_helper_sha256_verified':True,'model_sha256_verified':True,'synthetic_scoring_windows':len(scores),'packet_framing':True,'audit_independent_of_scoring':True,'original_pcm_sha256_verified':True,'storage_budget_guard':True,'no_v04_inference':True,'no_live_capture':True},'note':'Offline only. Actual microphone/LaunchAgent transition and continuity tests remain pending.'}

# RC18 live runtime. Same verified core and capture helper; no v0.4 inference.
import fcntl
import select
import signal as os_signal
import subprocess
import uuid

LIVE_MODE='v05_independent_live'
LIVE_VERSION='0.5-dev1-independent'
CAPTURE_SHA='fe4394fd4c499716e80ff07743a4cb96a088d22fe869fb4810dd9988e18dc988'
RUN_SECONDS=24*3600
AUDIT_LOG_MAX=4*1024**2

def live_append(run,name,row,limit=MAX_LOG):
    raw=(json.dumps(row,allow_nan=False,separators=(',',':'))+'\n').encode()
    p=run/name
    fd=os.open(p,os.O_WRONLY|os.O_APPEND|os.O_CREAT|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,'ab') as f:
        st=os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or st.st_size+len(raw)>limit:raise ValueError('Metadata limit or unsafe file')
        f.write(raw);f.flush()

class LiveOutput:
    def __init__(self,base,run,model,scorer=predict,free=None):
        self.base=base;self.run=run;self.model=model;self.scorer=scorer;self.free=free or (lambda:shutil.disk_usage(base).free)
        self.archive=ShadowAudio(run,free=self.free)
        self.q=queue.Queue(maxsize=4);self.aq=queue.Queue(maxsize=2)
        self.stop=threading.Event();self.mutex=threading.Lock()
        self.n=collections.Counter();self.n.update(dict(submitted=0,dropped=0,scored=0,errors=0,strong=0,missing_windows=0,saved=0,missing=0,bytes=0,audit_submitted=0,audit_dropped=0,audit_saved=0,audit_missing=0,audit_errors=0))
        self.last=None;self.max_seconds=0.;self.recent=[];self.error=None;self.processing=0;self.audit_processing=0
        self.threads=[threading.Thread(target=self.work,args=(False,),daemon=True,name='v05-score'),threading.Thread(target=self.work,args=(True,),daemon=True,name='v05-audit')]
        for t in self.threads:t.start()
    def submit(self,pcm,segment,end,anchor):
        with self.mutex:
            self.n['submitted']+=1
            if self.stop.is_set() or self.n['errors']:
                self.n['dropped']+=1;return False
            try:self.q.put_nowait((pcm,segment,end,anchor));return True
            except queue.Full:self.n['dropped']+=1;return False
    def audit(self,pcm,segment,end,anchor):
        with self.mutex:
            self.n['audit_submitted']+=1
            if self.stop.is_set() or self.n['audit_errors']:
                self.n['audit_dropped']+=1;return False
            try:self.aq.put_nowait((pcm,segment,end,anchor));return True
            except queue.Full:self.n['audit_dropped']+=1;return False
    def work(self,audit):
        q=self.aq if audit else self.q
        while not self.stop.is_set() or not q.empty():
            try:item=q.get(timeout=.2)
            except queue.Empty:continue
            with self.mutex:
                if audit:self.audit_processing=1
                else:self.processing=1
            try:
                pcm,segment,end,anchor=item
                if audit:
                    r=audit_save(self.base,self.run,pcm,segment,end,anchor,free=self.free)
                    r.update(segment=segment,block_end_frame=end,note='Periodic independent audit; not selected by recognition.')
                    live_append(self.run,'audits.jsonl',r,AUDIT_LOG_MAX)
                    with self.mutex:self.n['audit_saved' if r.get('audio') else 'audit_missing']+=1
                else:
                    t=time.monotonic()
                    r=candidate_result(pcm,segment,end,anchor,self.model,self.archive,scorer=self.scorer)
                    live_append(self.run,'v05-standalone-blocks.jsonl',r)
                    linked=bool(r.get('audio',{}).get('path'))
                    with self.mutex:
                        self.n['scored']+=1;self.n['strong']+=len(r['windows'])
                        if r['windows'] and not linked:self.n['missing_windows']+=len(r['windows'])
                        if linked:self.n['saved']+=1;self.n['bytes']+=r['audio']['bytes']
                        elif r['windows']:self.n['missing']+=1
                        self.last=utc();self.max_seconds=max(self.max_seconds,time.monotonic()-t)
                        self.recent=(self.recent+r['windows'])[-100:]
            except Exception as e:
                with self.mutex:self.n['audit_errors' if audit else 'errors']+=1;self.error=str(e)[:200]
            finally:
                q.task_done()
                with self.mutex:
                    if audit:self.audit_processing=0
                    else:self.processing=0
    def snapshot(self,state):
        with self.mutex:
            n=self.n.copy();last=self.last;maximum=self.max_seconds;recent=list(self.recent);error=self.error
            pending=n['submitted']-n['scored']-n['dropped']-n['errors']
            apending=n['audit_submitted']-n['audit_saved']-n['audit_missing']-n['audit_dropped']-n['audit_errors']
        return dict(schema=1,state=state,mode=LIVE_MODE,run_id=self.run.name,pid=os.getpid(),model_id=MODEL_ID,model_sha256=MODEL_SHA,reference_sha256=REF_SHA,v04_evaluated=False,updated_utc=utc(),last_scored_utc=last,submitted_blocks=n['submitted'],scored_blocks=n['scored'],dropped_blocks=n['dropped'],pending_blocks=pending,errors=n['errors'],error=error,v05_strong_windows=n['strong'],v05_candidate_audio_missing_windows=n['missing_windows'],max_processing_seconds=round(maximum,3),recent_windows=recent,suppression=False,identity_validated=False,shadow_audio_saved=n['saved'],shadow_audio_missing=n['missing'],shadow_audio_bytes=n['bytes'],shadow_audio_budget_bytes=SA_BUDGET,audit_submitted=n['audit_submitted'],audit_files=n['audit_saved'],audit_audio_missing=n['audit_missing']+n['audit_dropped'],audit_pending=apending,audit_errors=n['audit_errors'])
    def close(self,timeout=10):
        self.stop.set();deadline=time.monotonic()+timeout
        for t in self.threads:t.join(max(0,deadline-time.monotonic()))
        return not any(t.is_alive() for t in self.threads)

class LiveRun:
    def __init__(self,base,model,cfg,script_sha,stream=None):
        self.started=time.monotonic();self.utc_started=utc();self.base=base;self.cfg=cfg;self.script_sha=script_sha
        self.run=base/'runs'/(dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+uuid.uuid4().hex[:8]);self.run.mkdir(parents=True,mode=0o700)
        for name in ('candidates.jsonl','audits.jsonl','coverage.jsonl','v05-standalone-blocks.jsonl','capture.log'):
            with (self.run/name).open('xb'):pass
        self.out=LiveOutput(base,self.run,model)
        self.stream=stream or Stream(self.out.submit,self.out.audit)
        self.stream.submit=self.out.submit;self.stream.audit=self.out.audit
        self.baseline=self.stream.count.copy();self.packet=None;self.mic=None;self.last_report=0;self.last_coverage=0;self.last_capture_frames=0
    def coverage(self,kind,extra=None):
        x={'utc':utc(),'type':kind,'segment':self.stream.segment,'capture_frames':self.stream.count['capture_frames']-self.baseline['capture_frames']}
        if extra:x.update(extra)
        live_append(self.run,'coverage.jsonl',x,AUDIT_LOG_MAX)
    def accept(self,pcm,pos,receipt):
        before=self.stream.segment;self.stream.accept(pcm,pos,receipt)
        self.packet=utc(receipt) if math.isfinite(receipt) else self.packet
        self.mic=float(20*np.log10(max(np.sqrt(np.mean((pcm.astype(np.float64)/32768)**2)),1e-9)))
        if self.stream.segment!=before:self.coverage('continuity_break',{'counts':dict(self.stream.count-self.baseline)})
    def publish(self,state='running',force=False,error=None):
        now=time.monotonic()
        if not force and now-self.last_report<5:return
        w=self.out.snapshot('running' if state=='running' and self.out.last else 'waiting_for_audio' if state=='running' else state)
        # Use explicit independent semantics: legacy counters are not inferred.
        count=self.stream.count-self.baseline
        r={'version':LIVE_VERSION,'mode':LIVE_MODE,'v04_evaluated':False,'run_id':self.run.name,'pid':os.getpid(),'status':state,'started_utc':self.utc_started,'updated_utc':utc(),'last_packet_utc':self.packet,'requested_uid':self.cfg['uid'],'reference_sha256':REF_SHA,'reference_role':'historical comparison fingerprint only; not loaded by standalone','capture_sha256':CAPTURE_SHA,'script_sha256':self.script_sha,'model_sha256':MODEL_SHA,'capture_frames':count['capture_frames'],'capture_seconds':count['capture_frames']/SR,'elapsed_seconds':now-self.started,'segment':self.stream.segment,'warmup_frames':count['warmup_frames'],'discarded_frames':count['discarded_frames'],'pending_unscored_frames':len(self.stream.pending),'sample_discontinuities':count['sample_discontinuities'],'clock_discontinuities':count['clock_discontinuities'],'invalid_sample_timestamps':count['invalid_sample_timestamps'],'scored_blocks':w['scored_blocks'],'strong_windows':w['v05_strong_windows'],'possible_windows':None,'candidate_audio_files':w['shadow_audio_saved'],'candidate_audio_missing_windows':w['v05_candidate_audio_missing_windows'],'audit_files':w['audit_files'],'audit_audio_missing':w['audit_audio_missing'],'audit_pending':w['audit_pending'],'audit_errors':w['audit_errors'],'disk_free_bytes':self.out.free(),'utc_day_audio_bytes':self.out.archive.used,'audio_budget_bytes':SA_BUDGET,'minimum_free_bytes':SA_RESERVE,'max_processing_seconds':w['max_processing_seconds'],'mic_rms_dbfs':self.mic,'suppression':False,'identity_validated':False,'note':'Unverified screening; original Apple recorder independent. Audit sampling remains independent. No v0.4 comparisons.'}
        if error:r['error']=str(error)[:250]
        atomic(self.run/'v05-shadow-status.json',w);atomic(self.run/'report.json',r);atomic(self.base/'status.json',r);self.last_report=now
        if force or now-self.last_coverage>=60:
            self.coverage('heartbeat',{'status':state,'scored_blocks':w['scored_blocks'],'dropped_blocks':w['dropped_blocks'],'audit_files':w['audit_files'],'counts':dict(count)});self.last_coverage=now
        return r,w
    def close(self,state,error=None):
        drained=self.out.close()
        if not drained:state='failed';error='Worker drain timeout; pending work explicitly reported'
        self.publish(state,True,error)
        return drained

def live_service(home):
    if sys.platform!='darwin' or os.getuid()==0:raise ValueError('Requires logged-in macOS account')
    os.umask(0o077);base=home/'BarkPrint-Live';exe=base/'capture'
    if base.is_symlink() or (base/'runs').is_symlink():raise ValueError('Unsafe live root')
    lockfd=os.open(base/'service.lock',os.O_RDWR|os.O_NOFOLLOW)
    lock=os.fdopen(lockfd,'r+')
    try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:lock.close();raise ValueError('Existing BarkPrint capture holds lock')
    proc=None;live=None;err=None;stopping=False;failure=None;decoder=PacketDecoder()
    def stop(sig,frame):
        nonlocal stopping;stopping=True
    os_signal.signal(os_signal.SIGTERM,stop);os_signal.signal(os_signal.SIGINT,stop)
    try:
        cfg=json.loads(read_safe(base/'config.json',128*1024))
        if cfg.get('audit') is not True or cfg.get('capture_sha256')!=CAPTURE_SHA or cfg.get('reference_sha256')!=REF_SHA or not isinstance(cfg.get('uid'),str) or not cfg['uid'] or digest(read_safe(exe,32*1024**2))!=CAPTURE_SHA:raise ValueError('Capture configuration mismatch')
        hold=json.loads(read_safe(home/'BarkMonitor'/'retention-v05.json',128*1024))
        if hold.get('hold') is not True or hold.get('enabled') is not False:raise ValueError('Evidence hold required')
        if shutil.disk_usage(base).free<SA_RESERVE:raise ValueError('Insufficient free space')
        model=load_model(home);source_sha=digest(read_safe(Path(__file__),1024*1024));live=LiveRun(base,model,cfg,source_sha);live.publish('starting',True)
        err=(live.run/'capture.log').open('ab');proc=subprocess.Popen([str(exe),cfg['uid']],stdout=subprocess.PIPE,stderr=err,bufsize=0)
        last_packet=time.monotonic()
        while not stopping:
            if proc.poll() is not None:raise RuntimeError('Capture helper exited '+str(proc.returncode))
            ready,_,_=select.select([proc.stdout],[],[],.5)
            if ready:
                data=os.read(proc.stdout.fileno(),65536)
                if not data:raise RuntimeError('Capture pipe closed')
                for pcm,pos,receipt in decoder.feed(data):
                    live.accept(pcm,pos,receipt);last_packet=time.monotonic()
            if time.monotonic()-last_packet>10:raise RuntimeError('No USB audio packets for ten seconds')
            if live.out.free()<SA_RESERVE:raise RuntimeError('Low disk space; Apple recorder remains untouched')
            report=live.publish()
            if report:
                _,w=report
                if w['errors'] or w['audit_errors'] or w['dropped_blocks'] or w['audit_audio_missing']:raise RuntimeError('Scoring or independent audit recording failed; inspect counters')
            # Use the same helper and PCM history throughout a bounded daily run rollover.
            # Drain before switching outputs; no helper restart, no historical rewrites.
            if time.monotonic()-live.started>=RUN_SECONDS and live.stream.end>=4*SR:
                old=live;old.coverage('rollover',{'carried_pending_frames':len(old.stream.pending),'context_preserved':True})
                if not old.close('completed'):raise RuntimeError('Rollover writer drain failed')
                live=LiveRun(base,model,cfg,source_sha,old.stream);live.packet=old.packet;live.mic=old.mic;live.publish('running',True)
        return 0
    except Exception as e:
        failure=str(e);print('Standalone v0.5:',failure,flush=True,file=sys.stderr);return 1
    finally:
        if proc is not None:
            proc.terminate()
            try:proc.wait(timeout=3)
            except subprocess.TimeoutExpired:proc.kill();proc.wait()
        if err is not None:err.close()
        if live is not None:
            try:
                if decoder.buf:live.coverage('partial_packet_on_shutdown',{'bytes':len(decoder.buf)})
                live.close('failed' if failure else 'stopped_by_user',failure)
            except Exception as e:print('Standalone final report failed:',e,flush=True,file=sys.stderr)
        lock.close()

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--run',action='store_true');p.add_argument('--preflight',action='store_true');a=p.parse_args()
    if a.run==a.preflight:raise SystemExit('Choose exactly one fixed action')
    if a.preflight:print(json.dumps(preflight(Path.home()),allow_nan=False))
    else:raise SystemExit(live_service(Path.home()))
