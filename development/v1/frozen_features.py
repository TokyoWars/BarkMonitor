#!/usr/bin/env python3
"""V1.2 offline grouped comparison. No production writes, no reserved clips."""
import csv,json,time,sys,math
from pathlib import Path
from collections import Counter
import numpy as np
import episode_review as er
from context_experiment import snapshot,grouped_folds,assert_separated,forest_fit,forest_probability
from yamnet_common import selection,tree_hash
from recording_eval import select_policy,measure
from scipy.signal import resample_poly,butter,sosfilt
from scipy.optimize import minimize

def pool(a):
    return np.concatenate([a.mean(0),a.max(0),np.quantile(a,.9,axis=0),a.std(0)])

def fit_model(train,key,method):
    x=np.asarray([r[key] for r in train],dtype=np.float64)
    y=np.asarray([r['y'] for r in train],dtype=float)
    mu=x.mean(0);sd=np.maximum(x.std(0),.01)
    x=np.clip((x-mu)/sd,-8,8)
    x=np.column_stack([x,np.ones(len(x))])
    weights=np.where(y==1,len(y)/(2*y.sum()),len(y)/(2*(1-y).sum()))
    def sigmoid(v):return 1/(1+np.exp(-np.clip(v,-40,40)))
    def solve(weights):
        def obj(w):
            a=x@w;p=sigmoid(a)
            loss=np.mean(weights*(np.logaddexp(0,a)-y*a))+.05*np.dot(w[:-1],w[:-1])
            grad=x.T@(weights*(p-y))/len(y);grad[:-1]+=.1*w[:-1]
            return loss,grad
        r=minimize(obj,np.zeros(x.shape[1]),jac=True,method='L-BFGS-B',options={'maxiter':300})
        if not r.success:raise RuntimeError('Linear fit failed: '+str(r.message))
        return r.x
    w=solve(weights)
    if method=='hard_negative':
        # Training-only reweighting of noise with high predicted bark score.
        weights=weights*np.where(y==1,1+2*(1-sigmoid(x@w)),1)
        w=solve(weights)
    return dict(key=key,mean=mu.tolist(),scale=sd.tolist(),weights=w.tolist())
def extract(root, clips, model_expected):
    import tensorflow as tf
    
    v,path,_=selection()
    if tf.__version__!='2.16.2' or v['model_sha256']!=model_expected or tree_hash(path)!=model_expected:raise ValueError('Unexpected runtime/model')
    model=tf.saved_model.load(str(path))
    with open(model.class_map_path().numpy().decode(),newline='') as f:labels=list(csv.DictReader(f))
    names={r['display_name']:int(r['index']) for r in labels}
    if len(labels)!=521:raise ValueError('Unexpected class map')
    dog=[names[n] for n in ('Dog','Bark','Yip','Howl','Bow-wow','Growling','Whimper (dog)')]
    bark=[names[n] for n in ('Bark','Bow-wow','Yip')]
    sos=butter(4,[250,4000],btype='bandpass',fs=16000,output='sos')
    rows=[];skipped=Counter()
    def predict(a):
        if len(a)<15600:a=np.pad(a,(0,15600-len(a)))
        s,e,_=model(tf.convert_to_tensor(a.astype(np.float32)));s=s.numpy();e=e.numpy()
        if s.ndim!=2 or s.shape[1]!=521 or e.ndim!=2 or e.shape[1]!=1024 or len(s)!=len(e) or not np.isfinite(s).all() or not np.isfinite(e).all() or (s<0).any() or (s>1).any():raise RuntimeError('Invalid inference')
        return s,e
    for i,c in enumerate(clips):
        raw=[];emb=[];filt=[];signature=[]
        def infer(buf):
            a=resample_poly(np.frombuffer(buf,dtype='<i2').astype(np.float32)/32768.,1,3)
            s,e=predict(a);raw.append(s);emb.append(e)
            b=sosfilt(sos,a);rms=np.sqrt(np.mean(b*b))
            gain=min(12,.04/max(rms,1e-8))
            fs,fe=predict(np.clip(b*gain,-1,1));filt.append(fe)
            # Peak-oriented signatures for short sounds; retain both raw and filtered features.
            for signal in (a,b):
                for off in range(0,max(1,len(signal)-4000+1),4000):
                    frame=signal[off:off+4000]
                    if len(frame)<4000:continue
                    p=np.abs(np.fft.rfft(frame*np.hanning(len(frame))))**2
                    freqs=np.fft.rfftfreq(len(frame),1/16000);total=max(p.sum(),1e-12)
                    bands=[p[(freqs>=lo)&(freqs<hi)].sum()/total for lo,hi in zip((0,250,500,1000,2000,4000),(250,500,1000,2000,4000,8001))]
                    rms0=np.sqrt(np.mean(frame**2));signature.append([*bands,np.log10(max(rms0,1e-8)),np.max(np.abs(frame))/max(rms0,1e-8),np.mean(np.signbit(frame[1:])!=np.signbit(frame[:-1]))])
            return float(s[:,dog].max())
        try:er.analyze(root/c['session']/c['name'],c,infer)
        except (ValueError,OSError,EOFError,er.wave.Error):skipped['unverified_or_unsupported']+=1;continue
        if not signature:skipped['short_signature']+=1;continue
        r=np.concatenate(raw);e=np.concatenate(emb);f=np.concatenate(filt)
        a=np.asarray(signature)
        # Use local maxima and top-k patch embeddings so quiet padding cannot dominate.
        k=min(5,len(r));idx=np.argsort(r[:,bark].max(1))[-k:]
        rc=pool(r);re=np.concatenate([pool(e),e[idx].mean(0)])
        fe=pool(f);sg=pool(a)
        apple=c['apple_peak'] if c['apple_peak'] is not None else float('nan')
        combined=np.concatenate([rc,re,fe,sg,[0 if not np.isfinite(apple) else apple,float(np.isfinite(apple))]])
        rows.append(dict(cid=c['cid'],recording=c['cid'],start=c['start'],end=c['end'],y=int(c['review']=='false_positive'),label='other' if c['review']=='false_positive' else 'bark',apple=apple,raw_classes=rc,raw_embeddings=re,filtered_embeddings=fe,signature=sg,combined=combined))
        if (i+1)%10==0:print('Processed %d/%d'%(i+1,len(clips)),file=sys.stderr,flush=True)
    return rows,dict(skipped)
