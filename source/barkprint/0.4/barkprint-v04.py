#!/usr/bin/env python3
"""BarkPrint v0.4: persistent live shadow validation. No production changes.
Uses v0.2 reference; rolling context; candidate matches only.
"""
import argparse, datetime as dt, hashlib, json, os, sys, wave
from collections import Counter
from pathlib import Path
import numpy as np
from scipy import signal
from scipy.spatial.distance import cdist

VERSION='0.4-live-shadow'
RATE=16000
WINDOW=.5
HOP=.25
MAX_TEMPLATES=32
DIM=64
MARGINS=(.025,.05,.075,.10,.125,.15,.175,.20)

def sha(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''): h.update(b)
    return h.hexdigest()

def read_verified(p,c):
    if p.is_symlink() or not p.is_file(): raise ValueError('unsafe or missing WAV')
    before=p.stat()
    if sha(p)!=c['sha256']: raise ValueError('SHA256 mismatch')
    with wave.open(str(p),'rb') as w:
        if (w.getnchannels(),w.getsampwidth(),w.getframerate(),w.getcomptype())!=(1,2,48000,'NONE'): raise ValueError('unsupported WAV')
        n=w.getnframes()
        if not 0<n<=600*48000 or abs(n/48000-(c['end']-c['start']))>2: raise ValueError('duration mismatch or unsupported length')
        raw=w.readframes(n)
        if len(raw)!=2*n: raise ValueError('truncated WAV')
    after=p.stat()
    if (before.st_ino,before.st_size,before.st_mtime_ns)!=(after.st_ino,after.st_size,after.st_mtime_ns): raise ValueError('WAV changed')
    return signal.resample_poly(np.frombuffer(raw,dtype='<i2').astype(np.float32)/32768,1,3)

def extract(x, min_start=0):
    # Preserve original spectral features; append noise-relative and harmonic features.
    if len(x)<RATE*WINDOW: return np.empty((0,DIM)),np.empty(0),np.empty(0)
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
    for k in range(int(round(min_start*RATE)),len(y)-int(RATE*WINDOW)+1,int(RATE*HOP)):
        a=k/RATE;b=a+WINDOW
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

def templates(levels,starts):
    # Weak-label reference selection: loud, separated windows, not assumed pure barking.
    if not len(levels):return []
    floor=np.quantile(levels,.2)
    chosen=[]
    for i in np.argsort(-levels,kind='stable'):
        if levels[i]<floor+3: break
        if all(abs(starts[i]-starts[j])>=WINDOW for j in chosen):chosen.append(int(i))
        if len(chosen)>=MAX_TEMPLATES:break
    return chosen

def day(c):return dt.datetime.fromtimestamp(c['start'],dt.timezone.utc).date().isoformat()

def split(rows):
    # Never split one recording session or UTC day between reference and evaluation.
    # Group connected session/day pairs, then use newest components as holdout.
    groups=[]
    for c in rows:
        ids={('s',c['session']),('d',day(c))}; joined=[g for g in groups if ids & g[0]]
        members=[c]
        for g in joined: ids |= g[0];members+=g[1];groups.remove(g)
        groups.append((ids,members))
    groups.sort(key=lambda g:max(c['start'] for c in g[1]))
    for k in range(len(groups)-1,0,-1):
        train=[c for _,g in groups[:k] for c in g];test=[c for _,g in groups[k:] for c in g]
        if max(c['start'] for c in train)>=min(c['start'] for c in test):continue
        if all(sum(c['review']==lab for c in subset)>=5 for subset in (train,test) for lab in ('confirmed','false_positive')) and len(test)>=.2*len(rows):return train,test
    raise ValueError('Not enough temporally separated labeled groups; no valid holdout')

def fit(train):
    banks={lab:[] for lab in ('confirmed','false_positive')}
    for c in train:
        ix=templates(c['levels'],c['starts'])
        if ix:banks[c['review']].append(c['features'][ix])
    if any(len(v)<5 for v in banks.values()):raise ValueError('Insufficient usable reference clips')
    allx=np.concatenate([a for v in banks.values() for a in v]);mu=np.median(allx,axis=0);sd=np.maximum(np.quantile(allx,.75,axis=0)-np.quantile(allx,.25,axis=0),np.r_[np.ones(52),np.full(6,.15),np.ones(3),np.full(2,.15),1.])
    def norm(x):return np.clip((x-mu)/sd,-8,8)
    return mu,sd,{lab:[norm(a) for a in v] for lab,v in banks.items()}

def score(features,model):
    mu,sd,banks=model; x=np.clip((features-mu)/sd,-8,8);out=[]
    for start in range(0,len(x),256):
        q=x[start:start+256]; ds={}
        for lab,bank in banks.items():
            # Each reference clip contributes at most one nearest distance.
            d=np.stack([cdist(q,a,'euclidean').min(axis=1) for a in bank],axis=1)
            ds[lab]=np.partition(d,2,axis=1)[:,:3].mean(axis=1)
        p=ds['confirmed'];n=ds['false_positive'];out.extend(((n-p)/(n+p+1e-9)).tolist())
    return np.asarray(out)

def evaluate(c,model):
    s=score(c['features'],model); ix=templates(c['levels'],c['starts'])
    # Keep timestamped positive-margin candidates; scores are NOT probabilities.
    events=[{'offset_seconds':float(t),'utc_start':dt.datetime.fromtimestamp(c['start']+float(t),dt.timezone.utc).isoformat(),'duration_seconds':WINDOW,'similarity_margin':round(float(v),5)} for t,v,l in zip(c['starts'],s,c['levels']) if v>=.15 and l>=np.quantile(c['levels'],.2)+3]
    clip_score=float(np.mean(sorted(s[ix],reverse=True)[:3])) if ix else None
    return {'cid':c['cid'],'review':c['review'],'sha256':c['sha256'],'clip_score':clip_score,'candidate_windows':events,'no_energy_candidates':not bool(ix),'max_eligible_margin':float(np.max(s[c['levels']>=np.quantile(c['levels'],.2)+3])) if np.any(c['levels']>=np.quantile(c['levels'],.2)+3) else None}

def metrics(results):
    p=[r['clip_score'] for r in results if r['review']=='confirmed' and r['clip_score'] is not None];n=[r['clip_score'] for r in results if r['review']=='false_positive' and r['clip_score'] is not None]
    auc=float(np.mean((np.array(p)[:,None]>np.array(n)[None,:])+.5*(np.array(p)[:,None]==np.array(n)[None,:]))) if p and n else None
    return {'confirmed_total':sum(r['review']=='confirmed' for r in results),'rejected_total':sum(r['review']=='false_positive' for r in results),'confirmed_scored':len(p),'rejected_scored':len(n),'auc_scored_only':auc,'fixed_margin_0_15':{'confirmed_matched':sum(v>=.15 for v in p),'rejected_matched':sum(v>=.15 for v in n)},'no_score':sum(r['clip_score'] is None for r in results)}

def selftest():
    t=np.arange(RATE*4)/RATE; rng=np.random.default_rng(3)
    a=(.05*np.sin(2*np.pi*520*t)+.002*rng.normal(size=len(t)))*((t%1)<.5)
    b=(.05*np.sin(2*np.pi*240*t)+.002*rng.normal(size=len(t)))*((t%1)<.5)
    rows=[]
    for lab,x in [('confirmed',a),('false_positive',b)]:
        f,l,s=extract(x)
        assert f.shape[1]==DIM and len(f)==len(l)==len(s) and np.isfinite(f).all()
        for i in range(6):rows.append(dict(review=lab,features=f,levels=l,starts=s))
    m=fit(rows); assert np.median(score(rows[0]['features'],m))>np.median(score(rows[-1]['features'],m))
    print('PASS: synthetic spectral extraction and reference matching; not real-dog validation')


# Native macOS capture helper. Explicit UID, fail closed rather than use default input.
SWIFT = r'''
import Foundation
import AudioToolbox
import CoreAudio
import Darwin

func fail(_ s: String) -> Never { fputs(s + "\n", stderr); exit(1) }
func check(_ s: OSStatus, _ name: String) { if s != noErr { fail("\(name): OSStatus \(s)") } }
func callback(_ user: UnsafeMutableRawPointer?, _ queue: AudioQueueRef,
              _ buffer: AudioQueueBufferRef, _ stamp: UnsafePointer<AudioTimeStamp>,
              _ packets: UInt32, _ desc: UnsafePointer<AudioStreamPacketDescription>?) {
    let bytes = Int(buffer.pointee.mAudioDataByteSize)
    if bytes > 0 {
        let sample = stamp.pointee.mFlags.contains(.sampleTimeValid) ? stamp.pointee.mSampleTime : -1.0
        var count = UInt32(bytes).littleEndian
        var position = sample.bitPattern.littleEndian
        var utc = Date().timeIntervalSince1970.bitPattern.littleEndian
        var data = Data(bytes: &count, count: 4)
        data.append(Data(bytes: &position, count: 8))
        data.append(Data(bytes: &utc, count: 8))
        data.append(Data(bytes: buffer.pointee.mAudioData, count: bytes))
        FileHandle.standardOutput.write(data)
    }
    let status = AudioQueueEnqueueBuffer(queue, buffer, 0, nil)
    if status != noErr { fail("enqueue callback: \(status)") }
}
if CommandLine.arguments.count != 2 { fail("Expected exact USB device UID") }
let uid = CommandLine.arguments[1] as CFString
var fmt = AudioStreamBasicDescription(mSampleRate: 48000, mFormatID: kAudioFormatLinearPCM,
    mFormatFlags: kLinearPCMFormatFlagIsSignedInteger | kLinearPCMFormatFlagIsPacked,
    mBytesPerPacket: 2, mFramesPerPacket: 1, mBytesPerFrame: 2,
    mChannelsPerFrame: 1, mBitsPerChannel: 16, mReserved: 0)
var q: AudioQueueRef?
check(AudioQueueNewInput(&fmt, callback, nil, nil, nil, 0, &q), "AudioQueueNewInput")
guard let queue = q else { fail("No audio queue") }
var requested: CFString? = uid
check(AudioQueueSetProperty(queue, kAudioQueueProperty_CurrentDevice, &requested,
    UInt32(MemoryLayout<CFString?>.size)), "set explicit input UID")
func verifyUID() {
    var actual: CFString?
    var size = UInt32(MemoryLayout<CFString?>.size)
    check(AudioQueueGetProperty(queue, kAudioQueueProperty_CurrentDevice, &actual, &size), "get input UID")
    guard let a = actual, CFEqual(a, uid) else { fail("Input UID mismatch") }
}
verifyUID()
for _ in 0..<4 {
    var b: AudioQueueBufferRef?
    check(AudioQueueAllocateBuffer(queue, 24000, &b), "allocate")
    guard let buffer = b else { fail("No buffer") }
    check(AudioQueueEnqueueBuffer(queue, buffer, 0, nil), "enqueue")
}
check(AudioQueueStart(queue, nil), "start")
verifyUID()
fputs("BOUND explicit USB UID; 48000 Hz mono PCM16\n", stderr)
while true { Thread.sleep(forTimeInterval: 1); verifyUID() }
'''

UID='AppleUSBAudioEngine:Unknown Manufacturer:USB PnP Audio Device:14100000:1'

def load_reference(path):
    with np.load(path,allow_pickle=False) as z:
        mu=z['mu'];sd=z['sd'];banks={lab:[z[k] for k in sorted(z.files) if k.startswith(lab+'_')] for lab in ('confirmed','false_positive')}
    if mu.shape!=(DIM,) or sd.shape!=(DIM,) or not np.isfinite(mu).all() or not np.isfinite(sd).all() or np.any(sd<=0):raise ValueError('Invalid reference normalization')
    if any(len(v)<5 or any(a.ndim!=2 or a.shape[1]!=DIM or not len(a) or not np.isfinite(a).all() for a in v) for v in banks.values()):raise ValueError('Invalid reference bank')
    return mu,sd,banks

def classify_block(history,model,new_seconds=2):
    # Context ends at the newest samples; no complete-clip future lookahead.
    # Reuse v0.2 spectral features, estimate noise from up to 30 seconds.
    x=signal.resample_poly(history.astype(np.float32)/32768,1,3)
    f,l,t=extract(x)
    if not len(f):return []
    # Include half-overlap across adjacent blocks; score each window once.
    start=max(0,len(x)/RATE-new_seconds-WINDOW+HOP)
    take=(t>=start-1e-7)&(l>=np.quantile(l,.2)+3)
    scores=score(f[take],model)
    return [(float(a),float(s)) for a,s in zip(t[take],scores) if s>=.075]

def live_selftest():
    selftest()
    import tempfile
    t=np.arange(RATE*4)/RATE
    rows=[]
    for lab,hz in [('confirmed',520),('false_positive',240)]:
        x=.05*np.sin(2*np.pi*hz*t)*((t%1)<.5)
        f,l,s=extract(x)
        for _ in range(6):rows.append(dict(review=lab,features=f,levels=l,starts=s))
    m=fit(rows);mu,sd,banks=m
    with tempfile.TemporaryDirectory() as d:
        path=Path(d)/'reference.npz';np.savez(path,mu=mu,sd=sd,**{f'{lab}_{i}':a for lab,v in banks.items() for i,a in enumerate(v)})
        loaded=load_reference(path)
        t48=np.arange(48000*6)/48000
        raw=(1500*np.sin(2*np.pi*520*t48)*((t48%1)<.5)).astype(np.int16)
        r=classify_block(raw,loaded)
        assert all(3.75<=a<=5.5 and v>=.075 for a,v in r)
        assert r, 'No synthetic candidate'
    print('PASS: reference reload and rolling block matching')

# Persistent service. All output is separate from the production evidence tree.
import collections, fcntl, math, plistlib, shutil, struct, subprocess, threading, time, uuid, select
import signal as os_signal
HOME=Path.home()
BASE=HOME/'BarkPrint-Live'
LABEL='local.barkprint.live.v04'
PLIST=HOME/'Library'/'LaunchAgents'/(LABEL+'.plist')
REF_DEFAULT=BASE/'reference.npz'
REF_SHA='a5e4c29be35beee08247ec051439f18cb03f9c0330a5f9a0d1fa893cd4c1dfdc'
SR=48000; BLOCK=2*SR; CORE=10*SR; CONTEXT=5*SR
FREE_MIN=10*1024**3; DAILY_MAX=10*1024**3

def utc(t=None):
    return dt.datetime.fromtimestamp(time.time() if t is None else t,dt.timezone.utc).isoformat()

def atomic_json(path,data):
    tmp=path.with_name(path.name+'.tmp')
    with tmp.open('w') as f:
        json.dump(data,f,indent=2,allow_nan=False); f.write('\n');f.flush();os.fsync(f.fileno())
    os.replace(tmp,path)

def append(path,data):
    with path.open('a') as f:f.write(json.dumps(data,allow_nan=False)+'\n');f.flush()

def union_seconds(intervals):
    end=None; total=0.
    for a,b in sorted(intervals):
        if end is None or a>end:total+=b-a;end=b
        elif b>end:total+=b-end;end=b
    return round(total,3)

def timeline(events):
    # Never bridge sample continuity segments or interpret windows as proven barks.
    episodes=[]; bins=set(); strong_bins=set(); grouped=collections.defaultdict(list)
    for e in events:
        t=e['epoch_approx']; grouped[(e['run_id'],e['segment'])].append(e)
        bins.add(int(t//300));
        if e['level']=='strong':strong_bins.add(int(t//300))
    for (run,seg),es in grouped.items():
        current=[]
        def finish():
            if not current:return
            a=current[0]['epoch_approx']; b=current[-1]['epoch_approx']+.5
            episodes.append({'run_id':run,'segment':seg,'start_utc_approx':utc(a),'end_utc_approx':utc(b),'span_seconds':round(b-a,3),'strong_windows':sum(e['level']=='strong' for e in current),'possible_windows':sum(e['level']=='possible' for e in current),'union_candidate_window_seconds_not_barking_duration':union_seconds([(e['epoch_approx'],e['epoch_approx']+.5) for e in current]),'audio_missing_windows':sum(not e.get('audio') for e in current)})
        for e in sorted(es,key=lambda e:e['epoch_approx']):
            if current and e['epoch_approx']-current[-1]['epoch_approx']-.5>30:finish();current=[]
            current.append(e)
        finish()
    # Fixed 5-minute UTC bins; highest populated 12-bin (one-hour) windows.
    # Counts are review aids only; gaps/coverage must be checked separately.
    hours=[]
    for k in sorted(bins):
        n=sum(j in bins for j in range(k,k+12));s=sum(j in strong_bins for j in range(k,k+12))
        hours.append({'start_utc':utc(k*300),'end_utc':utc((k+12)*300),'populated_5min_bins':n,'strong_5min_bins':s})
    hours.sort(key=lambda x:(x['populated_5min_bins'],x['strong_5min_bins']),reverse=True)
    return {'meaning':'Unverified review leads only. No ordinance assessment; 30s grouping is an engineering heuristic. Five-minute bins do not establish intermittent barking.', 'episode_count':len(episodes),'candidate_spans_at_least_30min':sum(e['span_seconds']>=1800 for e in episodes),'episodes':sorted(episodes,key=lambda e:e['start_utc_approx'])[-500:],'top_60min_review_windows':hours[:20]}

class Store:
    def __init__(self,base,run,free_min=FREE_MIN,daily_max=DAILY_MAX):
        self.base=base;self.run=run;self.free_min=free_min;self.daily_max=daily_max
        self.day=None;self.used=0
    def save(self,raw,origin,kind,key):
        day=dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%d')
        if day!=self.day:
            self.day=day; self.used=sum(p.stat().st_size for p in self.base.glob(f'runs/*/audio/{day}/*.wav') if p.is_file() and not p.is_symlink())
        size=len(raw)*2+44
        if shutil.disk_usage(self.base).free-size<self.free_min:return None,None,'low_free_space'
        if self.used+size>self.daily_max:return None,None,'daily_audio_budget'
        folder=self.run/'audio'/day;folder.mkdir(parents=True,exist_ok=True)
        path=folder/(kind+'-'+key+'.wav');tmp=path.with_suffix('.wav.part')
        with wave.open(str(tmp),'wb') as w:
            w.setnchannels(1);w.setsampwidth(2);w.setframerate(SR);w.writeframes(raw.astype('<i2').tobytes())
        with tmp.open('rb') as f:os.fsync(f.fileno())
        if path.exists():raise RuntimeError('Audio filename collision')
        os.replace(tmp,path); self.used+=path.stat().st_size
        return str(path.relative_to(self.run)),sha(path),None

class Pipeline:
    def __init__(self,model,store,report,audit=True):
        self.model=model;self.store=store;self.report=report;self.audit=audit
        self.run=store.run;self.segment=0;self.events=collections.deque();self.history=np.empty(0,dtype=np.int16);self.pending=np.empty(0,dtype=np.int16);self.groups={};self.anchor=None;self.end=0;self.expected=None;self.next_audit=300*SR
    def reset(self,reason):
        self.flush(True); self.segment+=1; self.history=np.empty(0,dtype=np.int16);self.pending=np.empty(0,dtype=np.int16);self.anchor=None;self.end=0;self.expected=None;self.next_audit=300*SR
        append(self.run/'coverage.jsonl',{'utc':utc(),'type':'continuity_break','reason':reason,'new_segment':self.segment})
    def accept(self,raw,pos,receipt):
        if not math.isfinite(receipt):raise RuntimeError('Invalid callback UTC')
        valid=math.isfinite(pos) and pos>=0
        if not valid:
            self.report['invalid_sample_timestamps']+=1;self.reset('invalid_sample_timestamp');return
        if self.expected is not None and abs(pos-self.expected)>1:
            self.report['sample_discontinuities']+=1;self.reset('sample_discontinuity')
        if self.anchor is None:self.anchor=receipt-len(raw)/SR
        else:
            expected_receipt=self.anchor+(self.end+len(self.pending)+len(raw))/SR
            delta=receipt-expected_receipt
            self.report['max_callback_clock_delta_seconds']=max(self.report['max_callback_clock_delta_seconds'],abs(delta))
            if abs(delta)>2:
                self.report['clock_discontinuities']+=1;self.reset('callback_clock_delta_over_2s');self.anchor=receipt-len(raw)/SR
        self.expected=pos+len(raw); self.report['capture_frames']+=len(raw)
        self.report['last_packet_utc']=utc(receipt)
        self.pending=np.concatenate((self.pending,raw))
        while len(self.pending)>=BLOCK:
            block=self.pending[:BLOCK];self.pending=self.pending[BLOCK:];self.end+=BLOCK
            self.history=np.concatenate((self.history,block))[-40*SR:]
            self.report['mic_rms_dbfs']=float(20*np.log10(max(np.sqrt(np.mean((block.astype(np.float64)/32768)**2)),1e-9)))
            if self.end<4*SR:
                self.report['warmup_frames']+=BLOCK;continue
            h=self.history[-30*SR:];start=self.end-len(h)
            tick=time.monotonic(); found=classify_block(h,self.model); elapsed=time.monotonic()-tick
            self.report['max_processing_seconds']=max(self.report['max_processing_seconds'],elapsed)
            self.report['scored_blocks']+=1
            for offset,margin in found:
                frame=start+int(round(offset*SR)); group=frame//CORE; level='strong' if margin>=.15 else 'possible'
                self.report[level+'_windows']+=1
                self.groups.setdefault(group,[]).append({'frame':frame,'margin':margin,'level':level})
            self.flush()
            if self.audit and self.end>=self.next_audit:
                audio=self.history[-10*SR:];a=self.end-len(audio)
                rel,digest,err=self.store.save(audio,self.anchor+a/SR,'audit',f'{self.segment:05d}-{a:016d}')
                append(self.run/'audits.jsonl',{'utc_start_approx':utc(self.anchor+a/SR),'duration_seconds':len(audio)/SR,'audio':rel,'sha256':digest,'audio_error':err,'note':'Periodic audit, not assumed negative or reviewed.'})
                self.report['audit_files']+=int(rel is not None);self.report['audit_audio_missing']+=int(rel is None);self.next_audit+=300*SR
    def flush(self,force=False):
        if self.anchor is None:return
        history_start=self.end-len(self.history)
        for group in sorted(list(self.groups)):
            core_end=(group+1)*CORE
            if not force and self.end<core_end+CONTEXT:continue
            matches=self.groups[group]; a=max(0,history_start,group*CORE-CONTEXT);b=min(self.end,core_end+CONTEXT)
            if a<b:
                rel,digest,err=self.store.save(self.history[a-history_start:b-history_start],self.anchor+a/SR,'candidate',f'{self.segment:05d}-{group:012d}')
            else:rel,digest,err=None,None,'context_unavailable'
            self.report['candidate_audio_files']+=int(rel is not None)
            for m in matches:
                frame=m['frame']; linked=rel is not None and a<=frame and frame+SR//2<=b
                t=self.anchor+frame/SR
                e={'run_id':self.run.name,'segment':self.segment,'epoch_approx':t,'utc_start_approx':utc(t),'duration_seconds':.5,'level':m['level'],'margin':m['margin'],'audio':rel if linked else None,'sha256':digest if linked else None,'audio_offset_seconds':(frame-a)/SR if linked else None,'audio_error':None if linked else (err or 'window_outside_saved_audio'),'context_complete':a<=max(0,group*CORE-CONTEXT) and b>=core_end+CONTEXT and group*CORE>=CONTEXT}
                self.report['candidate_audio_missing_windows']+=int(not linked)
                append(self.run/'candidates.jsonl',e);self.events.append(e)
            del self.groups[group]
    def prune(self):
        cut=time.time()-86400
        while self.events and self.events[0]['epoch_approx']<cut:self.events.popleft()

class Comparator:
    """Metadata-only legacy comparison, no predictions and no legacy research job."""
    def __init__(self,run):self.run=run;self.thread=None;self.last=time.monotonic()
    def maybe(self,events):
        if time.monotonic()-self.last<900 or (self.thread and self.thread.is_alive()):return
        self.last=time.monotonic();end=time.time()-20;start=end-900
        ev=[e for e in events if start<=e['epoch_approx']<end]
        def compare():
            try:
                # Existing read-only inventory knows the evidence schema and excludes reserved data.
                sys.path.insert(0,str(HOME/'BarkMonitor-App'/'shared-analysis'))
                import episode_review as er
                rows,excluded=er.inventory(HOME/'BarkMonitor')
                rows=[r for r in rows if r['start']<end and r['end']>=start]
                hits=[e for e in ev if any(r['start']<=e['epoch_approx']<r['end'] for r in rows)]
                data={'status':'ok','start_utc':utc(start),'end_utc':utc(end),'candidate_windows':len(ev),'windows_overlapping_closed_legacy_clips':len(hits),'closed_nonreserved_legacy_clips':len(rows),'legacy_clips_with_candidate_overlap':sum(any(r['start']<=e['epoch_approx']<r['end'] for e in ev) for r in rows),'notes':'Not accuracy or proof of silence. Active, reserved and other excluded recordings are not compared.'}
            except Exception as exc:data={'status':'unavailable','error':str(exc)}
            atomic_json(self.run/'comparison.json',data)
        self.thread=threading.Thread(target=compare,daemon=True);self.thread.start()

def service(args):
    if sys.platform!='darwin':raise SystemExit('Live service requires macOS')
    os.umask(0o077);BASE.mkdir(mode=0o700,exist_ok=True)
    lock=(BASE/'service.lock').open('a');
    try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:raise SystemExit('Another BarkPrint v0.4 process is already running')
    cfg=json.loads((BASE/'config.json').read_text());ref=BASE/'reference.npz';exe=BASE/'capture'
    if sha(ref)!=cfg['reference_sha256']:raise SystemExit('Pinned reference SHA256 mismatch')
    if sha(exe)!=cfg['capture_sha256']:raise SystemExit('Capture helper SHA256 mismatch')
    model=load_reference(ref)
    run=BASE/'runs'/(dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+uuid.uuid4().hex[:8]);run.mkdir(parents=True,mode=0o700)
    for name in ('candidates.jsonl','coverage.jsonl','audits.jsonl','capture.log'):(run/name).touch(mode=0o600)
    r={'version':VERSION,'mode':'passive unverified shadow only','run_directory':str(run),'run_id':run.name,'pid':os.getpid(),'started_utc':utc(),'reference_sha256':cfg['reference_sha256'],'capture_sha256':cfg['capture_sha256'],'script_sha256':sha(Path(__file__)),'requested_uid':cfg['uid'],'capture_frames':0,'warmup_frames':0,'scored_blocks':0,'strong_windows':0,'possible_windows':0,'candidate_audio_files':0,'candidate_audio_missing_windows':0,'audit_files':0,'audit_audio_missing':0,'sample_discontinuities':0,'invalid_sample_timestamps':0,'clock_discontinuities':0,'max_callback_clock_delta_seconds':0.,'max_processing_seconds':0.,'status':'starting','notes':['Existing BarkMonitor is not changed.','UTC anchored to first callback receipt minus packet duration; not calibrated to actual acquisition time.','No candidate is a verified bark; overlap is not barking duration.','Audio budget and free space guard can leave logged candidates without audio.','Periodic audits record brief ambient samples locally; no uploads.','Current-run timeline only; older run files remain intact.']}
    store=Store(BASE,run);pipe=Pipeline(model,store,r,cfg['audit']);comp=Comparator(run)
    proc=None;stopping=False;buf=bytearray();started=time.monotonic();last_packet=started;last_report=0;last_timeline=0;exitcode=0
    def stop(sig,frame):
        nonlocal stopping;stopping=True
    os_signal.signal(os_signal.SIGTERM,stop);os_signal.signal(os_signal.SIGINT,stop)
    def status(force=False):
        nonlocal last_report,last_timeline
        now=time.monotonic()
        if force or now-last_report>=10:
            r.update(updated_utc=utc(),capture_seconds=r['capture_frames']/SR,elapsed_seconds=now-started,segment=pipe.segment,queued_candidate_groups=len(pipe.groups),pending_unscored_frames=len(pipe.pending),disk_free_bytes=shutil.disk_usage(BASE).free,utc_day_audio_bytes=store.used,audio_budget_bytes=store.daily_max,minimum_free_bytes=store.free_min)
            atomic_json(run/'report.json',r);atomic_json(BASE/'status.json',r);last_report=now
        if force or now-last_timeline>=60:
            pipe.prune();atomic_json(run/'timeline.json',timeline(pipe.events));append(run/'coverage.jsonl',{'utc':utc(),'type':'heartbeat','segment':pipe.segment,'capture_frames':r['capture_frames'],'scored_blocks':r['scored_blocks'],'sample_discontinuities':r['sample_discontinuities'],'clock_discontinuities':r['clock_discontinuities'],'warmup_frames':r['warmup_frames'],'pending_unscored_frames':len(pipe.pending),'candidate_audio_missing_windows':r['candidate_audio_missing_windows'],'status':r['status']});last_timeline=now
    try:
        status(True)
        with (run/'capture.log').open('ab') as err:
            proc=subprocess.Popen([str(exe),cfg['uid']],stdout=subprocess.PIPE,stderr=err,bufsize=0)
            r['status']='running';print('BarkPrint v0.4 shadow:',run,flush=True)
            while not stopping and (args.minutes is None or time.monotonic()-started<args.minutes*60):
                if proc.poll() is not None:raise RuntimeError(f'Capture helper exited {proc.returncode}; see capture.log')
                ready,_,_=select.select([proc.stdout],[],[],.5)
                if ready:
                    data=os.read(proc.stdout.fileno(),65536)
                    if not data:raise RuntimeError('Capture pipe closed')
                    buf.extend(data)
                while len(buf)>=20:
                    n,pos,receipt=struct.unpack_from('<Idd',buf)
                    if not 0<n<=24000 or n%2:raise RuntimeError('Invalid capture packet')
                    if len(buf)<20+n:break
                    raw=np.frombuffer(bytes(buf[20:20+n]),dtype='<i2');del buf[:20+n];last_packet=time.monotonic();pipe.accept(raw,pos,receipt)
                if time.monotonic()-last_packet>10:raise RuntimeError('No USB audio packets for 10 seconds')
                if shutil.disk_usage(BASE).free<FREE_MIN:raise RuntimeError('Low disk space: shadow service stopped to protect production recorder')
                status();comp.maybe(pipe.events)
            r['status']='stopped_by_user' if stopping else 'completed'
    except Exception as exc:r['status']='failed';r['error']=str(exc);exitcode=1;print('ERROR:',exc,flush=True)
    finally:
        if proc is not None:
            proc.terminate()
            try:proc.wait(timeout=3)
            except subprocess.TimeoutExpired:proc.kill();proc.wait()
        try:pipe.flush(True)
        except Exception as exc:r['final_flush_error']=str(exc);r['status']='failed';exitcode=1
        status(True);lock.close()
        print('REPORT:',run/'report.json',flush=True)
        if args.minutes is not None:
            subprocess.run(['/usr/bin/open','-R',str(run/'report.json')],check=False)
    return exitcode

def command(cmd,check=True):return subprocess.run(cmd,check=check,capture_output=True,text=True)
def target():return f'gui/{os.getuid()}/{LABEL}'
def install(args):
    if sys.platform!='darwin':raise SystemExit('Installer requires macOS')
    os.umask(0o077)
    if command(['/bin/launchctl','print',target()],False).returncode==0:raise SystemExit('BarkPrint v0.4 service already loaded; stop it before reinstalling')
    BASE.mkdir(mode=0o700,exist_ok=True);PLIST.parent.mkdir(parents=True,exist_ok=True)
    with (BASE/'service.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise SystemExit('Stop the foreground BarkPrint v0.4 first')
        ref=args.reference or REF_DEFAULT;digest=sha(ref)
        if args.reference is None and digest!=REF_SHA:raise SystemExit('Reference SHA256 differs from successful v0.3 pilot')
        load_reference(ref)
        if shutil.disk_usage(BASE).free<FREE_MIN:raise SystemExit('Less than 10 GiB free; installation aborted')
        with __import__('tempfile').TemporaryDirectory(dir=BASE) as d:
            stage=Path(d);(stage/'capture.swift').write_text(SWIFT)
            build=command(['/usr/bin/xcrun','swiftc',str(stage/'capture.swift'),'-o',str(stage/'capture')],False)
            (BASE/'compile.log').write_text(build.stdout+build.stderr)
            if build.returncode:raise SystemExit('Compilation failed: '+str(BASE/'compile.log'))
            shutil.copy2(ref,stage/'reference.npz');shutil.copy2(Path(__file__).resolve(),stage/'barkprint-v04.py')
            for name in ('reference.npz','barkprint-v04.py','capture.swift','capture'):os.replace(stage/name,BASE/name)
        atomic_json(BASE/'config.json',{'uid':UID,'reference_sha256':digest,'capture_sha256':sha(BASE/'capture'),'audit':not args.no_audit})
        plist={'Label':LABEL,'ProgramArguments':[sys.executable,str(BASE/'barkprint-v04.py'),'--run'],'RunAtLoad':True,'KeepAlive':True,'ThrottleInterval':60,'WorkingDirectory':str(BASE),'StandardOutPath':str(BASE/'service.stdout.log'),'StandardErrorPath':str(BASE/'service.stderr.log'),'EnvironmentVariables':{'OPENBLAS_NUM_THREADS':'1','OMP_NUM_THREADS':'1','VECLIB_MAXIMUM_THREADS':'1'}}
        tmp=PLIST.with_suffix('.plist.tmp');tmp.write_bytes(plistlib.dumps(plist));os.replace(tmp,PLIST)
    launched=time.time()
    command(['/bin/launchctl','enable',target()]);res=command(['/bin/launchctl','bootstrap',f'gui/{os.getuid()}',str(PLIST)],False)
    if res.returncode:raise SystemExit('LaunchAgent bootstrap failed: '+res.stderr+'; files retained in '+str(BASE))
    print('LaunchAgent loaded. Checking initial audio capture...',flush=True)
    status_path=BASE/'status.json'; latest=None
    deadline=time.monotonic()+25
    while time.monotonic()<deadline:
        try:
            r=json.loads(status_path.read_text())
            if dt.datetime.fromisoformat(r['started_utc']).timestamp()>=launched-1:
                latest=r
                if r.get('status')=='failed' or (r.get('status')=='running' and r.get('capture_seconds',0)>=4):break
        except (OSError,ValueError,KeyError):pass
        time.sleep(1)
    if latest and latest.get('status')=='running' and latest.get('capture_seconds',0)>=4:
        print('Initial microphone capture verified:',latest['capture_seconds'],'seconds; status:',status_path,flush=True)
    else:
        print('Initial capture NOT verified. Check status and service logs; launchd may retry. Existing recorder untouched.',flush=True)
    if latest:print(json.dumps(latest,indent=2));subprocess.run(['/usr/bin/open','-R',str(status_path)],check=False)
    else:subprocess.run(['/usr/bin/open',str(BASE)],check=False)

def stop_service():
    if sys.platform!='darwin':raise SystemExit('macOS only')
    command(['/bin/launchctl','disable',target()]);res=command(['/bin/launchctl','bootout',target()],False)
    if command(['/bin/launchctl','print',target()],False).returncode==0:raise SystemExit('Service remains loaded: '+res.stderr)
    print('BarkPrint v0.4 LaunchAgent disabled/unloaded; all files retained. Existing BarkMonitor untouched.')

def show_status():
    p=BASE/'status.json'
    if not p.exists():raise SystemExit('No service status yet. See '+str(BASE/'service.stderr.log'))
    r=json.loads(p.read_text());r['heartbeat_age_seconds']=round(time.time()-dt.datetime.fromisoformat(r['updated_utc']).timestamp(),2)
    print(json.dumps(r,indent=2));
    if sys.platform=='darwin':subprocess.run(['/usr/bin/open','-R',str(p)],check=False)

def v04test():
    live_selftest()
    import tempfile
    t=np.arange(RATE*4)/RATE; rows=[]
    for lab,hz in [('confirmed',520),('false_positive',240)]:
        x=.05*np.sin(2*np.pi*hz*t)*((t%1)<.5);f,l,s=extract(x)
        for _ in range(6):rows.append(dict(review=lab,features=f,levels=l,starts=s))
    m=fit(rows)
    with tempfile.TemporaryDirectory() as d:
        base=Path(d);run=base/'runs'/'test';run.mkdir(parents=True)
        r={k:0 for k in ('capture_frames','warmup_frames','scored_blocks','strong_windows','possible_windows','candidate_audio_files','candidate_audio_missing_windows','audit_files','audit_audio_missing','sample_discontinuities','invalid_sample_timestamps','clock_discontinuities','max_callback_clock_delta_seconds','max_processing_seconds')}
        store=Store(base,run,0,10**8);p=Pipeline(m,store,r,False)
        t=np.arange(SR*24)/SR;raw=(1500*np.sin(2*np.pi*520*t)*((t%1)<.5)).astype(np.int16)
        origin=time.time()-24
        for i in range(0,len(raw),12000):p.accept(raw[i:i+12000],i,origin+(i+12000)/SR)
        p.flush(True)
        assert r['capture_frames']==len(raw) and r['sample_discontinuities']==0 and r['candidate_audio_files']>0
        es=list(p.events);assert es and all(e['audio'] and sha(run/e['audio'])==e['sha256'] for e in es)
        assert len({(e['segment'],e['epoch_approx']) for e in es})==len(es)
        for e in es:
            with wave.open(str(run/e['audio']),'rb') as w:assert 0<=e['audio_offset_seconds']<=w.getnframes()/SR-.5+1e-8
        assert timeline(es)['episode_count']>=1
        assert union_seconds([(0,.5),(.25,.75),(1,1.5)])==1.25
        p.accept(raw[:12000],len(raw)+100,origin+24.25);assert r['sample_discontinuities']==1 and p.segment==1
        store.daily_max=0;assert store.save(raw[:12000],origin,'test','budget')[2]=='daily_audio_budget'
        print('PASS: chunked capture replay, context audio hashes/offsets, overlap accounting, gap segmentation, disk budget')

def main():
    a=argparse.ArgumentParser(description=__doc__);g=a.add_mutually_exclusive_group(required=True)
    for flag in ('install','run','status','stop','self-test'):g.add_argument('--'+flag,action='store_true')
    a.add_argument('--reference',type=Path);a.add_argument('--no-audit',action='store_true');a.add_argument('--minutes',type=float)
    args=a.parse_args()
    if args.minutes is not None and (not args.run or not 0<args.minutes<=60):a.error('--minutes is only for a foreground --run, >0 and <=60')
    if args.self_test:v04test()
    elif args.install:install(args)
    elif args.run:sys.exit(service(args))
    elif args.status:show_status()
    elif args.stop:stop_service()
if __name__=='__main__':main()
