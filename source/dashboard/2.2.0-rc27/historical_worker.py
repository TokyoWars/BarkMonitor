"""RC19: independent read-only historical replay, resumable per original SHA256.
Never modifies WAVs, production model, recorder, reviews, or official statistics.
"""
import collections, datetime as dt, hashlib, importlib.util, json, math, os, shutil, sqlite3, sys, time, wave, io
from pathlib import Path

ALGORITHM='v05-historical-v1'
MODEL_ID='0.5-dev1-20261216T222710Z'
MODEL_SHA='d90fb80faa02dd2321e9ca8d844de4d159679bcc23cda8094608b09abf4391b8'
DB_NAME='historical-v1-'+MODEL_SHA[:16]+'.sqlite3'
REPORT_NAME='historical-v1-report.json'
RATE=48000
HOP=12000
WINDOW=24000
BLOCK=192000
# A score is a relative distance margin, NOT a probability or source identity.
MARGIN=.15

def safe_private(root):
    root=Path(root)
    if root.is_symlink() or not root.is_dir() or root.stat().st_uid!=os.getuid(): raise ValueError('Unsafe development root')
    for name in (DB_NAME,DB_NAME+'-journal',DB_NAME+'-wal',DB_NAME+'-shm',REPORT_NAME):
        p=root/name
        if p.is_symlink() or (p.exists() and (not p.is_file() or p.stat().st_uid!=os.getuid() or p.stat().st_mode&0o077)):
            raise ValueError('Unsafe history output: '+name)
    return root

def connect(root, readonly=False):
    p=safe_private(root)/DB_NAME
    if readonly:
        return sqlite3.connect(p.as_uri()+'?mode=ro',uri=True,timeout=2)
    if not p.exists():
        fd=os.open(p,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600);os.close(fd)
    db=sqlite3.connect(p,timeout=10)
    db.execute('PRAGMA journal_mode=DELETE')
    db.execute('PRAGMA synchronous=FULL')
    db.execute('CREATE TABLE IF NOT EXISTS scores (sha TEXT PRIMARY KEY, algorithm TEXT NOT NULL, model TEXT NOT NULL, result TEXT NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS recordings (id TEXT PRIMARY KEY, sha TEXT NOT NULL, meta TEXT NOT NULL, result TEXT NOT NULL)')
    db.commit()
    return db

def classify_pcm(pcm, model, extract, np, signal, cdist):
    # Same frozen features, 4s causal view, 0.5s window and 0.25s hop.
    # Do not invent context at the beginning or pad the tail.
    # Final aligned 4s block recovers complete tail windows where possible.
    n=len(pcm)
    starts=list(range(0,max(0,n-BLOCK+1),2*RATE))
    tail=((n-BLOCK)//HOP)*HOP
    if tail>=0 and (not starts or tail>starts[-1]): starts.append(tail)
    mu,sd,banks=model
    windows={}
    for base in starts:
        raw=pcm[base:base+BLOCK]
        f,_,t=extract(signal.resample_poly(raw.astype(np.float32)/32768,1,3))
        take=(t+.5>2+1e-7)&(t+.5<=4+1e-7)
        f,t=f[take],t[take]
        if not len(f):continue
        x=np.clip((f-mu)/sd,-8,8)
        distances={}
        for k,groups in banks.items():
            v=np.stack([cdist(x,a).min(axis=1) for a in groups],axis=1)
            distances[k]=np.partition(v,2,axis=1)[:,:3].mean(axis=1)
        dn=distances['N'];dt=distances['T'];do=distances.get('O')
        bark=np.minimum(dt,do) if do is not None else dt
        bm=(dn-bark)/(dn+bark+1e-9)
        ident=(do-dt)/(do+dt+1e-9) if do is not None else None
        for i,a in enumerate(t):
            pos=base+int(round(float(a)*RATE))
            if pos in windows or not 0<=pos<=n-WINDOW:continue
            b=float(bm[i]);d=float(ident[i]) if ident is not None else None
            if not math.isfinite(b) or (d is not None and not math.isfinite(d)):raise ValueError('Nonfinite score')
            if b>=MARGIN:
                category='target_like' if d is not None and d>=MARGIN else 'other_like' if d is not None and d<=-MARGIN else 'bark_identity_uncertain'
            elif b<=-MARGIN:category='noise_like'
            else:category='uncertain'
            windows[pos]=[pos,round(b,5),round(d,5) if d is not None else None,category]
    return {'frames':n,'windows':list(windows.values()),'other_reference_available':'O' in banks}

def unions(xs):
    out=[]
    for a,b in sorted(xs):
        if b<=a:continue
        if out and a<=out[-1][1]:out[-1][1]=max(out[-1][1],b)
        else:out.append([a,b])
    return out

def secs(xs):return round(sum(b-a for a,b in unions(xs)),3)

def summarize(rows):
    counts=collections.Counter(); classes=collections.Counter(); source=collections.Counter(); labels=collections.Counter(); scanned=[];bark=[];available=[];indexed=[];daily=collections.defaultdict(lambda:collections.defaultdict(list))
    def split_day(kind,a,b):
        while b>a:
            day=math.floor(a/86400)*86400;stop=min(b,day+86400)
            daily[dt.datetime.fromtimestamp(day,dt.timezone.utc).date().isoformat()][kind].append((a,stop));a=stop
    for meta,result in rows:
        counts['recordings']+=1;source[meta['source']]+=1
        indexed.append((meta['start'],meta['end']))
        if meta.get('human_label'):labels[meta['human_label']]+=1
        if result.get('error'):
            counts['errors']+=1;continue
        counts['processed']+=1
        available.append((meta['start'],meta['end']));split_day('verified_audio_seconds',meta['start'],meta['end'])
        if result.get('other_reference_available'):counts['other_reference_available']+=1
        if not result['windows']:counts['unscorable']+=1
        for pos,b,d,c in result['windows']:
            a=meta['start']+pos/RATE;end=min(meta['end'],a+WINDOW/RATE)
            if end<=a:continue
            scanned.append((a,end));split_day('scored_audio_seconds',a,end);classes[c]+=1
            split_day(c+'_seconds',a,end)
            if c in ('target_like','other_like','bark_identity_uncertain'):
                bark.append((a,end));split_day('bark_like_seconds',a,end)
    day_rows=[dict(date_utc=day,**{k:secs(v) for k,v in groups.items()}) for day,groups in sorted(daily.items())][-366:]
    return {'counts':dict(counts),'sources':dict(source),'window_categories':dict(classes),
            'human_review_counts':dict(labels),'indexed_audio_union_seconds':secs(indexed),
            'available_audio_union_seconds':secs(available),'scored_audio_union_seconds':secs(scanned),
            'bark_like_union_seconds':secs(bark),'unscored_verified_seconds':round(max(0,secs(available)-secs(scanned)),3),
            'daily_utc':day_rows,'daily_dates_omitted':max(0,len(daily)-len(day_rows)),'identity_validated':False,'official_statistics_changed':False,
            'notes':['Audio coverage only, not continuous time coverage. First causal context and incomplete tails can be unscored.','Each duration is a union, not a sum of overlapping clips; different categories can overlap. UTC assignment uses original approximate timestamps.','Target/other margins are provisional. Human clip labels are presence labels, not measured durations.']}

def run(dash,core,home,check_live=True):
    import numpy as np
    from scipy import signal
    from scipy.spatial.distance import cdist
    home=Path(home);root=safe_private(home/'BarkPrint-Development')
    jobpath=root/'browser-training.json';reportpath=root/REPORT_NAME
    job={'state':'running','operation':'historical_replay','started':dash.iso(time.time()),'message':'Building authenticated recording inventory (no evidence writes)'}
    def publish(report):
        dash.atomic_json(reportpath,report)
        dash.atomic_json(jobpath,job)
    report={'state':'running','algorithm':ALGORITHM,'model_sha256':MODEL_SHA,'started':job['started'],'identity_validated':False,'official_statistics_changed':False}
    db=None
    def guard():
        if shutil.disk_usage(root).free<20*1024**3:raise ValueError('Free disk reserve reached; replay stopped safely')
        if check_live:
            dash.management_web.m.check_protection(home/'BarkMonitor')
            w=dash.sr_health(home/'BarkPrint-Live')
            if not w.get('fresh_running_report') or w.get('mode')!=dash.SR_STANDALONE_MODE or w.get('errors') or w.get('dropped_blocks') or w.get('audit_errors'):
                raise ValueError('Live capture unhealthy; replay stopped safely, cached results retained')
    try:
        guard()
        publish(report)
        inv=dash.DogValidation(home/'BarkMonitor',live=home/'BarkPrint-Live')
        rows=inv.inventory(force=True,historical=True)
        if any(e.startswith(('Original session ','Original inventory:')) for e in inv.errors):raise ValueError('Original inventory incomplete; blind partition cannot be verified. No scores exposed.')
        reviews=dash.v_labels(inv.root)['reviews']
        reserved=dash.merge(inv.historical_withheld+[(r['start']-120,r['end']+120) for r in rows.values() if dash.sr_reserved(r)]+[(r['start']-120,r['end']+120) for r in reviews.values() if r.get('provenance',{}).get('queue_mode')=='independent'])
        import bisect
        ends=[b for a,b in reserved]
        def held(r):
            j=bisect.bisect_right(ends,r['start']);return j<len(reserved) and reserved[j][0]<r['end']
        held_count=sum(held(r) for r in rows.values())
        eligible=sorted((r for r in rows.values() if not held(r)),key=lambda r:(r['start'],r['id']))
        report.update(inventory_count=len(rows),reserved_overlap_excluded=held_count,withheld_originals=inv.historical_withheld_count,inventory_warnings=inv.errors[:100],eligible=len(eligible),completed=0)
        model=core.load_model(home,MODEL_SHA);db=connect(root)
        # Rebuild the ID mapping for this scan; content-addressed scores survive interruptions.
        with db:db.execute('DELETE FROM recordings')
        seen=set();reused=0;failed=0
        for i,r in enumerate(eligible):
            if i%10==0:guard()
            meta={k:r[k] for k in ('id','sha256','start','end','source','category','strong_windows','disjoint_windows','original_overlap','live_overlap')}
            old=reviews.get(dash.v_key(r))
            if old:meta['human_label']=old['label']
            try:
                raw=inv.verified(r) # verify EVERY source; no hash reuse for changed/missing files
                prior=db.execute('SELECT result FROM scores WHERE sha=? AND algorithm=? AND model=?',(r['sha256'],ALGORITHM,MODEL_SHA)).fetchone()
                if prior:
                    result=json.loads(prior[0]);reused+=1
                else:
                    with wave.open(io.BytesIO(raw),'rb') as w:pcm=np.frombuffer(w.readframes(w.getnframes()),dtype='<i2')
                    result=classify_pcm(pcm,model,core.extract,np,signal,cdist)
                    db.execute('INSERT OR REPLACE INTO scores VALUES (?,?,?,?)',(r['sha256'],ALGORITHM,MODEL_SHA,json.dumps(result,separators=(',',':'),allow_nan=False)))
            except (OSError,ValueError,TypeError,KeyError,EOFError,wave.Error) as e:
                failed+=1;result={'error':str(e)[:180]}
            db.execute('INSERT OR REPLACE INTO recordings VALUES (?,?,?,?)',(r['id'],r['sha256'],json.dumps(meta,separators=(',',':')),json.dumps(result,separators=(',',':'),allow_nan=False)))
            db.commit()
            seen.add(r['sha256'])
            if (i+1)%10==0 or i+1==len(eligible):
                report.update(completed=i+1,reused_scores=reused,distinct_hashes=len(seen),failed=failed)
                job['message']='Historical replay: '+str(i+1)+' / '+str(len(eligible))+' clips; '+str(reused)+' reused; '+str(failed)+' failed'
                publish(report)
            # Lower process priority is also set by parent; yield between recordings.
            time.sleep(.02)
        guard()
        result=summarize((json.loads(a),json.loads(b)) for a,b in db.execute('SELECT meta,result FROM recordings'))
        report.update(result,state='completed',finished=dash.iso(time.time()),reused_scores=reused,distinct_hashes=len(seen),failed=failed)
        job.update(state='completed',message='Historical screening completed. Identity and official statistics remain unchanged.')
    except Exception as e:
        report.update(state='failed',error=str(e)[:500]);job.update(state='failed',message=str(e)[:500])
    finally:
        if db is not None:db.close()
        job['finished']=dash.iso(time.time());publish(report)
