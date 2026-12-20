"""RC22: offline sensitivity optimization. No production or evidence writes."""
import collections, hashlib, io, json, math, os, shutil, time, wave
from pathlib import Path
ALGORITHM='v05-rc22-threshold-v1'
REPORT='rc22-sensitivity-report.json'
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

def run(d,core,home,check_live=True):
    import numpy as np
    root=home/'BarkPrint-Development';m=d.historical_module();m.safe_private(root)
    job={'state':'running','operation':'rc22_sensitivity','started':d.iso(time.time()),'message':'Preparing review snapshot'}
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
        for is_active,rows in ((False,reviews.values()),(True,active.values())):
            for v in rows:
                x=inv.get(v['id'])
                if not x or x['sha256']!=v['sha256']:skip['unavailable_or_withheld']+=1;continue
                if intersects(x,reserved):skip['reserved']+=1;continue
                if v['label']=='U':skip['unsure']+=1;continue
                entries.append((dict(v,start=x['start'],end=x['end'],source=x['source']),is_active,x))
        # Fixed UTC half-hour partition, selected without label or score; quarantine
        # 120 s around every holdout clip and remove matching hashes.
        def partition(v,active,x):
            if x['start']<CUTOFF:return 'train'
            if held_group(x['start']):role='recheck'
            elif calibration_group(x['start']):role='calibration'
            else:return 'train'
            # Model-selected excerpts and shadow suggestions are never used to
            # optimize threshold or as independent test data.
            if active or x['source']=='shadow' or v.get('provenance',{}).get('queue_mode') in ('suggested','independent') or v['label'] not in ('T','N'):return 'excluded'
            return role
        holds=[x for v,a,x in entries if partition(v,a,x)=='recheck']
        calibrations=[x for v,a,x in entries if partition(v,a,x)=='calibration']
        # Embargo entire time group, overlap and hashes across all three partitions.
        recheck_guard=d.merge([(x['start']-120,x['end']+120) for x in holds])
        recheck_hashes={x['sha256'] for x in holds}
        protected=d.merge([(x['start']-120,x['end']+120) for x in holds+calibrations])
        held_hashes={x['sha256'] for x in holds+calibrations}
        groups={k:collections.defaultdict(list) for k in ('T','N')}; baseline=core.load_model(home,d.SR_MODEL)
        test=[];cal=[];seen_train=set();seen_test=set();seen_cal=set();baseline_all={};used=collections.Counter();missed=collections.Counter()
        r.update(eligible=len(entries),completed=0,holdout_selected=len(holds),calibration_selected=len(calibrations))
        for i,(v,a,x) in enumerate(entries):
            if i%5==0:guard()
            role=partition(v,a,x)
            try:
                raw=dv.verified(x)
                with wave.open(io.BytesIO(raw),'rb') as w:pcm=np.frombuffer(w.readframes(w.getnframes()),dtype='<i2')
            except (OSError,ValueError,EOFError,wave.Error):
                skip['verification_failed']+=1;continue
            region=(v["excerpt_start_frame"],v["excerpt_end_frame"]) if a else None
            pos,f,levels=extract_windows(pcm,core.extract,region)
            if not len(pos):skip['unscorable']+=1;r['completed']=i+1;continue
            old=margins(f,baseline)
            if a:
                ix=(pos>=v['excerpt_start_frame'])&(pos+RATE//2<=v['excerpt_end_frame'])
                if not ix.any():skip['unscorable_excerpt']+=1;continue
                score=float(old[ix].max())
            else:score=float(old.max())
            count_scores(baseline_all.setdefault('excerpt' if a else 'whole_clip',{}),v['label'],score)
            if v['label']=='T' and score<THRESHOLD:missed['excerpt' if a else 'whole_clip']+=1; missed['near_threshold' if score>=.05 else 'low_positive' if score>=0 else 'negative_margin']+=1
            if role=='recheck':
                if x['sha256'] not in seen_test:
                    test.append((v['label'],f,score,int(x['start']//1800)));seen_test.add(x['sha256'])
            elif role=='calibration':
                if x['sha256'] not in seen_cal and x['sha256'] not in recheck_hashes and not intersects(x,recheck_guard):
                    cal.append((v['label'],f,score,int(x['start']//1800)));seen_cal.add(x['sha256'])
                else:skip['calibration_recheck_overlap']+=1
            elif role=='train' and x['sha256'] not in held_hashes and not intersects(x,protected) and x['sha256'] not in seen_train:
                selected=select_train(d,v,v['label'],pos,f,levels,old,a)
                for k,vals in selected.items():groups[k][int(x['start']//300)].append(vals);used[k]+=1
                if selected:seen_train.add(x['sha256'])
            else:skip['duplicate_or_holdout_overlap']+=1
            r['completed']=i+1
            if (i+1)%5==0:
                job['message']=f'Analyzing reviewed clips {i+1}/{len(entries)}';publish()
        r.update(completed=len(entries),training_groups={k:len(groups[k]) for k in groups},training_clips=dict(used),skipped=dict(skip),baseline_review_agreement=baseline_all,baseline_missed_targets=dict(missed));publish()
        guard();job['message']='Training expanded candidate and comparing thresholds on calibration data';publish()
        model=train(groups)
        def scored(samples):
            out=[]
            for i,(label,f,score,group) in enumerate(samples):
                if i%10==0:guard()
                out.append((label,score,float(margins(f,model).max()),group))
            return out
        cal_scores=scored(cal);selection=choose(cal_scores)
        r.update(calibration_curve=curve(cal_scores),selection=selection,calibration_groups={k:len({x[3] for x in cal_scores if x[0]==k}) for k in ('T','N')})
        job['message']='Checking selected configuration against retrospective holdout';publish()
        test_scores=scored(test);holdout={}
        for label,old,new,g in test_scores:count_scores(holdout,label,old,new)
        current=next(x for x in curve(test_scores) if x['model']=='baseline' and x['threshold']==THRESHOLD)
        selected=next(x for x in curve(test_scores) if x['model']==selection['model'] and x['threshold']==selection['threshold'])
        # The recheck is not prospective, and the selected point is not approved
        # for production even if it appears better on these reviewed clips.
        r.update(recheck_baseline=current,recheck_selected=selected,recheck_groups={k:len({x[3] for x in test_scores if x[0]==k}) for k in ('T','N')},prospective_validation_required=True)
        # Separate immutable candidate; never overwrite the frozen model or
        # expose blind sample scores.
        stamp=time.strftime('%Y%m%dT%H%M%SZ',time.gmtime())+'-'+os.urandom(4).hex()
        p=root/('rc22-candidate-'+stamp);p.mkdir(mode=0o700)
        mu,sd,banks=model;buf=io.BytesIO();np.savez_compressed(buf,mu=mu,sd=sd,**{f'{k}_{i}':a for k in banks for i,a in enumerate(banks[k])});raw=buf.getvalue()
        with (p/'prototype.npz').open('xb') as f:f.write(raw)
        r.update(state='completed',finished=d.iso(time.time()),completed=len(entries),candidate_id=p.name,candidate_sha256=hashlib.sha256(raw).hexdigest(),training_groups={k:len(groups[k]) for k in groups},training_clips=dict(used),skipped=dict(skip),baseline_review_agreement=baseline_all,baseline_missed_targets=dict(missed),holdout=holdout,threshold=THRESHOLD,holdout_policy='rc21_retrospective_recheck_separate_rc22_calibration',other_dog_discrimination_available=False)
        d.atomic_json(p/'report.json',r);job.update(state='completed',message='Offline candidate and threshold comparison ready; live model unchanged')
    except Exception as e:
        r.update(state='failed',finished=d.iso(time.time()));job.update(state='failed',message=str(e)[:300])
    finally:
        job['finished']=d.iso(time.time());publish()
    return r
