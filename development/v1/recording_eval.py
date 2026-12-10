#!/usr/bin/env python3
"""BarkMonitor 1.1 recording-level development experiment.
Read verified, previously exposed clips only; no production writes or model deployment.
Outputs aggregate metrics only. Existing labels are development data, not blind validation.
"""
import sys, math, json, time, hashlib, csv
from pathlib import Path
from collections import Counter
import episode_review as er
from context_experiment import snapshot, grouped_folds, assert_separated, forest_fit, forest_probability
from yamnet_common import selection, tree_hash
from recording_classifier import experiment, evaluate

def measure(rows, lo, hi):
    return evaluate(rows,lo,hi)

def select_policy(rows):
    # Include abstention and thresholds suitable for low YAMNet scores.
    options=[]
    for lo in (0,.0001,.001,.003,.005,.01,.02,.05,.1,.2,.3):
        for hi in (.1,.2,.3,.5,.6,.8,.9,.95):
            if lo>=hi:continue
            m=measure(rows,lo,hi)
            if m['bark_recordings'] and m['other_recordings'] and not m['bark_sent_to_noise']:
                options.append((m['noise_routed_to_noise'],m['likely_bark_precision'] or 0,-m['uncertain_fraction'],-lo,hi,lo,m))
    if not options:return (0,.95)
    z=max(options,key=lambda z:z[:5]);return z[5],z[4]

def cross_validate(rows):
    folds,ng=grouped_folds(rows,minimum=15)
    out=[]
    for i,test in enumerate(folds):
        train=[r for j,f in enumerate(folds) if j!=i for r in f]
        assert_separated(train,test)
        for family in ('apple_peak','yamnet_dog','yamnet_bark','learned_clip'):
            def mapped(seq):
                return [dict(r,scores=r[family]) for r in seq]
            if family=='learned_clip':
                inner,_=grouped_folds(train,minimum=10)
                oof=[]
                for k,v in enumerate(inner):
                    fit=[r for j,f in enumerate(inner) if j!=k for r in f]
                    assert_separated(fit,v)
                    trees=forest_fit([r['features'] for r in fit],[r['y'] for r in fit],return_trees=True)
                    oof.extend(dict(r,scores=[1-forest_probability(trees,r['features'])]) for r in v)
                tr=oof
                trees=forest_fit([r['features'] for r in train],[r['y'] for r in train],return_trees=True)
                te=[dict(r,scores=[1-forest_probability(trees,r['features'])]) for r in test]
            else:tr,te=mapped(train),mapped(test)
            lo,hi=select_policy(tr)
            out.append(dict(fold=i+1,family=family,low=lo,high=hi,metrics=measure(te,lo,hi)))
    totals={}
    for f in out:
        c=totals.setdefault(f['family'],Counter())
        for label,values in f['metrics']['counts'].items():
            for pred,n in values.items():c[label,pred]+=n
    result={}
    for family,c in totals.items():
        b=sum(c['bark',k] for k in ('likely_bark','uncertain','likely_noise'))
        n=sum(c['other',k] for k in ('likely_bark','uncertain','likely_noise'))
        p=c['bark','likely_bark']+c['other','likely_bark']
        result[family]=dict(bark=b,other=n,barks_routed_to_noise=c['bark','likely_noise'],bark_retained_percent=round(100*(1-c['bark','likely_noise']/b),2),noise_routed_percent=round(100*c['other','likely_noise']/n,2),likely_bark_precision_percent=round(100*c['bark','likely_bark']/p,2) if p else None,uncertain_percent=round(100*(c['bark','uncertain']+c['other','uncertain'])/(b+n),2),counts={a:{k:c[a,k] for k in ('likely_bark','uncertain','likely_noise')} for a in ('bark','other')})
    return result,out

def main():
    import numpy as np
    import tensorflow as tf
    from scipy.signal import resample_poly
    root=Path.home()/'BarkMonitor'
    start=time.monotonic()
    snap=snapshot(root)
    v,path,_=selection()
    if tf.__version__!='2.16.2' or tree_hash(path)!=v['model_sha256']:raise ValueError('Unexpected runtime/model')
    tf.config.threading.set_intra_op_parallelism_threads(2)
    tf.config.threading.set_inter_op_parallelism_threads(1)
    model=tf.saved_model.load(str(path))
    with open(model.class_map_path().numpy().decode(),newline='') as f:labels=list(csv.DictReader(f))
    names={r['display_name']:int(r['index']) for r in labels}
    dog=[names[n] for n in ('Dog','Bark','Yip','Howl','Bow-wow','Growling','Whimper (dog)')]
    bark=[names[n] for n in ('Bark','Bow-wow','Yip')]
    if len(labels)!=521:raise ValueError('Unexpected class map')
    clips,excluded=er.inventory(root)
    # inventory excludes blind clips; never display or analyze them here.
    clips=[c for c in clips if c['review'] in ('confirmed','false_positive')]
    rows=[];skipped=Counter()
    for i,c in enumerate(clips):
        ds=[];bs=[];allframes=[]
        def infer(buf):
            a=resample_poly(np.frombuffer(buf,dtype='<i2').astype(np.float32)/32768.,1,3).astype(np.float32)
            if len(a)<15600:a=np.pad(a,(0,15600-len(a)))
            s,_,_=model(tf.convert_to_tensor(a));s=s.numpy()
            if s.ndim!=2 or s.shape[1]!=521 or not np.isfinite(s).all() or (s<0).any() or (s>1).any():raise RuntimeError('Invalid model output')
            ds.extend(s[:,dog].max(axis=1).tolist());bs.extend(s[:,bark].max(axis=1).tolist())
            allframes.append(s)
            return float(s[:,dog].max())
        try:
            er.analyze(root/c['session']/c['name'],c,infer)
        except (ValueError,OSError,EOFError,er.wave.Error):
            skipped['unverified_or_unsupported']+=1;continue
        # Pool all class activations, including competing noise classes.
        mat=np.concatenate(allframes,axis=0)
        feat=np.concatenate([mat.max(axis=0),mat.mean(axis=0),np.quantile(mat,.9,axis=0),[c['apple_peak'] or 0,len(ds),c['end']-c['start']]]).tolist()
        rows.append(dict(cid=c['cid'],recording=c['cid'],start=c['start'],end=c['end'],y=int(c['review']=='false_positive'),label='other' if c['review']=='false_positive' else 'bark',apple_peak=[] if c['apple_peak'] is None else [c['apple_peak']],yamnet_dog=ds,yamnet_bark=bs,features=feat))
        if (i+1)%10==0:print('Processed %d/%d reviewed recordings'%(i+1,len(clips)),file=sys.stderr,flush=True)
    results,folds=cross_validate(rows)
    if snapshot(root)!=snap or tree_hash(path)!=v['model_sha256']:raise ValueError('Metadata/model changed; discard results')
    print(json.dumps(dict(experiment='recording-level-v1.1',development_only=True,recordings=len(rows),excluded=dict(excluded),skipped=dict(skipped),results=results,folds=folds,elapsed_seconds=round(time.monotonic()-start,1),notes=['Previously reviewed recordings only; reserved partition excluded.','Grouped outer folds; learned classifier tuned on inner out-of-fold scores.','No evidence suppression, no production changes.','Clip labels do not prove duration or source.','Overlapping inference segments duplicate some frames; scores are not probabilities.']),allow_nan=False,indent=2))
if __name__=='__main__':main()
