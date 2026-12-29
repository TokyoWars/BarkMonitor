"""Read-only Gen2 view contract; independent of production scoring.

This module builds display-only aggregate view data from a certified preview
receipt, local catalog assignments and exact UTC intervals. It NEVER sets a
cutoff, changes a recording, promotes a cohort, or calculates ordinance status.
No row identities or arbitrary caller data leave the return object's schema.
"""
from collections import Counter
from gen2_partition import union_split

SCOPES=('generation_1','generation_2','bridge','uncertified')
VIEWS=('generation_2','generation_1','all_history')

def build_view(assignments, spans, cutoff_us, preview_receipt, *,
               local_interval_proof=False, official_timeline_digest=None):
    """Shadow view only. No duration displayed unless exact intervals are proven.

    A crossing recording is counted once in all_history but visible by reference
    in either epoch; recorded membership and duration are separate quantities.
    """
    counts=Counter({k:0 for k in SCOPES})
    for row in assignments.values():
        e=row.get('epoch')
        if e not in SCOPES:raise ValueError('unknown epoch')
        counts[e]+=1
    n=sum(counts.values()); unknown=counts['uncertified']
    p=preview_receipt.get('preview',{})
    # A preview must refer to exactly the same record disposition counts.
    same=(p.get('catalog_records')==n and
          all(p.get('epoch_counts',{}).get(k,0)==counts[k] for k in SCOPES))
    if not same:
        raise ValueError('preview/catalog mismatch')
    ready_for_shadow=(preview_receipt.get('snapshot_checks_pass') is True and not unknown)
    # Even if the preview receipt agrees, exact intervals and complete evidence
    # must be proven by the local collector. A digest is not its own proof.
    dur=None
    if ready_for_shadow and local_interval_proof is True and isinstance(official_timeline_digest,str) and len(official_timeline_digest)==64 and all(c in '0123456789abcdef' for c in official_timeline_digest):
        q=union_split(spans,cutoff_us)
        dur={'generation_1':q['generation_1_us'],'generation_2':q['generation_2_us'],'all_history':q['total_us']}
    views={}
    for v in VIEWS:
        visible=n if v=='all_history' else counts[v]+counts['bridge']
        views[v]={'recording_references':visible,
                  'exclusive_recordings':counts[v] if v!='all_history' else n-unknown,
                  'shared_bridge_references':counts['bridge'],
                  'uncertified_recordings':unknown,
                  'known_union_us':None if dur is None else dur[v]}
    return {'status':'shadow_only' if ready_for_shadow else 'blocked_unverified_preview',
            'requested_default':'generation_2','effective_default':'all_history',
            'counts':dict(counts),'views':views,'duration_status':'verified_input_display_only' if dur is not None else 'unknown',
            'official_ordinance_source':'unchanged_unsplit_timeline',
            'cutover_authorized':False,'production_ready':False,
            'training_membership_verified':False}
