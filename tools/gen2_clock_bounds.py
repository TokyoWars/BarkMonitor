"""Conservative epoch classification for verified UTC uncertainty envelopes.

Source-only; it does not create a time anchor, infer clock accuracy from counters,
change the existing ordinance timeline or choose a production cutoff. A trusted
local collector must independently establish both endpoint bounds and recording
identity. Wide certified bounds can safely decide an epoch even when precise
historical UTC mapping cannot be recovered. Unknown/ambiguous stays unassigned.
"""

def _valid(x):
    return type(x) is int and x >= 0

def classify(bounds, cutoff_us):
    if not _valid(cutoff_us):
        raise ValueError('invalid hypothetical cutoff')
    if not isinstance(bounds, dict):
        return 'uncertified'
    if bounds.get('source_verified') is not True or bounds.get('identity_verified') is not True:
        return 'uncertified'
    sl,sh,el,eh=(bounds.get(k) for k in ('start_low_us','start_high_us','end_low_us','end_high_us'))
    if not all(_valid(x) for x in (sl,sh,el,eh)) or not sl<=sh or not el<=eh or not sl<eh or sh>=eh or sl>=el:
        return 'uncertified'
    # Bounds are an envelope, not a guessed exact interval. Half-open policy
    # accepts end at cutoff as old, start at cutoff as new, strict crossing.
    if eh<=cutoff_us:
        return 'generation_1'
    if sl>=cutoff_us:
        return 'generation_2'
    if sh<cutoff_us<el:
        return 'bridge'
    return 'uncertified'

def aggregate(records, cutoff_us):
    if not _valid(cutoff_us):
        raise ValueError('invalid hypothetical cutoff')
    counts=dict(generation_1=0,generation_2=0,bridge=0,uncertified=0)
    for record in records:
        counts[classify(record, cutoff_us)]+=1
    return {'epoch_counts':counts,'catalog_records':sum(counts.values()),
            'clock_mapping_verified':False,'cutover_authorized':False,
            'production_ready':False,'cohort_verified':False}
