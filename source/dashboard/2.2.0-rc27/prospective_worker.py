"""RC25 paired screening of closed, newly recorded audio. No live capture changes."""
import bisect,hashlib,io,json,os,shutil,sqlite3,time,wave
from pathlib import Path
ALGORITHM='v05-rc25-closed-paired-v1'
REPORT='rc25-paired-report.json'
DB='rc25-paired.sqlite3'
def cutoff(c):
    import datetime as dt
    return dt.datetime.strptime(c.CANDIDATE_ID.split('-')[2],'%Y%m%dT%H%M%SZ').replace(tzinfo=dt.timezone.utc).timestamp()
def healthy(d,home):
    w=d.sr_health(home/'BarkPrint-Live')
    return bool(w and w.get('fresh_running_report') and w.get('mode')==d.SR_STANDALONE_MODE and not any(w.get(k) for k in ('errors','dropped_blocks','audit_errors')))
def guard(d,home,root,check_live=True,publish=None):
    if shutil.disk_usage(root).free<20*1024**3:raise ValueError('Disk reserve reached; cache preserved')
    if not check_live:return
    d.management_web.m.check_protection(home/'BarkMonitor')
    if healthy(d,home):return
    # Stop scoring immediately. Require two successive healthy observations.
    if publish:publish('Paused for live capture health; no scoring during recovery')
    good=0
    for _ in range(30):
        time.sleep(2)
        d.management_web.m.check_protection(home/'BarkMonitor')
        if shutil.disk_usage(root).free<20*1024**3:raise ValueError('Disk reserve reached; cache preserved')
        good=good+1 if healthy(d,home) else 0
        if good>=2:return
    raise ValueError('Live capture did not recover within 60 seconds; cache preserved')
def connect(root,readonly=False):
    p=root/DB
    for x in (p,Path(str(p)+'-journal'),Path(str(p)+'-wal'),Path(str(p)+'-shm')):
        if x.is_symlink() or (x.exists() and (not x.is_file() or x.stat().st_uid!=os.getuid() or x.stat().st_mode&0o077 or x.stat().st_nlink!=1)):raise ValueError('Unsafe paired cache')
    if readonly:return sqlite3.connect(p.as_uri()+'?mode=ro',uri=True,timeout=5)
    if not p.exists():os.close(os.open(p,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600))
    db=sqlite3.connect(p,timeout=10)
    db.execute('PRAGMA synchronous=FULL')
    db.execute('CREATE TABLE IF NOT EXISTS paired (id TEXT PRIMARY KEY, sha TEXT NOT NULL, meta TEXT NOT NULL, frames INTEGER NOT NULL, pos TEXT NOT NULL, baseline TEXT NOT NULL, candidate TEXT NOT NULL)')
    db.commit()
    return db
def reserved_intervals(d,inv,rows):
    reviews=d.v_labels(inv.root)['reviews']
    return d.merge(inv.historical_withheld+[(r['start']-120,r['end']+120) for r in rows.values() if d.sr_reserved(r)]+[(r['start']-120,r['end']+120) for r in reviews.values() if r.get('provenance',{}).get('queue_mode')=='independent'])
def overlapping(intervals,r):
    j=bisect.bisect_right([b for a,b in intervals],r['start'])
    return j<len(intervals) and intervals[j][0]<r['end']
def valid_offsets(pos,b,c,frames):
    if type(frames) is not int or frames<=0:raise ValueError('Invalid frames')
    for seq in (pos,b,c):
        if not isinstance(seq,list) or any(type(x) is not int or not 0<=x<=frames-24000 for x in seq) or seq!=sorted(set(seq)):raise ValueError('Invalid paired offsets')
    if not set(b)<=set(pos) or not set(c)<=set(pos):raise ValueError('Inconsistent paired windows')
def score(d,core,c,pcm,base,cand):
    import numpy as np
    cv=d.rc23_module()
    p,f,_=cv.extract_windows(pcm,core.extract)
    bs=[];cs=[]
    for k in range(0,len(p),256):
        a=cv.margins(f[k:k+256],base);b=cv.margins(f[k:k+256],cand)
        if not np.isfinite(a).all() or not np.isfinite(b).all():raise ValueError('Nonfinite score')
        bs.extend(p[k:k+256][a>=c.BASE_THRESHOLD].tolist());cs.extend(p[k:k+256][b>=c.CANDIDATE_THRESHOLD].tolist())
    out=(p.tolist(),bs,cs);valid_offsets(*out,len(pcm));return out
def evidence_leads(d,home,root,inv,allrows,held,results):
    m=d.historical_module();c=d.rc24_module();intervals=[]
    def collect(meta,positions):
        intervals.extend((meta['start']+p/48000,min(meta['end'],meta['start']+(p+24000)/48000)) for p in positions)
    for meta,pos,b,cc in results:collect(meta,cc)
    # Read historical cache only when the completed RC24 snapshot is verified. Recheck current metadata/reservation.
    if d.rc24_compare(home).get('state')=='completed':
        p=root/('rc24-candidate-'+c.CANDIDATE_SHA[:16]+'.sqlite3')
        if p.is_symlink() or not p.is_file() or p.stat().st_uid!=os.getuid() or p.stat().st_mode&0o077 or p.stat().st_nlink!=1:raise ValueError('Unsafe archive cache')
        a=m.connect(root,readonly=True);b=sqlite3.connect(p.as_uri()+'?mode=ro',uri=True,timeout=5)
        try:
            for raw,result in a.execute('SELECT meta,result FROM recordings'):
                meta=json.loads(raw);x=allrows.get(meta['id'])
                if not x or any(x[k]!=meta[k] for k in ('sha256','start','end','source')) or overlapping(held,x):continue
                q=json.loads(result);hit=b.execute('SELECT frames,positions_hash,positives FROM candidate WHERE sha=? AND model=? AND algorithm=?',(meta['sha256'],c.CANDIDATE_SHA,c.ALGORITHM)).fetchone()
                if not hit:continue
                pos,bb=c.baseline_windows(q);cc=json.loads(hit[2])
                if hit[0]!=q['frames'] or hit[1]!=c.positions_hash(pos):raise ValueError('Archive cache mismatch')
                valid_offsets(pos,bb,cc,q['frames']);collect(meta,cc)
        finally:a.close();b.close()
    xs=m.unions(intervals);clusters=[]
    for a,b in xs:
        if clusters and a-clusters[-1]['end']<=120:
            clusters[-1]['end']=b;clusters[-1]['seconds']+=b-a
        else:clusters.append({'start':a,'end':b,'seconds':b-a})
    top=[{'start':d.iso(x['start']),'end':d.iso(x['end']),'barking_like_seconds':round(x['seconds'],3),'elapsed_seconds':round(x['end']-x['start'],3)} for x in sorted(clusters,key=lambda x:x['seconds'],reverse=True)[:10]]
    return {'algorithm':'rc25-screening-leads-v1','verified_violation':False,'note':'AI screening only; gaps up to 120 seconds group nearby detections, not proof of continuous barking. Confirm source, disturbance and audio before export. Archived hashes verified at RC24 replay; reverify originals at export. Reserved audio excluded.','peak_rolling_24h':d.peak_rolling_coverage(xs),'episode_leads':top,'generated':d.iso(time.time())}
def run(d,core,home,check_live=True,limit=500):
    import numpy as np
    home=Path(home);m=d.historical_module();c=d.rc24_module();root=m.safe_private(home/'BarkPrint-Development')
    t=d.iso(time.time());r={'algorithm':ALGORITHM,'state':'running','started':t,'baseline_sha256':d.SR_MODEL,'candidate_sha256':c.CANDIDATE_SHA,'production_ready':False,'official_statistics_changed':False,'identity_validated':False,'eligible':0,'completed':0,'paired':0,'cache_reused':0,'newly_scored':0,'failed':0,'excluded_reserved':0,'remaining_new':0}
    job={'state':'running','operation':'rc25_paired','started':t,'message':'Preparing verified post-freeze recordings'}
    def pub(msg=None):
        if msg:job['message']=msg
        d.atomic_json(root/REPORT,r);d.atomic_json(root/'browser-training.json',job)
    db=None
    try:
        guard(d,home,root,check_live,pub);pub()
        base=core.load_model(home,d.SR_MODEL);cand=c.load_candidate(d,home)
        inv=d.DogValidation(home/'BarkMonitor',home/'BarkPrint-Live');allrows=inv.inventory(force=True,historical=True)
        if any(e.startswith(('Original session ','Original inventory:')) for e in inv.errors):raise ValueError('Original inventory incomplete')
        held=reserved_intervals(d,inv,allrows)
        after=[x for x in allrows.values() if x['start']>=cutoff(c)]
        rows=sorted((x for x in after if not overlapping(held,x)),key=lambda x:(x['start'],x['id']))
        r.update(eligible=len(rows),excluded_reserved=len(after)-len(rows));db=connect(root);results=[]
        for x in rows:
            if r['completed']%5==0:guard(d,home,root,check_live,pub)
            try:
                h=db.execute('SELECT sha,meta,frames,pos,baseline,candidate FROM paired WHERE id=?',(x['id'],)).fetchone()
                if h is None and r['newly_scored']>=limit:r['remaining_new']+=1;continue
                raw=inv.verified(x)
                with wave.open(io.BytesIO(raw),'rb') as w:pcm=np.frombuffer(w.readframes(w.getnframes()),dtype='<i2')
                meta={k:x[k] for k in ('id','sha256','start','end','source','category')}
                if h is not None:
                    if h[0]!=x['sha256'] or json.loads(h[1])!=meta or h[2]!=len(pcm):raise ValueError('Paired cache provenance changed')
                    pos,b,cc=map(json.loads,h[3:]);valid_offsets(pos,b,cc,len(pcm));r['cache_reused']+=1
                else:
                    pos,b,cc=score(d,core,c,pcm,base,cand)
                    with db:db.execute('INSERT INTO paired VALUES (?,?,?,?,?,?,?)',(x['id'],x['sha256'],json.dumps(meta),len(pcm),json.dumps(pos),json.dumps(b),json.dumps(cc)))
                    r['newly_scored']+=1
                    time.sleep(.08)
                results.append((meta,pos,b,cc));r['paired']+=1
            except (OSError,ValueError,TypeError,KeyError,EOFError,wave.Error):r['failed']+=1
            r['completed']+=1
            if r['completed']%10==0:pub(f"Paired {r['paired']}/{r['eligible']}; reused {r['cache_reused']}; newly scored {r['newly_scored']}")
        guard(d,home,root,check_live,pub)
        a=c.aggregate(m,results)
        try:
            leads=evidence_leads(d,home,root,inv,allrows,held,results)
            d.atomic_json(root/'rc25-evidence-leads.json',leads);r['peak_rolling_24h']=leads['peak_rolling_24h']
        except (OSError,ValueError,TypeError,KeyError,sqlite3.Error):d.atomic_json(root/'rc25-evidence-leads.json',{'algorithm':'rc25-screening-leads-v1','verified_violation':False,'state':'unavailable'})
        for key in ('paired_recordings','windows','baseline_windows','candidate_windows','common_windows','baseline_positive_recordings','candidate_positive_recordings','candidate_only_recordings','baseline_only_recordings','unscorable_recordings'):a['counts'].setdefault(key,0)
        r.update(counts=a['counts'],comparison=a['comparison'],verified_audio_seconds=a['verified_audio_seconds'],scored_audio_seconds=a['scored_audio_seconds'],state='completed')
        job.update(state='completed',message='Paired closed-audio screening complete; no live model or evidence changes')
    except Exception as e:r['state']='failed';job.update(state='failed',message=str(e)[:300])
    finally:
        if db:db.close()
        r['finished']=d.iso(time.time());job['finished']=r['finished'];pub()
    return r
