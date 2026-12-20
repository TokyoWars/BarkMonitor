"""RC24 comparative archival screening. Frozen scores, no evidence writes."""
import collections, datetime as dt, hashlib, io, json, math, os, shutil, sqlite3, time, wave, zipfile
from pathlib import Path
ALGORITHM='v05-rc24-historical-compare-v1'
REPORT='rc24-comparative-report.json'
BASE_REPORT_SHA='d3c56e6d0da339fd50cda32163c3c0707edc4b7ec043e84bf11cbd4ec7091630'
CANDIDATE_ID='rc23-candidate-20261220T031657Z-0cc0b2a9'
CANDIDATE_SHA='af721917387c18a1888e461d923a0c2073241b00f3dd2b44a0e79cef5a5f3586'
BASE_THRESHOLD=.15
CANDIDATE_THRESHOLD=.12
RATE=48000
WINDOW=24000

def load_candidate(d,home):
    import numpy as np,re
    root=home/'BarkPrint-Development'
    r=json.loads(d.sr_read(root,CANDIDATE_ID+'/report.json',256*1024))
    if r.get('algorithm')!='v05-rc23-groupcv-v1' or r.get('baseline_sha256')!=d.SR_MODEL or r.get('prospective_validation_required') is not True or any(r.get(k) is not False for k in ('production_ready','official_statistics_changed','identity_validated')) or r.get('state')!='completed' or r.get('candidate_id')!=CANDIDATE_ID or r.get('candidate_sha256')!=CANDIDATE_SHA:raise ValueError('Exact RC23 candidate required')
    raw=d.sr_read(root,CANDIDATE_ID+'/prototype.npz',32*1024**2)
    if hashlib.sha256(raw).hexdigest()!=CANDIDATE_SHA:raise ValueError('Candidate model checksum mismatch')
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        if len(z.infolist())>1000 or sum(i.file_size for i in z.infolist())>64*1024**2:raise ValueError('Candidate model archive too large')
    with np.load(io.BytesIO(raw),allow_pickle=False) as z:
        mu,sd=z['mu'],z['sd']
        if mu.shape!=(64,) or sd.shape!=(64,) or not np.isfinite(mu).all() or not np.isfinite(sd).all() or np.any(sd<=0):raise ValueError('Invalid normalization')
        banks={'T':[],'N':[]}
        for k in z.files:
            if k in ('mu','sd'):continue
            if not re.fullmatch(r'[TN]_\d+',k):raise ValueError('Unexpected model bank')
            a=z[k]
            if a.ndim!=2 or a.shape[1]!=64 or not 1<=len(a)<=96 or not np.isfinite(a).all():raise ValueError('Invalid candidate bank')
            banks[k[0]].append(a)
        if min(map(len,banks.values()))<3:raise ValueError('Insufficient candidate reference groups')
        return mu,sd,banks

def cache(root):
    p=root/('rc24-candidate-'+CANDIDATE_SHA[:16]+'.sqlite3')
    for x in (p,Path(str(p)+'-journal'),Path(str(p)+'-wal'),Path(str(p)+'-shm')):
        if x.is_symlink() or (x.exists() and (not x.is_file() or x.stat().st_uid!=os.getuid() or x.stat().st_mode&0o077 or x.stat().st_nlink!=1)):raise ValueError('Unsafe comparison cache')
    if not p.exists():
        fd=os.open(p,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600);os.close(fd)
    db=sqlite3.connect(p,timeout=10)
    db.execute('PRAGMA journal_mode=DELETE');db.execute('PRAGMA synchronous=FULL')
    db.execute('CREATE TABLE IF NOT EXISTS candidate (sha TEXT, model TEXT, algorithm TEXT, frames INTEGER, positions_hash TEXT, positives TEXT, PRIMARY KEY(sha,model,algorithm))')
    db.commit();return db

def baseline_windows(result):
    if result.get('error') or type(result.get('frames')) is not int or result['frames']<=0:raise ValueError('Invalid frozen baseline result')
    pos=[];positive=[]
    for w in result['windows']:
        if not isinstance(w,list) or len(w)!=4 or type(w[0]) is not int or not 0<=w[0]<=result['frames']-WINDOW or type(w[1]) not in (int,float) or not math.isfinite(w[1]):raise ValueError('Invalid baseline window')
        if w[3] not in ('noise_like','uncertain','target_like','other_like','bark_identity_uncertain'):raise ValueError('Invalid baseline classification')
        pos.append(w[0])
        # Preserve the original unrounded threshold decision rather than
        # applying .15 again to scores that were rounded for storage.
        if w[3] in ('target_like','other_like','bark_identity_uncertain'):positive.append(w[0])
    if len(set(pos))!=len(pos):raise ValueError('Duplicate baseline window')
    return sorted(pos),sorted(positive)

def positions_hash(pos):
    return hashlib.sha256(json.dumps(pos,separators=(',',':')).encode()).hexdigest()

def intersection(a,b):
    i=j=0;out=[]
    while i<len(a) and j<len(b):
        x=max(a[i][0],b[j][0]);y=min(a[i][1],b[j][1])
        if x<y:out.append((x,y))
        if a[i][1]<=b[j][1]:i+=1
        else:j+=1
    return out

def compare_intervals(m,base,cand):
    a=m.unions(base);b=m.unions(cand);common=intersection(a,b)
    # Use unrounded lengths until final output.
    seconds=lambda x:sum(y-z for z,y in x)
    aa,bb,cc=seconds(a),seconds(b),seconds(common)
    return {'baseline_seconds':round(aa,3),'candidate_seconds':round(bb,3),'common_seconds':round(cc,3),'added_seconds':round(max(0,bb-cc),3),'removed_seconds':round(max(0,aa-cc),3)}

def aggregate(m,records):
    totals=collections.Counter();base=[];cand=[];coverage=[];verified=[];days=collections.defaultdict(lambda:collections.defaultdict(list));sources=collections.Counter()
    def add(kind,seq,meta,positions):
        for p in positions:
            a=meta['start']+p/RATE;b=min(meta['end'],a+WINDOW/RATE)
            if b<=a:continue
            seq.append((a,b))
            while b>a:
                stop=min(b,(math.floor(a/86400)+1)*86400);day=dt.datetime.fromtimestamp(a,dt.timezone.utc).date().isoformat()
                days[day][kind].append((a,stop));a=stop
    for meta,pos,b,c in records:
        totals['paired_recordings']+=1;sources[meta['source']]+=1
        totals['windows']+=len(pos);totals['baseline_windows']+=len(b);totals['candidate_windows']+=len(c)
        totals['common_windows']+=len(set(b)&set(c))
        totals['baseline_positive_recordings']+=bool(b);totals['candidate_positive_recordings']+=bool(c)
        totals['candidate_only_recordings']+=bool(c) and not b;totals['baseline_only_recordings']+=bool(b) and not c
        totals['unscorable_recordings']+=not pos
        verified.append((meta['start'],meta['end']))
        add('baseline',base,meta,b);add('candidate',cand,meta,c);add('coverage',coverage,meta,pos)
    rows=[dict(date_utc=k,scored_seconds=m.secs(v['coverage']),**compare_intervals(m,v['baseline'],v['candidate'])) for k,v in sorted(days.items())]
    return {'counts':dict(totals),'sources':dict(sources),'verified_audio_seconds':m.secs(verified),'scored_audio_seconds':m.secs(coverage),'comparison':compare_intervals(m,base,cand),'daily_utc':rows[-366:],'daily_dates_omitted':max(0,len(rows)-366)}

def run(d,core,home,check_live=True):
    import numpy as np,bisect
    home=Path(home);m=d.historical_module();root=m.safe_private(home/'BarkPrint-Development')
    cv=d.rc23_module()
    job={'state':'running','operation':'rc24_compare','started':d.iso(time.time()),'message':'Verifying frozen archival baseline and candidate'}
    r={'state':'running','algorithm':ALGORITHM,'baseline_sha256':d.SR_MODEL,'baseline_report_sha256':BASE_REPORT_SHA,'candidate_sha256':CANDIDATE_SHA,'candidate_id':CANDIDATE_ID,'baseline_threshold':BASE_THRESHOLD,'candidate_threshold':CANDIDATE_THRESHOLD,'official_statistics_changed':False,'identity_validated':False,'production_ready':False,'started':job['started']}
    olddb=newdb=None
    def publish():
        d.atomic_json(root/REPORT,r);d.atomic_json(root/'browser-training.json',job)
    def guard():
        if shutil.disk_usage(root).free<20*1024**3:raise ValueError('Disk reserve reached; cache preserved')
        if check_live:
            d.management_web.m.check_protection(home/'BarkMonitor')
            w=d.sr_health(home/'BarkPrint-Live')
            if not w or not w.get('fresh_running_report') or w.get('mode')!=d.SR_STANDALONE_MODE or w.get('errors') or w.get('dropped_blocks') or w.get('audit_errors'):
                d.rc25_module().guard(d,home,root,True,lambda msg:(job.update(message=msg),publish()))
    try:
        guard();publish()
        raw=d.sr_read(root,m.REPORT_NAME,256*1024)
        if hashlib.sha256(raw).hexdigest()!=BASE_REPORT_SHA:raise ValueError('Exact RC19 replay snapshot required')
        prior=json.loads(raw)
        if prior.get('state')!='completed' or prior.get('model_sha256')!=d.SR_MODEL or prior.get('algorithm')!=m.ALGORITHM:raise ValueError('Invalid baseline provenance')
        model=load_candidate(d,home)
        inv=d.DogValidation(home/'BarkMonitor',home/'BarkPrint-Live');rows=inv.inventory(force=True,historical=True)
        if any(e.startswith(('Original session ','Original inventory:')) for e in inv.errors):raise ValueError('Original inventory incomplete')
        reviews=d.v_labels(inv.root)['reviews']
        reserved=d.merge(inv.historical_withheld+[(x['start']-120,x['end']+120) for x in rows.values() if d.sr_reserved(x)]+[(x['start']-120,x['end']+120) for x in reviews.values() if x.get('provenance',{}).get('queue_mode')=='independent'])
        ends=[b for a,b in reserved]
        def held(x):
            j=bisect.bisect_right(ends,x['start']);return j<len(reserved) and reserved[j][0]<x['end']
        olddb=m.connect(root,readonly=True);newdb=cache(root)
        total=olddb.execute('SELECT count(*) FROM recordings').fetchone()[0]
        if total!=prior['completed'] or total!=prior['eligible']:raise ValueError('Baseline inventory count mismatch')
        r.update(eligible=total,completed=0,paired=0,failed=0,excluded_reserved=0,cache_reused=0,missing=0)
        all_rows=[]
        sql='SELECT r.id,r.sha,r.meta,r.result,s.result FROM recordings r LEFT JOIN scores s ON r.sha=s.sha AND s.algorithm=? AND s.model=? ORDER BY r.id'
        for i,(cid,digest,meta_json,result_json,cached_baseline) in enumerate(olddb.execute(sql,(m.ALGORITHM,d.SR_MODEL))):
            if i%5==0:guard()
            meta=json.loads(meta_json);x=rows.get(cid)
            if not x or x['sha256']!=digest or digest!=meta['sha256'] or x['start']!=meta['start'] or x['end']!=meta['end'] or x['source']!=meta['source']:
                r['missing']+=1
            elif held(x):r['excluded_reserved']+=1
            else:
                try:
                    if result_json!=cached_baseline:raise ValueError('Baseline cached score mismatch')
                    result=json.loads(result_json);pos,b=baseline_windows(result);ph=positions_hash(pos)
                    wav=inv.verified(x)
                    with wave.open(io.BytesIO(wav),'rb') as w:
                        if w.getnframes()!=result['frames']:raise ValueError('Baseline frame count mismatch')
                        pcm=np.frombuffer(w.readframes(w.getnframes()),dtype='<i2')
                    hit=newdb.execute('SELECT frames,positions_hash,positives FROM candidate WHERE sha=? AND model=? AND algorithm=?',(digest,CANDIDATE_SHA,ALGORITHM)).fetchone()
                    if hit:
                        if hit[0]!=len(pcm) or hit[1]!=ph:raise ValueError('Invalid candidate cache provenance')
                        c=json.loads(hit[2])
                        if not isinstance(c,list) or any(type(v) is not int for v in c) or c!=sorted(set(c)) or not set(c)<=set(pos):raise ValueError('Invalid candidate cache offsets')
                        r['cache_reused']+=1
                    else:
                        q,f,_=cv.extract_windows(pcm,core.extract)
                        if q.tolist()!=pos:raise ValueError('Candidate and baseline window mismatch')
                        c=[]
                        # Exact same scoring as cross-validation, batched to
                        # protect memory and periodically yield/check capture.
                        for k in range(0,len(q),256):
                            if k and k%2048==0:guard()
                            margins=cv.margins(f[k:k+256],model)
                            if not np.isfinite(margins).all():raise ValueError('Nonfinite candidate score')
                            c.extend(q[k:k+256][margins>=CANDIDATE_THRESHOLD].tolist())
                        newdb.execute('INSERT INTO candidate VALUES (?,?,?,?,?,?)',(digest,CANDIDATE_SHA,ALGORITHM,len(pcm),ph,json.dumps(c,separators=(',',':'))));newdb.commit()
                    all_rows.append((meta,pos,b,c));r['paired']+=1
                except (OSError,ValueError,KeyError,TypeError,EOFError,wave.Error) as e:
                    r['failed']+=1
            r['completed']=i+1
            if (i+1)%10==0 or i+1==total:
                job['message']=f'Comparative replay {i+1}/{total}; {r["paired"]} paired, {r["failed"]} failed, {r["cache_reused"]} reused';publish()
            time.sleep(.05)
        guard();job['message']='Aggregating overlapping audio intervals';publish()
        r.update(aggregate(m,all_rows),state='completed',finished=d.iso(time.time()),prospective_validation_required=True)
        job.update(state='completed',message='Comparative screening complete; original evidence and live model unchanged')
    except Exception as e:
        r.update(state='failed',finished=d.iso(time.time()));job.update(state='failed',message=str(e)[:300])
    finally:
        if olddb is not None:olddb.close()
        if newdb is not None:newdb.close()
        job['finished']=d.iso(time.time());publish()
    return r
