# RC25 local review nominations. Never reveal blind/prediction data remotely.
def disagreement_window(pos,b,c,frames):
    # Return one deterministic short excerpt, balanced by direction in queue.
    d=rc25_module();d.valid_offsets(pos,b,c,frames)
    a=sorted(set(c)-set(b));z=sorted(set(b)-set(c))
    if not a and not z:return None
    k,p=('candidate_only',a[len(a)//2]) if len(a)>=len(z) else ('baseline_only',z[len(z)//2])
    start=max(0,min(p+12000-72000,frames-144000));end=min(frames,start+144000)
    return k,-len(a if k=='candidate_only' else z),{'offset_frames':p,'excerpt_start_frame':start,'excerpt_end_frame':end}

def peak_rolling_coverage(intervals):
    # Exact union duration in any rolling 24h. Screening only, not legal episode duration.
    m=historical_module();xs=m.unions(intervals)
    if not xs:return {'seconds':0,'start':None,'end':None}
    import bisect
    starts=[a for a,b in xs];ends=[b for a,b in xs];prefix=[0.]
    for a,b in xs:prefix.append(prefix[-1]+b-a)
    def integral(t):
        i=bisect.bisect_right(ends,t)
        return prefix[i]+(max(0,t-starts[i]) if i<len(xs) else 0)
    choices=sorted({x for a,b in xs for x in (a,b,a-86400,b-86400)})
    t=max(choices,key=lambda a:integral(a+86400)-integral(a))
    return {'seconds':round(integral(t+86400)-integral(t),3),'start':iso(t),'end':iso(t+86400)}

def rc25_evidence(home):
    # Local dashboard only. Aggregate candidate leads, no assertion of identity/violation.
    p=Path(home)/'BarkPrint-Development'
    try:
        r=json.loads(sr_read(p,'rc25-evidence-leads.json',128*1024))
        if r.get('algorithm')!='rc25-screening-leads-v1' or r.get('verified_violation') is not False:return {'state':'unavailable'}
        return r
    except (OSError,ValueError,TypeError):return {'state':'not_started'}
