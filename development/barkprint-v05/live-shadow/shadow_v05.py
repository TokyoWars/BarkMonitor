#!/usr/bin/env python3
"""BarkPrint v0.5 live shadow wrapper. Same v0.4 stream, metadata only.
Not an additional microphone client or an evidence recorder. No live activation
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

class Shadow:
    def __init__(self, run, model, extract, scorer=predict, disk_check=None):
        self.run=Path(run); self.model=model; self.extract=extract; self.scorer=scorer
        self.disk_check=disk_check or (lambda: shutil.disk_usage(self.run).free>=MIN_FREE)
        self.q=queue.Queue(maxsize=2); self.stop=threading.Event(); self.disabled=threading.Event()
        self.submitted=0;self.dropped=0;self.scored=0;self.errors=0;self.error=None
        self.v05_only=0;self.v04_only=0;self.both=0;self.recent=[];self.last=None;self.max_seconds=0.
        self.thread=threading.Thread(target=self.work,daemon=True,name='BarkPrint-v05-shadow')
        self.thread.start()
    def submit(self, raw, found, segment, end, anchor, history_len):
        # Never do filesystem I/O, model fitting or waiting on capture thread.
        if self.disabled.is_set() or self.stop.is_set():return
        self.submitted+=1
        if self.q.full():self.dropped+=1;return
        try:self.q.put_nowait((raw[-2*BLOCK:].copy(),tuple(found),segment,end,anchor,history_len))
        except queue.Full:self.dropped+=1
        except Exception:self.dropped+=1
    def status(self, state):
        atomic(self.run/'v05-shadow-status.json',dict(schema=1,state=state,mode='metadata_only_live_shadow',run_id=self.run.name,pid=os.getpid(),model_id=MODEL_ID,model_sha256=MODEL_SHA,reference_sha256=REF_SHA,updated_utc=utc(),last_scored_utc=self.last,submitted_blocks=self.submitted,scored_blocks=self.scored,dropped_blocks=self.dropped,pending_blocks=self.q.qsize(),errors=self.errors,error=self.error,v05_only_strong_windows=self.v05_only,v04_only_strong_windows=self.v04_only,both_strong_windows=self.both,max_processing_seconds=round(self.max_seconds,3),recent_windows=self.recent[-100:],suppression=False,identity_validated=False,additional_audio_saved=False))
    def process(self, item):
        raw,found,segment,end,anchor,history_len=item
        t0=time.monotonic(); new=self.scorer(raw,self.extract,self.model)
        old={end-history_len+round(a*SR):v for a,v in found if v>=.15}
        new={end-2*BLOCK+a:v for a,v in new if v>=MARGIN}
        both=set(old)&set(new); aonly=set(new)-set(old); bonly=set(old)-set(new)
        windows=[dict(frame=int(k),epoch_approx=anchor+k/SR,duration_seconds=.5,v04_strong=k in old,v05_strong=k in new,v04_margin=old.get(k),v05_margin=new.get(k)) for k in sorted(set(old)|set(new))]
        row=dict(segment=segment,block_end_frame=end,block_end_utc=utc(anchor+end/SR),v05_only=len(aonly),v04_only=len(bonly),both=len(both),windows=windows)
        data=(json.dumps(row,allow_nan=False,separators=(',',':'))+'\n').encode()
        log=self.run/'v05-shadow-blocks.jsonl'
        if not self.disk_check() or (log.exists() and log.stat().st_size+len(data)>MAX_LOG):raise RuntimeError('Shadow metadata storage limit reached; original capture unaffected')
        fd=os.open(log,os.O_WRONLY|os.O_CREAT|os.O_APPEND|os.O_NOFOLLOW,0o600)
        with os.fdopen(fd,'ab') as f:f.write(data);f.flush()
        self.scored+=1;self.v05_only+=len(aonly);self.v04_only+=len(bonly);self.both+=len(both)
        self.recent=(self.recent+windows)[-100:];self.last=utc();self.max_seconds=max(self.max_seconds,time.monotonic()-t0)
    def work(self):
        try:
            self.status('starting');last=0
            while not self.stop.is_set():
                try:item=self.q.get(timeout=.5)
                except queue.Empty:item=None
                if item is not None:self.process(item)
                now=time.monotonic()
                if now-last>=5:self.status('running' if self.scored else 'waiting_for_audio');last=now
            self.status('stopped')
        except Exception as e:
            self.errors+=1;self.error=str(e)[:200];self.disabled.set()
            try:self.status('failed')
            except Exception:pass
    def close(self):
        self.stop.set();self.thread.join(timeout=1)

def attach(base, model):
    """Wrap exact v0.4 classifier. All v0.4 return values and evidence paths unchanged."""
    original_class=base.Pipeline;original_score=base.classify_block
    class ParallelPipeline(original_class):
        def __init__(self,*args,**kwargs):
            super().__init__(*args,**kwargs)
            try:self.parallel=Shadow(self.run,model,base.extract)
            except Exception:self.parallel=None
            def score(history, m, new_seconds=2):
                found=original_score(history,m,new_seconds)
                try:
                    if self.parallel is not None and len(history)>=2*BLOCK and new_seconds==2:
                        self.parallel.submit(history,found,self.segment,self.end,self.anchor,len(history))
                except Exception:pass
                return found
            base.classify_block=score
    base.Pipeline=ParallelPipeline
    return original_class,original_score

def main():
    p=argparse.ArgumentParser();p.add_argument('--run',action='store_true');a=p.parse_args()
    if not a.run or sys.platform!='darwin' or os.getuid()==0:raise SystemExit('Requires logged-in macOS recording user and --run')
    home=Path.home();live=home/'BarkPrint-Live';path=live/'barkprint-v04.py'
    raw=read_safe(path,1024*1024)
    if digest(raw)!=BASE_SHA:raise SystemExit('v0.4 baseline mismatch')
    spec=importlib.util.spec_from_file_location('barkprint_baseline',path);base=importlib.util.module_from_spec(spec);spec.loader.exec_module(base)
    try:
        ref=read_safe(live/'reference.npz',32*1024**2)
        if digest(ref)!=REF_SHA:raise ValueError('v0.4 reference mismatch')
        model=load_model(home);attach(base,model)
    except Exception as e:print('v0.5 disabled; continuing original v0.4: '+str(e),file=sys.stderr,flush=True)
    # service keeps v0.4 report/version/hash and exact original capture behavior.
    raise SystemExit(base.service(argparse.Namespace(minutes=None)))
if __name__=='__main__':main()
