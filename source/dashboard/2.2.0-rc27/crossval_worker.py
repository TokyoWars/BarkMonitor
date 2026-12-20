"""RC23: grouped cross-validation. No production or evidence writes."""
import collections, hashlib, io, json, math, os, shutil, time, wave
from pathlib import Path
ALGORITHM='v05-rc23-groupcv-v1'
REPORT='rc23-cross-validation-report.json'
RATE=48000
CUTOFF=1797460150 # post frozen baseline, 2026-12-16 22:29:10 UTC
THRESHOLD=.15
THRESHOLDS=(0.,.025,.05,.075,.1,.12,.15,.18,.2)

def held_group(start):
    return int(hashlib.sha256(('rc21-holdout-halfhour-v1:'+str(int(start//1800))).encode()).hexdigest(),16)%3==0

def calibration_group(start):
    # RC21's previously disclosed holdout remains a retrospective recheck,
    # never used for calibration or training. A separate hash assigns calibration.
    return not held_group(start) and int(hashlib.sha256(('rc22-calibration-halfhour-v1:'+str(int(start//1800))).encode()).hexdigest(),16)%3==0

def curve(rows):
    out=[]
    for name,j in (('baseline',1),('candidate',2)):
        for threshold in THRESHOLDS:
            t=[x for x in rows if x[0]=='T'];n=[x for x in rows if x[0]=='N']
            out.append({'model':name,'threshold':threshold,'targets':len(t),'detected':sum(x[j]>=threshold for x in t),'noise':len(n),'false_positives':sum(x[j]>=threshold for x in n)})
    return out

def choose(rows):
    # Select using calibration only, require sampling from >=3 independent time
    # groups per class, never increase false positives over baseline .15.
    points=curve(rows)
    current=next(x for x in points if x['model']=='baseline' and x['threshold']==THRESHOLD)
    if current['targets']<8 or current['noise']<20 or any(len({x[3] for x in rows if x[0]==k})<3 for k in ('T','N')):
        return dict(current,reason='insufficient_calibration_support')
    feasible=[p for p in points if p['false_positives']<=current['false_positives']]
    best=max(feasible,key=lambda p:(p['detected'],-p['false_positives'],p['model']=='baseline',-abs(p['threshold']-THRESHOLD)))
    return dict(best,reason='calibration_only_no_added_false_positives')

def extract_windows(pcm,extract,region=None):
    import numpy as np
    from scipy import signal
    n=len(pcm); block=4*RATE;hop=RATE//4
    starts=list(range(0,max(0,n-block+1),2*RATE));tail=((n-block)//hop)*hop
    if tail>=0 and (not starts or tail>starts[-1]):starts.append(tail)
    rows={}
    for base in starts:
        if region is not None and (base+4*RATE<=region[0] or base+RATE+RATE//2>=region[1]):continue
        f,levels,t=extract(signal.resample_poly(pcm[base:base+block].astype(np.float32)/32768,1,3))
        for i,a in enumerate(t):
            pos=base+round(float(a)*RATE)
            if 2<a+.5<=4+1e-7 and pos+RATE//2<=n and (region is None or region[0]<=pos and pos+RATE//2<=region[1]):rows.setdefault(pos,(f[i],levels[i]))
    pos=np.array(sorted(rows),dtype=np.int64)
    return pos,np.array([rows[x][0] for x in pos],dtype=np.float32).reshape(-1,64),np.array([rows[x][1] for x in pos])

def margins(f,model):
    import numpy as np
    from scipy.spatial.distance import cdist
    mu,sd,banks=model;x=np.clip((f-mu)/sd,-8,8)
    def dist(k):
        v=np.stack([cdist(x,a).min(axis=1) for a in banks[k]],axis=1)
        return np.partition(v,2,axis=1)[:,:3].mean(axis=1)
    n=dist('N');t=dist('T')
    if 'O' in banks:t=np.minimum(t,dist('O'))
    return (n-t)/(n+t+1e-9)

def select_train(d,r,label,pos,features,levels,old,active=False):
    import numpy as np
    marks=[]
    if not active:
        notes=r.get('notes','')
        if notes.startswith(d.V_SOUND_PREFIX):
            d.v_check_sound_events(notes,r['end']-r['start'])
            marks=[(int(x.split('=')[0])*RATE//10,x.split('=')[1]) for x in notes.split('\n',1)[0][len(d.V_SOUND_PREFIX):-1].split(';')]
    if active:
        a,b=r['excerpt_start_frame'],r['excerpt_end_frame']
        if not all(type(x) is int for x in (a,b)) or not 0<=a<b or b-a>3*RATE:raise ValueError('Invalid excerpt bounds')
        ix=np.flatnonzero((pos>=a)&(pos+RATE//2<=b))
    else:ix=np.arange(len(pos))
    result={}
    # Explicit target markers anchor event windows. Never infer negatives from
    # background of a target recording or treat other dogs as environmental noise.
    target=[p for p,k in marks if k=='target']
    ambiguous=any(k in ('target','other_dog','unsure_dog') for p,k in marks)
    if target:
        chosen=sorted({i for p in target for i in ix if pos[i]<=p+RATE//4 and pos[i]+RATE//2>=p})
        if chosen:result['T']=features[chosen][:96]
    elif label=='T' and not ambiguous and len(ix) and (active or r.get('provenance',{}).get('suggested_decision')!='no'):
        # Weak positive bag: keep only strongest few nominated windows; do not
        # label the whole clip or excerpt as barking. Include one loud window
        # to avoid copying the frozen detector's mistakes exclusively.
        rank=ix[np.argsort(old[ix])[-min(4,len(ix)):]]
        loud=ix[np.argmax(levels[ix])]
        result['T']=features[np.unique(np.r_[rank,loud])]
    if label=='N' and not ambiguous and len(ix):
        # Hard negatives plus temporal coverage, bounded per clip.
        hard=ix[np.argsort(old[ix])[-min(16,len(ix)):]]
        spread=ix[np.linspace(0,len(ix)-1,min(16,len(ix)),dtype=int)]
        result['N']=features[np.unique(np.r_[hard,spread])]
    return result

def train(groups):
    import numpy as np
    if any(len(groups[k])<3 for k in ('T','N')):raise ValueError('Insufficient distinct episode groups')
    arrays={k:[np.concatenate(v)[:96] for _,v in sorted(groups[k].items())] for k in ('T','N')}
    joined=np.concatenate([a for k in arrays for a in arrays[k]])
    mu=joined.mean(0);sd=np.maximum(joined.std(0),1e-4)
    banks={k:[np.clip((a-mu)/sd,-8,8) for a in arrays[k]] for k in arrays}
    return mu,sd,banks

def count_scores(buckets,label,old,new=None):
    if label not in ('T','N','O'):return
    v=buckets.setdefault(label,{'clips':0,'baseline_strong':0})
    v['clips']+=1;v['baseline_strong']+=int(old>=THRESHOLD)
    if new is not None:v['candidate_strong']=v.get('candidate_strong',0)+int(new>=THRESHOLD)

FOLDS=5

def components(rows):
    # Connected components: identical content, same half-hour bin, or close
    # recording intervals. No duplicate or correlated interval can span folds.
    parents=list(range(len(rows)))
    def root(i):
        while parents[i]!=i:parents[i]=parents[parents[i]];i=parents[i]
        return i
    def join(i,j):
        a,b=root(i),root(j)
        if a!=b:parents[max(a,b)]=min(a,b)
    hashes={};bins={}
    for i,x in enumerate(rows):
        for key,table in ((x['sha256'],hashes),(int(x['start']//1800),bins)):
            if key in table:join(i,table[key])
            else:table[key]=i
    ordered=sorted(range(len(rows)),key=lambda i:rows[i]['start'])
    anchor=None;end=-float('inf')
    for i in ordered:
        x=rows[i]
        if anchor is not None and x['start']<=end+120:join(i,anchor)
        else:anchor=i
        end=max(end,x['end'])
    groups=collections.defaultdict(list)
    for i in range(len(rows)):groups[root(i)].append(i)
    return list(groups.values())

def assign_folds(rows,groups):
    # Label-stratified group allocation, deterministic, independent of scores.
    # Fold quality reported by label and group; weak folds are not silently used.
    totals={k:sum(x['eval'] and x['label']==k for x in rows) for k in ('T','N')}
    counts=[dict(T=0,N=0,n=0) for _ in range(FOLDS)]
    out={}
    def group_counts(g):
        return {k:sum(rows[i]['eval'] and rows[i]['label']==k for i in g) for k in ('T','N')}
    def weight(g):
        q=group_counts(g);return max(q[k]/max(1,totals[k]) for k in q)
    for g in sorted(groups,key=lambda v:(-weight(v),-len(v),min(rows[i]['start'] for i in v))):
        q=group_counts(g)
        # Minimize squared normalized count increase across each class and size.
        def cost(j):
            return sum(((counts[j][k]+q[k])**2-counts[j][k]**2)/max(1,totals[k])**2 for k in q)+.15*((counts[j]['n']+len(g))**2-counts[j]['n']**2)/max(1,len(rows))**2
        j=min(range(FOLDS),key=lambda x:(cost(x),counts[x]['n'],x))
        for i in g:out[i]=j
        for k in q:counts[j][k]+=q[k]
        counts[j]['n']+=len(g)
    return out

def build_groups(rows,indices):
    groups={k:collections.defaultdict(list) for k in ('T','N')};seen=set()
    for i in indices:
        x=rows[i]
        if x['sha256'] in seen:continue
        for k,vals in x['train'].items():groups[k][int(x['start']//300)].append(vals)
        if x['train']:seen.add(x['sha256'])
    return groups

def scope_curves(rows):
    return {k:curve([x for x in rows if x[4]==k]) for k in ('whole_clip','excerpt')}|{'combined':curve(rows)}

def select_cv(scopes,rows):
    baseline=next(v for v in scopes['combined'] if v['model']=='baseline' and v['threshold']==THRESHOLD)
    groups={k:len({x[3] for x in rows if x[0]==k}) for k in ('T','N')}
    if baseline['targets']<12 or baseline['noise']<30 or min(groups.values())<4:
        return dict(baseline,reason='insufficient_crossval_support')
    # Development scope gates prevent aggregate gains from hiding degradation
    # in whole clips or excerpts. Never add false positives in either scope.
    def feasible(p):
        for scope in ('whole_clip','excerpt'):
            v=next(x for x in scopes[scope] if x['model']==p['model'] and x['threshold']==p['threshold'])
            b=next(x for x in scopes[scope] if x['model']=='baseline' and x['threshold']==THRESHOLD)
            if v['false_positives']>b['false_positives'] or v['detected']<b['detected']:return False
        return True
    best=max((p for p in scopes['combined'] if feasible(p)),key=lambda p:(p['detected'],-p['false_positives'],p['model']=='baseline',-abs(p['threshold']-THRESHOLD)))
    return dict(best,reason='crossval_no_scope_regression')

def run(d,core,home,check_live=True):
    import numpy as np
    root=home/'BarkPrint-Development';m=d.historical_module();m.safe_private(root)
    job={'state':'running','operation':'rc23_crossval','started':d.iso(time.time()),'message':'Preparing grouped review snapshot'}
    r={'state':'running','algorithm':ALGORITHM,'baseline_sha256':d.SR_MODEL,'production_ready':False,'official_statistics_changed':False,'identity_validated':False,'started':job['started']}
    def publish():
        d.atomic_json(root/REPORT,r);d.atomic_json(root/'browser-training.json',job)
    def guard():
        if shutil.disk_usage(root).free<20*1024**3:raise ValueError('Disk reserve reached')
        if check_live:
            d.management_web.m.check_protection(home/'BarkMonitor')
            w=d.sr_health(home/'BarkPrint-Live')
            if not w or not w.get('fresh_running_report') or w.get('errors') or w.get('dropped_blocks') or w.get('audit_errors'):raise ValueError('Live capture unhealthy')
    try:
        guard();publish()
        dv=d.DogValidation(home/'BarkMonitor',home/'BarkPrint-Live')
        inv=dv.inventory(force=True,historical=True)
        if any(e.startswith(('Original session ','Original inventory:')) for e in dv.errors):raise ValueError('Original inventory incomplete')
        reviews=d.v_labels(dv.root)['reviews'];active=d.active_store(home)['labels']
        r.update(review_total=len(reviews),active_total=len(active),review_snapshot_sha256=hashlib.sha256(json.dumps(reviews,sort_keys=True).encode()).hexdigest(),active_snapshot_sha256=hashlib.sha256(json.dumps(active,sort_keys=True).encode()).hexdigest())
        reserved=d.merge(dv.historical_withheld+[(x['start']-120,x['end']+120) for x in inv.values() if d.sr_reserved(x)]+[(x['start']-120,x['end']+120) for x in reviews.values() if x.get('provenance',{}).get('queue_mode')=='independent'])
        def intersects(x,intervals):return any(a<x['end'] and b>x['start'] for a,b in intervals)
        entries=[];skip=collections.Counter()
        for a,records in ((False,reviews.values()),(True,active.values())):
            for v in records:
                x=inv.get(v['id'])
                if not x or x['sha256']!=v['sha256']:skip['unavailable_or_withheld']+=1;continue
                if intersects(x,reserved):skip['reserved']+=1;continue
                if v['label'] not in ('T','N'):skip['other_or_unsure']+=1;continue
                entries.append((dict(v,start=x['start'],end=x['end'],source=x['source']),a,x))
        def is_recheck(v,a,x):
            return not a and x['start']>=CUTOFF and held_group(x['start']) and x['source']!='shadow' and v.get('provenance',{}).get('queue_mode') not in ('suggested','independent')
        hold=[x for v,a,x in entries if is_recheck(v,a,x)]
        hold_guard=d.merge([(x['start']-120,x['end']+120) for x in hold])
        hold_hash={x['sha256'] for x in hold}
        baseline=core.load_model(home,d.SR_MODEL);dev=[];test=[];seen=set();seen_test=set();memory=0
        r.update(eligible=len(entries),completed=0,holdout_selected=len(hold),folds_completed=0)
        for i,(v,a,x) in enumerate(entries):
            if i%5==0:guard()
            is_test=is_recheck(v,a,x)
            if not is_test and (x['sha256'] in hold_hash or intersects(x,hold_guard) or (x['start']>=CUTOFF and held_group(x['start']))):skip['recheck_embargo']+=1;continue
            if x['sha256'] in (seen_test if is_test else seen):skip['duplicate_hash']+=1;continue
            try:
                raw=dv.verified(x)
                with wave.open(io.BytesIO(raw),'rb') as w:pcm=np.frombuffer(w.readframes(w.getnframes()),dtype='<i2')
            except (OSError,ValueError,EOFError,wave.Error):skip['verification_failed']+=1;continue
            region=(v['excerpt_start_frame'],v['excerpt_end_frame']) if a else None
            pos,f,levels=extract_windows(pcm,core.extract,region)
            if not len(pos):skip['unscorable']+=1;continue
            old=margins(f,baseline);score=float(old.max())
            # Development cross-validation uses all eligible time periods. The
            # frozen baseline may have seen pre-freeze examples; this is a
            # descriptive comparison, not independent baseline validation.
            # Model-selected whole suggestions are training-only; active
            # excerpts remain separately reported development comparisons.
            e={'sha256':x['sha256'],'start':x['start'],'end':x['end'],'label':v['label'],'f':f,'score':score,'scope':'excerpt' if a else 'whole_clip','eval':a or (x['source']!='shadow' and v.get('provenance',{}).get('queue_mode')!='suggested'),'train':{}}
            if is_test:test.append(e);seen_test.add(x['sha256'])
            else:
                e['train']=select_train(d,v,v['label'],pos,f,levels,old,a);dev.append(e);seen.add(x['sha256'])
            memory+=f.nbytes+sum(v.nbytes for v in e['train'].values())
            if memory>384*1024**2:raise ValueError('Offline feature memory limit reached')
            r['completed']=i+1
            if (i+1)%5==0:job['message']=f'Preparing grouped features {i+1}/{len(entries)}';publish()
        r.update(completed=len(entries),skipped=dict(skip),development_entries=len(dev),recheck_entries=len(test))
        groups=components(dev);folds=assign_folds(dev,groups);group_ids={i:j for j,g in enumerate(groups) for i in g}
        r['development_groups']=len(groups);r['pre_freeze_development_eval']=sum(x['eval'] and x['start']<CUTOFF for x in dev);oof=[];fold_summary=[]
        for fold in range(FOLDS):
            guard();job['message']=f'Training and testing group fold {fold+1}/{FOLDS}';publish()
            train_indices=[i for i in range(len(dev)) if folds[i]!=fold]
            ev=[i for i in range(len(dev)) if folds[i]==fold and dev[i]['eval']]
            bank=build_groups(dev,train_indices)
            model=train(bank)
            per={'fold':fold+1,'train_groups':len({group_ids[i] for i in train_indices}),'test_groups':len({group_ids[i] for i in ev}),'targets':0,'noise':0}
            for j,i in enumerate(ev):
                if j%10==0:guard()
                x=dev[i];oof.append((x['label'],x['score'],float(margins(x['f'],model).max()),group_ids[i],x['scope']));per['targets' if x['label']=='T' else 'noise']+=1
            fold_summary.append(per);r['folds_completed']=fold+1
        scopes=scope_curves(oof);selection=select_cv(scopes,oof)
        r.update(curves=scopes,selection=selection,fold_summary=fold_summary,cv_groups={k:len({x[3] for x in oof if x[0]==k}) for k in ('T','N')},prospective_validation_required=True)
        job['message']='Fitting final development candidate and rechecking prior held-out recordings';publish();guard()
        all_groups=build_groups(dev,range(len(dev)));model=train(all_groups)
        scores=[]
        for i,x in enumerate(test):
            if i%10==0:guard()
            scores.append((x['label'],x['score'],float(margins(x['f'],model).max()),int(x['start']//1800)))
        pts=curve(scores)
        r.update(recheck_baseline=next(x for x in pts if x['model']=='baseline' and x['threshold']==THRESHOLD),recheck_selected=next(x for x in pts if x['model']==selection['model'] and x['threshold']==selection['threshold']),training_groups={k:len(v) for k,v in all_groups.items()})
        stamp=time.strftime('%Y%m%dT%H%M%SZ',time.gmtime())+'-'+os.urandom(4).hex()
        p=root/('rc23-candidate-'+stamp);p.mkdir(mode=0o700)
        mu,sd,banks=model;buf=io.BytesIO();np.savez_compressed(buf,mu=mu,sd=sd,**{f'{k}_{i}':a for k in banks for i,a in enumerate(banks[k])});raw=buf.getvalue()
        with (p/'prototype.npz').open('xb') as f:f.write(raw)
        r.update(state='completed',finished=d.iso(time.time()),candidate_id=p.name,candidate_sha256=hashlib.sha256(raw).hexdigest())
        d.atomic_json(p/'report.json',r);job.update(state='completed',message='Grouped cross-validation ready; prospective validation required before live changes')
    except Exception as e:
        r.update(state='failed',finished=d.iso(time.time()));job.update(state='failed',message=str(e)[:300])
    finally:
        job['finished']=d.iso(time.time());publish()
    return r
