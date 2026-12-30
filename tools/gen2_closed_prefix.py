"""Source-only closed-prefix fence verifier for prospective Gen2.

This is a deliberately narrow precursor to gen2_preflight.preview, NOT a
collector, certification, cutoff, write, or training/admission decision.
The future trusted local collector must establish actual immutable stream
identity, ordered high-water evidence, complete prefix coverage, open-span and
revision attestations. Live directory order and timestamps are NOT a fence.
"""
from collections import Counter
import hashlib,json,re
SHA=re.compile(r'[0-9a-f]{64}\Z')
def validsha(x):return isinstance(x,str) and SHA.fullmatch(x) is not None
def digest(x):return hashlib.sha256(json.dumps(x,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()

ROW_KEYS=frozenset(('sequence','record_id','raw_sha256','metadata_sha256','closed','raw_sha_verified'))
def read_prefix(rows,watermark):
    if not isinstance(rows,list) or not 0<=watermark<=len(rows):raise ValueError('incomplete prefix')
    ids=set()
    for i,row in enumerate(rows,1):
        if not isinstance(row,dict) or set(row)!=ROW_KEYS or type(row['sequence']) is not int or row['sequence']!=i:raise ValueError('sequence gap or ambiguous row')
        if not isinstance(row['record_id'],str) or not row['record_id'] or row['record_id'] in ids:raise ValueError('invalid/duplicate identity')
        ids.add(row['record_id'])
        if row['closed'] is not True or not validsha(row['raw_sha256']) or not validsha(row['metadata_sha256']):raise ValueError('unclosed or invalid identity')
        if type(row['raw_sha_verified']) is not bool or (i<=watermark and row['raw_sha_verified'] is not True):raise ValueError('prefix raw hash unverified')
    return rows[:watermark],rows[watermark:]

def observe(fence,first,second,required_streams,required_stores):
    """Return only aggregate observations; additions outside a proven fence
    never count as first-snapshot integrity, eligible training, or certification.
    """
    reasons=Counter()
    if not isinstance(required_streams,frozenset) or not required_streams or not isinstance(required_stores,frozenset) or not required_stores:raise ValueError('explicit required inventory missing')
    if not isinstance(fence,dict) or not isinstance(first,dict) or not isinstance(second,dict):raise ValueError('malformed observation')
    if set(fence)!=required_streams:reasons['fence_stream_coverage']+=1
    for snap in (first,second):
        if set(snap.get('streams',{}))!=required_streams:reasons['stream_coverage']+=1
        if set(snap.get('stores',{}))!=required_stores:reasons['store_coverage']+=1
        if snap.get('open_spans_complete') is not True or not validsha(snap.get('open_spans_sha256')):reasons['open_span_coverage']+=1
    # A separate explicit open-span/read-revision disposition is required. A
    # change blocks this conservative draft; never silently omit a crossing span.
    if first.get('open_spans_sha256')!=second.get('open_spans_sha256'):reasons['open_span_changed']+=1
    for store in required_stores:
        a=first.get('stores',{}).get(store);b=second.get('stores',{}).get(store)
        if not validsha(a) or a!=b:reasons['store_revision_changed_or_unverified']+=1
    totals={'prefix_records':0,'post_fence_first':0,'post_fence_second':0,'post_fence_added':0}
    all_a=set();all_b=set()
    for key in required_streams:
        f=fence.get(key); a=first.get('streams',{}).get(key);b=second.get('streams',{}).get(key)
        try:
            if not all(isinstance(x,dict) for x in (f,a,b)):raise ValueError()
            limit=f.get('highwater')
            if type(limit) is not int or limit<0 or not validsha(f.get('stream_identity_sha256')) or not validsha(f.get('prefix_sha256')) or f.get('fence_verified') is not True:raise ValueError()
            for snap in (a,b):
                if snap.get('stream_identity_sha256')!=f['stream_identity_sha256'] or snap.get('prefix_complete') is not True or snap.get('ordered_append_only_verified') is not True or snap.get('source_verified') is not True:raise ValueError()
            ap,post_a=read_prefix(a.get('rows'),limit);bp,post_b=read_prefix(b.get('rows'),limit)
            if digest(ap)!=f['prefix_sha256'] or digest(bp)!=f['prefix_sha256']:raise ValueError()
            # The first observed post-fence tail must remain present and unchanged
            # in the second read. Identity/hash conflict cannot be ignored.
            if post_b[:len(post_a)]!=post_a:raise ValueError()
            ids_a={x['record_id'] for x in ap+post_a};ids_b={x['record_id'] for x in bp+post_b}
            if ids_a&all_a or ids_b&all_b:raise ValueError()
            all_a.update(ids_a);all_b.update(ids_b)
            totals['prefix_records']+=limit;totals['post_fence_first']+=len(post_a);totals['post_fence_second']+=len(post_b);totals['post_fence_added']+=len(post_b)-len(post_a)
        except (ValueError,TypeError,KeyError,AttributeError,OverflowError):
            reasons['unverified_or_changed_stream_prefix']+=1
    if totals['prefix_records']==0:reasons['missing_closed_prefix']+=1
    return dict(totals,blockers=dict(sorted(reasons.items())),prefix_checks_pass=not reasons,
                inventory_fence_verified=False,training_membership_verified=False,cutover_authorized=False,production_ready=False)
