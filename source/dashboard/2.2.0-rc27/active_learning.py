# RC20 historical active learning: separate, explicit excerpt-only human labels.
RC20_ACTIVE_FILE='historical-active-labels-v1.json'
RC20_REVIEW_LIMIT=20

def active_store(home):
    root=Path(home)/'BarkPrint-Development';p=root/RC20_ACTIVE_FILE
    if not p.exists() and not p.is_symlink():return {'schema':1,'labels':{}}
    raw=sr_read(root,RC20_ACTIVE_FILE,16*1024**2);d=json.loads(raw)
    if d.get('schema')!=1 or not isinstance(d.get('labels'),dict):raise ValueError('Invalid active label store')
    for k,r in d['labels'].items():
        if r.get('label') not in V_LABELS or r.get('model_sha256')!=SR_MODEL or k!=r.get('sha256'):raise ValueError('Invalid active label')
    return d

def active_counts(home):
    d=active_store(home);counts=dict.fromkeys(V_LABELS,0)
    for r in d['labels'].values():counts[r['label']]+=1
    return {'counts':counts,'total':sum(counts.values()),'scope':'excerpt_only_development'}

def active_window(windows,frames):
    # Select a useful 0.5s nomination, not a label. Round-robin across uncertain,
    # strong barking and noise pools; category is hidden from the listener.
    if type(frames) is not int or frames<24000:return None
    pools={'other_like':[],'bark_identity_uncertain':[],'target_like':[],'uncertain':[],'noise_like':[]}
    for w in windows:
        if not isinstance(w,list) or len(w)!=4:continue
        pos,b,identity,c=w
        if type(pos) is not int or pos<0 or pos+24000>frames or type(b) not in (int,float) or not math.isfinite(b) or c not in pools:continue
        pools[c].append((pos,float(b),identity))
    # Prefer uncertain identity when a bark is detected. Keep noise samples and
    # near-decision-boundary candidates in their own pools.
    for k in ('other_like','bark_identity_uncertain','target_like','uncertain','noise_like'):
        if not pools[k]:continue
        pos,b,_=max(pools[k],key=lambda w:(w[1] if k in ('other_like','bark_identity_uncertain','target_like') else -abs(w[1]),-w[0]))
        a=max(0,min(pos+12000-72000,frames-144000));z=min(frames,a+144000)
        # Score margin is used for ranking only; not returned to reviewer.
        return k,abs(b) if k=='uncertain' else -b,{'offset_frames':pos,'excerpt_start_frame':a,'excerpt_end_frame':z}
    return None

def active_queue(self,start,end,limit=20):
    import collections,sqlite3
    home=self.root.parent;report=historical_report(home)
    if report.get('state')!='completed':raise ValueError('Historical replay is not complete. Please wait before reviewing excerpts.')
    job=read_json(home/'BarkPrint-Development'/'browser-training.json',{})
    if job.get('operation')=='historical_replay' and job.get('state')=='running':raise ValueError('Historical replay is running. Please wait before reviewing excerpts.')
    d=v_labels(self.root);labels=active_store(home)['labels'];done=d['reviews'];seen_hash={r['sha256'] for r in done.values()}|set(labels)
    seen_times=merge([(r['start']-120,r['end']+120) if r.get('provenance',{}).get('queue_mode')=='independent' else (r['start'],r['end']) for r in done.values()]+[(r['start'],r['end']) for r in labels.values()])
    import bisect
    ends=[b for a,b in seen_times]
    def overlap(r):
        i=bisect.bisect_right(ends,r['start'])
        return i<len(seen_times) and seen_times[i][0]<r['end']
    m=historical_module();pools=collections.defaultdict(list)
    try:
        db=m.connect(home/'BarkPrint-Development',readonly=True)
        try:
            for raw,result in db.execute('SELECT meta,result FROM recordings'):
                r=json.loads(raw);q=json.loads(result)
                if not (start<=r['start']<r['end']<=end) or r['sha256'] in seen_hash or sr_reserved(r) or overlap(r) or q.get('error'):continue
                pick=active_window(q.get('windows',[]),q.get('frames'))
                if pick:
                    k,rank,w=pick;pools[k].append((rank,r['start'],r['id'],r,w))
        finally:db.close()
    except sqlite3.Error as e:raise ValueError('Historical index unavailable') from e
    # Deterministic round-robin across acoustic categories and days. At most
    # one item per nearby episode; do not repeatedly review identical SHA.
    daypools={}
    for k,p in pools.items():
        groups=collections.defaultdict(list)
        for row in p:groups[int(row[1]//86400)].append(row)
        for g in groups.values():g.sort(key=lambda x:(x[0],x[1],x[2]),reverse=True)
        daypools[k]=collections.deque(sorted(groups.items()))
    chosen=[];hashes=set()
    order=('other_like','bark_identity_uncertain','uncertain','target_like','noise_like')
    while len(chosen)<min(limit,RC20_REVIEW_LIMIT) and any(daypools.values()):
        for k in order:
            q=daypools.get(k)
            if not q or len(chosen)>=min(limit,RC20_REVIEW_LIMIT):continue
            day,rows=q.popleft()
            while rows:
                _,_,_,r,w=rows.pop()
                if r['sha256'] in hashes or any(x['start']<r['end']+30 and x['end']>r['start']-30 for x,_ in chosen):continue
                try:self.verified(r)
                except (OSError,ValueError,wave.Error,EOFError):continue
                hashes.add(r['sha256']);chosen.append((r,w));break
            if rows:q.append((day,rows))
    now=time.monotonic();self.issued={k:v for k,v in self.issued.items() if v[0]>now-86400}
    if len(self.issued)>1900:raise ValueError('Playback ticket limit reached; retry later')
    items=[]
    for r,w in chosen:
        ticket=secrets.token_urlsafe(24)
        self.issued[ticket]=(now,dict(r,queue_mode='active_historical',active_window=w,historical_model=m.MODEL_SHA))
        items.append({'ticket':ticket,'start':r['start'],'seconds':round(r['end']-r['start'],2),'audio':'/validation-audio/'+ticket,'excerpt':'/validation-excerpt/'+ticket,'active':True})
    return {'items':items,'errors':[],'summary':v_summary(d),'health':self.health(),'active_learning':active_counts(home)}

def save_active(self,data,r):
    if set(data)!={'ticket','active_label'} or data['active_label'] not in V_LABELS:raise ValueError('Invalid excerpt classification')
    if r.get('queue_mode')!='active_historical' or r.get('historical_model')!=SR_MODEL or sr_reserved(r):raise ValueError('Invalid active review ticket')
    home=self.root.parent;root=home/'BarkPrint-Development';m=historical_module();m.safe_private(root)
    self.verified(r);w=r['active_window'];a=w['excerpt_start_frame'];b=w['excerpt_end_frame'];pos=w['offset_frames']
    if any(type(x) is not int for x in (a,b,pos)) or not 0<=a<=pos<pos+24000<=b or b-a>144000:raise ValueError('Invalid excerpt provenance')
    doc=active_store(home);old=doc['labels'].get(r['sha256']);digest=hashlib.sha256(data['ticket'].encode()).hexdigest()
    if old:
        if old.get('ticket_sha256')!=digest or old['label']!=data['active_label']:raise ValueError('Excerpt already reviewed; reload the batch')
    else:
        if any(r['sha256']==x['sha256'] or (r['start']<x['end']+(120 if x.get('provenance',{}).get('queue_mode')=='independent' else 0) and r['end']>x['start']-(120 if x.get('provenance',{}).get('queue_mode')=='independent' else 0)) for x in list(doc['labels'].values())+list(v_labels(self.root)['reviews'].values())):raise ValueError('Overlapping excerpt already reviewed; reload batch')
        # Never promote an excerpt decision to a full original recording label.
        row={k:r[k] for k in ('id','sha256','start','end','source','category')}
        row.update(label=data['active_label'],excerpt_start_frame=a,excerpt_end_frame=b,nomination_frame=pos,model_sha256=SR_MODEL,ticket_sha256=digest,utc=iso(time.time()),scope='excerpt_only_development')
        doc['labels'][r['sha256']]=row
        if len(json.dumps(doc,allow_nan=False).encode())>16*1024**2:raise ValueError('Active label store limit reached')
        atomic_json(root/RC20_ACTIVE_FILE,doc)
    return {'ok':True,'summary':v_summary(v_labels(self.root)),'active_learning':active_counts(home)}
