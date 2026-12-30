"""Conservative sample-to-UTC envelopes for independently verified clock anchors.
No raw historical anchors are invented; no cutoff selection or certification.
A local collector must verify source, recording identity, anchor provenance,
sample continuity and bounded oscillator/rate error before providing this data.
"""
from gen2_clock_bounds import classify
MAX_RATE_ERROR_PPM=100_000
def integer(x):return type(x) is int and x>=0
def ceildiv(a,b):return -(-a//b)
def envelope(segment,frame):
    if not isinstance(segment,dict) or not all(segment.get(x) is True for x in ('anchor_source_verified','continuity_verified','rate_bound_verified')):
        return None
    s,e,sl,sh,el,eh,rate,ppm=(segment.get(k) for k in ('start_frame','end_frame','start_low_us','start_high_us','end_low_us','end_high_us','sample_rate','rate_error_ppm'))
    if not all(integer(x) for x in (frame,s,e,sl,sh,el,eh,rate,ppm)) or not s<=frame<=e or s>=e or sl>sh or el>eh or not 0<rate<=384000 or ppm>MAX_RATE_ERROR_PPM:return None
    # Rate error in elapsed microseconds per nominal sample, rounded outwards.
    def dt(n):
        return (n*(1_000_000-ppm)//rate,ceildiv(n*(1_000_000+ppm),rate))
    dl,dh=dt(frame-s);rl,rh=dt(e-frame)
    low=max(sl+dl,el-rh);high=min(sh+dh,eh-rl)
    if not 0<=low<=high:return None
    return low,high
def recording_bounds(record,segments):
    segments=tuple(segments)
    result={'source_verified':False,'identity_verified':False}
    if not isinstance(record,dict) or not all(record.get(x) is True for x in ('source_verified','identity_verified')):return result
    start,end=record.get('start_frame'),record.get('end_frame')
    run=record.get('run_id')
    if not isinstance(run,str) or not run or not integer(start) or not integer(end) or start>=end:return result
    # A recording may never silently interpolate across a discontinuity.
    candidates=[x for x in segments if isinstance(x,dict) and x.get('run_id')==run and integer(x.get('start_frame')) and integer(x.get('end_frame')) and x['start_frame']<=start<end<=x['end_frame']]
    if len(candidates)!=1:return result
    segment=candidates[0]
    # Overlapping or duplicate claimed segments are ambiguous, even if only one
    # happens to enclose the complete recording.
    for other in segments:
        if other is segment or not isinstance(other,dict) or other.get('run_id')!=run:continue
        if not integer(other.get('start_frame')) or not integer(other.get('end_frame')):return result
        if other['start_frame']<end and other['end_frame']>start:return result
    a,b=envelope(segment,start),envelope(segment,end)
    if a is None or b is None or a[0]>=b[0] or a[1]>=b[1]:return result
    return dict(source_verified=True,identity_verified=True,start_low_us=a[0],start_high_us=a[1],end_low_us=b[0],end_high_us=b[1])
def classify_record(record,segments,cutoff_us):
    return classify(recording_bounds(record,segments),cutoff_us)
