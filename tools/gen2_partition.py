"""Generation 2 source-only reference, not part of any deployed dashboard.

Pure logical epoch assignment and conservative cohort isolation; no I/O, model
fit, recording changes, scoring, retention changes or actual cutover timestamp.
Times are already validated integer UTC microseconds; caller is responsible for
the exact capture clock mapping. Operational epoch != model cohort.
"""
from collections import Counter, defaultdict
import re

SHA=re.compile(r'[0-9a-f]{64}\Z')
GAP_US=120_000_000

def _span(a,b):
    if type(a) is not int or type(b) is not int or a<0 or b<=a:raise ValueError('invalid closed time span')

def epoch(a,b,cutoff):
    _span(a,b)
    if type(cutoff) is not int or cutoff<0:raise ValueError('invalid epoch cutoff')
    if b<=cutoff:return 'generation_1'
    if a>=cutoff:return 'generation_2'
    return 'bridge'

def partition(records,cutoff,protected_ids=(),previously_exposed_hashes=(),gap_us=GAP_US):
    """Return private assignments and export-safe aggregate summary separately.

    Input contains the complete private metadata catalog across both generations,
    including held/unknown/open records. Caller must certify coverage separately.
    Prior exposure is a separate input, never inferred from date alone. No result
    can constitute a certified independent holdout or verified training membership.
    """
    if type(cutoff) is not int or cutoff<0 or type(gap_us) is not int or gap_us<0:raise ValueError('invalid partition policy')
    by={};known=[];unknown=set();scopes={};protected=set(protected_ids);exposed=set(previously_exposed_hashes)
    if any(not isinstance(x,str) or not SHA.fullmatch(x) for x in exposed):raise ValueError('invalid prior exposure hash')
    for r in records:
        k=r['id']
        if not isinstance(k,str) or not k or k in by:raise ValueError('missing or duplicate catalog identity')
        by[k]=r
        try:
            s=epoch(r['start_us'],r['end_us'],cutoff)
            if r.get('closed') is not True or not isinstance(r.get('sha256'),str) or not SHA.fullmatch(r['sha256']):raise ValueError('uncertified recording')
        except (ValueError,KeyError,TypeError):
            unknown.add(k);scopes[k]='uncertified';continue
        scopes[k]=s;known.append(k)
    if not protected.issubset(by):raise ValueError('protected identity missing from catalog')
    parent={k:k for k in known}
    def root(k):
        while parent[k]!=k:parent[k]=parent[parent[k]];k=parent[k]
        return k
    def join(a,b):
        a,b=root(a),root(b)
        if a!=b:parent[max(a,b)]=min(a,b)
    byhash={};frontier=None;frontier_end=-1
    for k in sorted(known,key=lambda k:(by[k]['start_us'],by[k]['end_us'],k)):
        r=by[k];h=r['sha256']
        if h in byhash:join(k,byhash[h])
        else:byhash[h]=k
        if frontier is not None and r['start_us']<=frontier_end+gap_us:join(k,frontier)
        if r['end_us']>frontier_end:frontier=k;frontier_end=r['end_us']
    members=defaultdict(list)
    for k in known:members[root(k)].append(k)
    assign={k:{'epoch':'uncertified','prospective':'blocked_uncertified_catalog'} for k in unknown}
    for group in members.values():
        # A group touching old/bridge/exposed/protected material is not fresh.
        historical=any(scopes[k]!='generation_2' or by[k]['sha256'] in exposed for k in group)
        held=any(k in protected for k in group)
        for k in group:
            if scopes[k]=='generation_1':prospective='historical_not_prospective'
            elif scopes[k]=='bridge':prospective='bridge_not_prospective'
            elif held:prospective='protected_component'
            elif historical:prospective='historically_connected'
            elif unknown:prospective='blocked_uncertified_catalog'
            else:prospective='unassigned_requires_frozen_cohort'
            assign[k]={'epoch':scopes[k],'prospective':prospective}
    summary={'catalog_records':len(by),'components':len(members),'uncertified_records':len(unknown),'epoch_counts':dict(Counter(v['epoch'] for v in assign.values())),'prospective_dispositions':dict(Counter(v['prospective'] for v in assign.values())),'independent_cohort_verified':False,'training_membership_verified':False,'production_ready':False}
    assert sum(summary['epoch_counts'].values())==sum(summary['prospective_dispositions'].values())==len(by)
    return assign,summary

def union_split(spans,cutoff):
    """Partition time coverage without resetting or changing the underlying union.

    Useful only for generation display accounting, not a new ordinance scorer.
    Continuous/rolling compliance calculations must use the unsplit time series.
    """
    if type(cutoff) is not int or cutoff<0:raise ValueError('invalid epoch cutoff')
    spans=list(spans)
    for a,b in spans:_span(a,b)
    merged=[]
    for a,b in sorted(spans):
        if merged and a<=merged[-1][1]:merged[-1]=(merged[-1][0],max(b,merged[-1][1]))
        else:merged.append((a,b))
    older=[];newer=[]
    for a,b in merged:
        if a<cutoff:older.append((a,min(b,cutoff)))
        if b>cutoff:newer.append((max(a,cutoff),b))
    duration=lambda rows:sum(b-a for a,b in rows)
    assert duration(older)+duration(newer)==duration(merged)
    return {'unsplit':merged,'generation_1':older,'generation_2':newer,'total_us':duration(merged),'generation_1_us':duration(older),'generation_2_us':duration(newer)}
