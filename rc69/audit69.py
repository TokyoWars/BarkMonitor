"""Source-only instrumented copy of RC68 fixed local audit; no private rows returned.
Input is the existing RC67 exact-source metadata adapter; caller fixes home,
worker and guard. No model, evidence, review, clock or recorder writes.
"""
import hashlib
from collections import Counter

def _private_signature(ctx):
    c=ctx['catalog']
    return {k:(x.get('sha256'),x.get('start'),x.get('end'),x.get('source')) for k,x in c.items()}

def audit69(adapter,d,w,home,guard,cutoff,health,progress):
    guard()
    _,first=adapter.audit(d,w,home,guard,cutoff)
    cats=first['catalog'];sign=_private_signature(first)
    if len(cats)>50000:raise ValueError('inventory exceeds fixed bound')
    progress('integrity')
    raw=Counter()
    for k,x in cats.items():
        guard()
        # Existing strict raw reader may reject unavailable, protected, invalid
        # or oversized data. Never relax that boundary or guess missing hashes.
        try:
            payload=first['inventory'].verified(x)
            if hashlib.sha256(payload).hexdigest()==x.get('sha256'):raw['matched']+=1
            else:raw['mismatch']+=1
        except (OSError,ValueError,KeyError,TypeError):
            raw['unavailable']+=1
    guard()
    progress('catalog_second')
    _,second=adapter.audit(d,w,home,guard,cutoff)
    post=_private_signature(second)
    changed=sum(sign[k]!=post[k] for k in sign.keys()&post.keys())
    stable=sign==post and all(first[k]==second[k] for k in ('snapshot','pool','direct','groups','protected'))
    held=sum(first['groups'][k] in first['protected'] for k in cats)
    h=health()
    # Current capture counters cannot certify historical UTC mapping. Explicit
    # unknowns remain until a trusted local packet-clock source is validated.
    clock=h.get('clock_discontinuities')
    return {'schema':1,'state':'observed_not_certified','records_first':len(sign),
       'records_second':len(post),'matched':raw['matched'],'mismatch':raw['mismatch'],
       'unavailable':raw['unavailable'],'added':len(post.keys()-sign.keys()),
       'removed':len(sign.keys()-post.keys()),'changed':changed,
       'held_records':held,'metadata_stable':bool(stable),
       'current_clock_discontinuities':clock if type(clock) is int and clock>=0 else None,
       'clock_mapping_verified':False,'inventory_fence_verified':False,
       'exposure_inventory_verified':False,'training_membership_verified':False,
       'cutover_authorized':False,'production_ready':False}
