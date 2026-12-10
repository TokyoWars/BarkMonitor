"""Bounded review-only ensemble scoring for the existing episode review job."""
import hashlib,json,time,math
from collections import Counter
from pathlib import Path
import episode_review as er
from yamnet_common import home,write_json
MODEL_HASH='f6c4e63b3852739da14083731ae8e46629546dfd51ebcf7a946e583c321a009b'
def artifact_path():return home()/'frozen-v13'/'ensemble.json'
def artifact():
    p=artifact_path()
    if p.is_symlink() or not p.is_file() or p.stat().st_size>8*1024*1024:raise ValueError('Missing frozen model')
    raw=p.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=MODEL_HASH:raise ValueError('Frozen model fingerprint mismatch')
    a=json.loads(raw)
    if a['version']!='1.3-frozen' or a['activation_allowed'] is not False or a['low']!=.05 or a['high']!=.95:raise ValueError('Unexpected model policy')
    if hashlib.sha256(Path(__file__).with_name('frozen_features.py').read_bytes()).hexdigest()!=a['feature_source_sha256']:raise ValueError('Feature source mismatch')
    return a
def run(root,folder,model_hash):
    import numpy as np
    from frozen_features import extract
    from freeze_validate_v13 import scores
    a=artifact()
    if model_hash!=a['yamnet_sha256']:raise ValueError('YAMNet model mismatch')
    clips,_=er.inventory(root);index=folder/'ensemble-latest.json'
    old={}
    if er.safe_file(index) and index.stat().st_size<=16*1024*1024:
        try:
            v=json.loads(index.read_text())
            if v.get('model')==MODEL_HASH:old=v['clips']
        except (ValueError,KeyError,TypeError):pass
    items={};pending=[]
    for c in clips:
        v=old.get(c['cid'],{})
        sig=er.file_sig(root/c['session']/c['name'])
        if v.get('sha256')==c['sha256'] and v.get('stat')==sig and v.get('apple_peak')==c['apple_peak'] and isinstance(v.get('score'),(int,float)) and 0<=v['score']<=1:items[c['cid']]=v
        else:pending.append(c)
    selected=[];seconds=0
    for c in sorted(pending,key=lambda c:(c['review'] in ('confirmed','false_positive'),-c['start'])):
        if len(selected)>=12 or seconds+c['end']-c['start']>900:continue
        selected.append(c);seconds+=c['end']-c['start']
    if selected:
        sigs={c['cid']:er.file_sig(root/c['session']/c['name']) for c in selected}
        rows,skipped=extract(root,selected,model_hash)
        if rows:
            pred=scores(a['models'],rows)
            byid={c['cid']:c for c in selected}
            for row,s in zip(rows,pred):
                c=byid[row['cid']];s=float(s)
                if not math.isfinite(s) or not 0<=s<=1:raise ValueError('Invalid ensemble score')
                if er.file_sig(root/c['session']/c['name'])!=sigs[c['cid']]:continue
                items[c['cid']]=dict(sha256=c['sha256'],stat=sigs[c['cid']],apple_peak=c['apple_peak'],score=s,category='Likely noise' if s<=.05 else 'Likely bark' if s>=.95 else 'Uncertain')
    else:skipped={}
    detail=dict(model=MODEL_HASH,generated=time.time(),clips=items,shadow_only=True)
    if len(json.dumps(detail))>16*1024*1024:raise ValueError('Ensemble index too large')
    write_json(index,detail)
    return dict(indexed=len(clips),scored=len(items),attempted=len(selected),skipped=skipped,categories=dict(Counter(v['category'] for v in items.values())),shadow_only=True)
