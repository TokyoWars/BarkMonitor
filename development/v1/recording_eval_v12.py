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

def fit_predict(train,test,key,method):
    x=np.asarray([r[key] for r in train],dtype=np.float64)
    z=np.asarray([r[key] for r in test],dtype=np.float64)
    y=np.asarray([r['y'] for r in train],dtype=float)
    if method=='forest':
        t=forest_fit(x.tolist(),y.astype(int).tolist(),return_trees=True)
        return np.array([1-forest_probability(t,v) for v in z])
    mu=x.mean(0);sd=np.maximum(x.std(0),.01)
    x=np.clip((x-mu)/sd,-8,8);z=np.clip((z-mu)/sd,-8,8)
    x=np.column_stack([x,np.ones(len(x))]);z=np.column_stack([z,np.ones(len(z))])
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
    return 1-sigmoid(z@w)

FAMILIES={
 'raw_class_forest':('raw_classes','forest'),
 'raw_embedding_linear':('raw_embeddings','linear'),
 'filtered_embedding_linear':('filtered_embeddings','linear'),
 'signature_linear':('signature','linear'),
 'combined_linear':('combined','linear'),
 'combined_hard_negative':('combined','hard_negative'),
}
def predictions(train,test):
    assert_separated(train,test)
    p={n:fit_predict(train,test,*spec) for n,spec in FAMILIES.items()}
    p['ensemble']=np.mean([p[n] for n in ('raw_embedding_linear','filtered_embedding_linear','signature_linear','combined_hard_negative')],axis=0)
    p['apple_peak']=np.array([r['apple'] for r in test])
    return p

def scalar_rows(rows,scores):
    return [dict(r,scores=[float(s)] if np.isfinite(s) else []) for r,s in zip(rows,scores)]

def ranking(rows,scores,fraction):
    # Fixed review budget, never discard low-ranked files.
    order=sorted(range(len(rows)),key=lambda i:(-float(scores[i]) if np.isfinite(scores[i]) else 0,rows[i]['cid']))
    k=max(1,math.ceil(len(order)*fraction))
    b=sum(rows[i]['y']==0 for i in order[:k])
    return dict(reviewed=k,barks_found=b,noise_reviewed=k-b,total_barks=sum(r['y']==0 for r in rows),total=len(rows))

def cv(rows):
    folds,_=grouped_folds(rows,minimum=15);out=[]
    for i,test in enumerate(folds):
        train=[r for j,f in enumerate(folds) if i!=j for r in f]
        inner,_=grouped_folds(train,minimum=10)
        inner_rows=[];inner_scores={}
        for j,val in enumerate(inner):
            tr=[r for k,f in enumerate(inner) if k!=j for r in f]
            p=predictions(tr,val);inner_rows.extend(val)
            for n,v in p.items():inner_scores.setdefault(n,[]).extend(v.tolist())
        outer=predictions(train,test)
        # Policies tuned on inner predictions only; no test-label selection.
        policies={}
        for n,v in inner_scores.items():
            rr=scalar_rows(inner_rows,v);lo,hi=select_policy(rr)
            m=measure(rr,lo,hi)
            # A true abstention fallback: no noise routing if no safe useful policy.
            if m['bark_sent_to_noise'] or not m['noise_routed_to_noise']:lo=None
            policies[n]=(lo,hi,m)
        winner=max(policies,key=lambda n:(policies[n][2]['noise_routed_to_noise'] if policies[n][0] is not None else 0,policies[n][2]['likely_bark_precision'] or 0,-policies[n][2]['uncertain_fraction']))
        for n in list(outer)+['nested_selector']:
            actual=winner if n=='nested_selector' else n
            lo,hi,_=policies[actual];v=outer[actual]
            rr=scalar_rows(test,v)
            # If no safe threshold, map score zero to a tiny positive score, low=0.
            # Missing scores remain uncertain.
            if lo is None:
                rr=[dict(r,scores=[max(s,1e-12) for s in r['scores']]) for r in rr]
            m=measure(rr,0 if lo is None else lo,hi)
            out.append(dict(fold=i+1,family=n,selected=actual,low=lo,high=hi,metrics=m,ranking={str(f):ranking(test,v,f) for f in (.25,.5,.75)}))
    totals={}
    for f in out:
        t=totals.setdefault(f['family'],{'counts':Counter(),'rank':{}})
        for a,vals in f['metrics']['counts'].items():
            for k,n in vals.items():t['counts'][a,k]+=n
        for k,v in f['ranking'].items():t['rank'].setdefault(k,Counter()).update(v)
    result={}
    for n,t in totals.items():
        c=t['counts'];b=sum(c['bark',k] for k in ('likely_bark','uncertain','likely_noise'));o=sum(c['other',k] for k in ('likely_bark','uncertain','likely_noise'))
        p=c['bark','likely_bark']+c['other','likely_bark']
        result[n]=dict(bark=b,other=o,barks_routed_to_noise=c['bark','likely_noise'],bark_retained_percent=100*(1-c['bark','likely_noise']/b),noise_routed_percent=100*c['other','likely_noise']/o,likely_bark_precision_percent=100*c['bark','likely_bark']/p if p else None,uncertain_percent=100*(c['bark','uncertain']+c['other','uncertain'])/(b+o),counts={a:{k:c[a,k] for k in ('likely_bark','uncertain','likely_noise')} for a in ('bark','other')},ranking={k:dict(v,bark_found_percent=100*v['barks_found']/v['total_barks']) for k,v in t['rank'].items()})
    return result,out

def main():
    import tensorflow as tf
    start=time.monotonic();root=Path.home()/'BarkMonitor';snap=snapshot(root)
    v,path,_=selection()
    if tf.__version__!='2.16.2' or tree_hash(path)!=v['model_sha256']:raise ValueError('Unexpected runtime/model')
    tf.config.threading.set_intra_op_parallelism_threads(2);tf.config.threading.set_inter_op_parallelism_threads(1)
    model=tf.saved_model.load(str(path))
    with open(model.class_map_path().numpy().decode(),newline='') as f:labels=list(csv.DictReader(f))
    names={r['display_name']:int(r['index']) for r in labels}
    if len(labels)!=521:raise ValueError('Unexpected class map')
    dog=[names[n] for n in ('Dog','Bark','Yip','Howl','Bow-wow','Growling','Whimper (dog)')]
    bark=[names[n] for n in ('Bark','Bow-wow','Yip')]
    sos=butter(4,[250,4000],btype='bandpass',fs=16000,output='sos')
    clips,excluded=er.inventory(root);clips=[c for c in clips if c['review'] in ('confirmed','false_positive')]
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
    results,folds=cv(rows)
    if snapshot(root)!=snap or tree_hash(path)!=v['model_sha256']:raise ValueError('Metadata/model changed; discard results')
    print(json.dumps(dict(experiment='recording-level-v1.2',development_only=True,recordings=len(rows),excluded=dict(excluded),skipped=dict(skipped),results=results,folds=folds,elapsed_seconds=round(time.monotonic()-start,1),notes=['Existing reviewed development clips only; reserved partition excluded.','Grouped nested evaluation, no independent validation or production changes.','Ranking is a review budget, not recording suppression.','Raw and filtered overlapping segments may duplicate frames.','Hard negative reweighting uses training labels only.','Clip labels do not prove source or duration.']),allow_nan=False,indent=2))
if __name__=='__main__':main()
