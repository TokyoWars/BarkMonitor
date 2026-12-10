"""Pure candidate timeline analysis; never changes recordings or classifies legal violations."""
import math

def merge(intervals):
    out = []
    for a,b in sorted(intervals):
        if not (math.isfinite(a) and math.isfinite(b) and b>a):
            raise ValueError("Invalid interval")
        if out and a<=out[-1][1]:
            out[-1]=(out[-1][0],max(b,out[-1][1]))
        else:
            out.append((a,b))
    return out

def candidates(clips, day_start, day_end, gap_seconds=60):
    """Return review leads, not measured barking duration.
    Include neighboring-day clips for cross-midnight windows.
    Exclude rejected clips and deduplicate overlapping detector windows.
    """
    if not 0<gap_seconds<=60 or day_end<=day_start:
        raise ValueError("Invalid review parameters")
    intervals=[]
    for c in clips:
        if c["status"]=="false_positive":
            continue
        for a,b,*_ in c["windows"]:
            a=max(a,c["start"],day_start-3600)
            b=min(b,c["end"],day_end+3600)
            if b>a:
                intervals.append((a,b))
    windows=merge(intervals)
    groups=[]
    for a,b in windows:
        if groups and a-groups[-1][-1][1]<=gap_seconds:
            groups[-1].append((a,b))
        else:
            groups.append([(a,b)])
    sustained=[]
    for g in groups:
        a,b=g[0][0],g[-1][1]
        if b-a>=1800 and a<day_end and b>day_start:
            sustained.append(dict(start=a,end=b,span_seconds=b-a,
                candidate_seconds=sum(y-x for x,y in g),
                longest_internal_gap=max([g[i][0]-g[i-1][1] for i in range(1,len(g))] or [0])))
    # Fixed rolling one-hour windows anchored at actual detector interval starts.
    # Require activity in both endpoint five-minute bands and a measurable gap.
    intermittent=[]
    j=0
    for i,(a,b) in enumerate(windows):
        if a<day_start-3600 or a>=day_end or a+3600<=day_start:
            continue
        j=max(j,i)
        while j+1<len(windows) and windows[j+1][0]<a+3600:
            j+=1
        if j==i or windows[j][1]<a+3300:
            continue
        g=windows[i:j+1]
        covered=sum(max(0,min(y,a+3600)-x) for x,y in g)
        if covered>=3600:
            continue
        intermittent.append(dict(start=a,end=a+3600,candidate_seconds=covered,
            interval_count=len(g),longest_internal_gap=max(g[k][0]-g[k-1][1] for k in range(1,len(g)))))
    return {"sustained_review_leads":sustained,"intermittent_review_leads":intermittent,
            "candidate_window_count":len(windows),"group_gap_seconds":gap_seconds,
            "warning":"Detector windows are not verified bark intervals. Leads are heuristic, not ordinance findings; overlapping one-hour leads are not separate incidents. Missing capture coverage is unknown."}
