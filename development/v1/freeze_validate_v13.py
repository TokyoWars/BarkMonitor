#!/usr/bin/env python3
"""Freeze selected v1.2 ensemble, then evaluate reserved recordings once.
Local research only; original audio, production settings and installed files unchanged.
"""
import hashlib,json,time,math,os
from pathlib import Path
from collections import Counter
import numpy as np
import tensorflow as tf
import episode_review as er
from context_experiment import snapshot,ts,Session,SESSION,CLIP,assert_separated
from yamnet_common import selection,tree_hash,home,private,write_json
from frozen_features import extract,fit_model
from recording_eval_v12 import ranking,scalar_rows
from recording_classifier import evaluate

SPECS=(('raw_embeddings','linear'),('filtered_embeddings','linear'),('signature','linear'),('combined','hard_negative'))
LOW,HIGH=.05,.95 # unchanged across all three ensemble folds in v1.2
GUARD=120

def reserved_inventory(root,snap):
    exposed=set(json.loads(snap['upgrade-v082.json'])['exposed'])
    reviews={}
    for line in snap['reviews-v02.jsonl'].splitlines():
        try:
            r=json.loads(line);reviews[(r['session'],r['name'])]=r['status']
        except (KeyError,ValueError,TypeError):continue
    out=[];excluded=Counter()
    for p in sorted(root.iterdir()):
        if not SESSION.fullmatch(p.name) or p.is_symlink() or not p.is_dir():continue
        rows,ok=er.scan_rows(p/'events.csv')
        if not ok:continue
        s=Session(p);s.events=rows;closed,_=s.clips()
        counts=Counter(c['name'] for c in closed)
        hits,_,_,_,_=er.timeline(p)
        for c in closed:
            n=c['name'];cid=p.name+'/'+n
            if c['kind']!='candidate' or cid in exposed or int(hashlib.sha256(('v082-blind:'+cid).encode()).hexdigest(),16)%5!=0:continue
            if counts[n]!=1 or not CLIP.fullmatch(n) or not er.safe_file(p/n):excluded['invalid']+=1;continue
            a,b=ts(c['start']),ts(c['end'])
            if a is None or b is None or not 0<b-a<=er.MAX_CLIP or not er.HEX.fullmatch(c['sha256'].lower()):excluded['invalid_or_long']+=1;continue
            review=reviews.get((p.name,n),'unreviewed')
            if review not in ('confirmed','false_positive'):excluded['unlabeled']+=1;continue
            out.append(dict(cid=cid,session=p.name,name=n,start=a,end=b,sha256=c['sha256'].lower(),review=review,apple_peak=max((z for x,y,z in hits if x<b and y>a),default=None)))
    return out,dict(excluded)

def scores(models,rows):
    values=[]
    for m in models:
        x=np.asarray([r[m['key']] for r in rows],dtype=np.float64)
        x=np.clip((x-np.asarray(m['mean']))/np.asarray(m['scale']),-8,8)
        x=np.column_stack([x,np.ones(len(x))])
        z=x@np.asarray(m['weights'])
        values.append(1-1/(1+np.exp(-np.clip(z,-40,40))))
    return np.mean(values,axis=0)

def main():
    root=Path.home()/'BarkMonitor';snap=snapshot(root);v,path,_=selection()
    if tree_hash(path)!=v['model_sha256']:raise ValueError('Model mismatch')
    tf.config.threading.set_intra_op_parallelism_threads(2);tf.config.threading.set_inter_op_parallelism_threads(1)
    folder=private(home()/'frozen-v13');frozen=folder/'ensemble.json';report=folder/'validation.json'
    if frozen.exists() or report.exists():raise ValueError('A frozen candidate already exists; do not repeatedly tune against reserved results')
    dev,_=er.inventory(root);dev=[c for c in dev if c['review'] in ('confirmed','false_positive')]
    held,excluded=reserved_inventory(root,snap)
    # Eliminate temporally adjacent development clips before fitting. No reserved audio scores used.
    train=[c for c in dev if all(c['end']+GUARD<h['start'] or h['end']+GUARD<c['start'] for h in held)]
    if not held or min(sum(c['review']==k for c in held) for k in ('confirmed','false_positive'))<5:raise ValueError('Insufficient reviewed reserved recordings; collect blind labels first')
    if min(sum(c['review']==k for c in train) for k in ('confirmed','false_positive'))<20:raise ValueError('Insufficient separated training recordings')
    rows,skipped=extract(root,train,v['model_sha256'])
    models=[fit_model(rows,k,m) for k,m in SPECS]
    artifact=dict(version='1.3-frozen',models=models,low=LOW,high=HIGH,yamnet_sha256=v['model_sha256'],training_count=len(rows),training_ids_sha256=hashlib.sha256(json.dumps(sorted(r['cid'] for r in rows)).encode()).hexdigest(),feature_source_sha256=hashlib.sha256(Path(__file__).with_name('frozen_features.py').read_bytes()).hexdigest(),activation_allowed=False)
    if snapshot(root)!=snap:raise ValueError('Metadata changed before freeze')
    write_json(frozen,artifact);digest=hashlib.sha256(frozen.read_bytes()).hexdigest()
    test,skipped_held=extract(root,held,v['model_sha256']);assert_separated(rows,test)
    if min(sum(r['y']==y for r in test) for y in (0,1))<5:raise ValueError('Insufficient verified holdout after extraction')
    if snapshot(root)!=snap or tree_hash(path)!=v['model_sha256']:raise ValueError('Metadata or model changed')
    pred=scores(artifact['models'],test);m=evaluate(scalar_rows(test,pred),LOW,HIGH)
    # Zero misses does not establish 99% retention; binomial bound assumes independent samples.
    n=m['bark_recordings'];lower=0.05**(1/n) if not m['bark_sent_to_noise'] else None
    result=dict(experiment='v1.3-frozen-reserved',model_sha256=digest,training_count=len(rows),training_near_reserved_excluded=len(dev)-len(train),reserved_count=len(test),reserved_exclusions=excluded,training_skipped=skipped,reserved_skipped=skipped_held,metrics=m,ranking={str(f):ranking(test,pred,f) for f in (.25,.5,.75)},apple_ranking={str(f):ranking(test,np.array([r['apple'] for r in test]),f) for f in (.25,.5,.75)},zero_miss_one_sided_95_lower_bound_assuming_independence=lower,activation_allowed=False,notes=['Reserved partition by original hash rule; prior exposure beyond manifest cannot be independently verified.','120-second guard across partitions; correlated clips may remain within holdout.','Thresholds fixed from v1.2 before reserved inference.','No suppression or production installation; evidence unchanged.','Clip-level labels do not prove duration or source.'])
    write_json(report,result);print(json.dumps(result,indent=2,allow_nan=False))
if __name__=='__main__':main()
