"""Private Gen2 collector draft; no CLI, remote endpoint, writes or fit.

Uses the existing exact-source Research67 audit and DogValidation.verified.
Two reads bound a closed-catalog observation; they do NOT establish an atomic
capture fence, complete exposure registry, or validated capture clock. Until
those are established by the trusted local runtime, the preview fails closed.
"""
import hashlib
import math
from gen2_preflight import preview, _digest, _sha

STORE_MAP = {'whole':'whole','active':'active','short':'quick','legacy':'legacy',
             'windows':'windows','incidents':'incidents','historical_imports':'imports'}

def _us(x):
    if type(x) not in (int,float) or not math.isfinite(x) or x<0:
        return None
    return round(x*1_000_000)

def _identity_catalog(context):
    return {k:{'id':k,'sha256':v.get('sha256'),'start_us':_us(v.get('start')),
               'end_us':_us(v.get('end')),'source':v.get('source')}
            for k,v in context['catalog'].items()}

def collect(adapter, dashboard, worker, home, guard, hypothetical_cutoff_us):
    """Return aggregate-only preview; private audio and metadata never leave.
    Called only inside a future approved fixed local maintenance worker.
    Guard must check runtime liveness and concurrency, not stop capture.
    """
    if type(hypothetical_cutoff_us) is not int or hypothetical_cutoff_us<0:
        raise ValueError('invalid hypothetical preview cutoff')
    guard()
    cutoff=hypothetical_cutoff_us/1_000_000
    _, a=adapter.audit(dashboard,worker,home,guard,cutoff)
    catalog_a=_identity_catalog(a)
    raw_status={}
    for k, x in a['catalog'].items():
        guard()
        try:
            claimed=x.get('sha256')
            if not _sha(claimed):raise ValueError('missing hash')
            raw=a['inventory'].verified(x)
            raw_status[k]=hashlib.sha256(raw).hexdigest()==claimed
        except (OSError,ValueError,KeyError,TypeError):
            raw_status[k]=False
    guard()
    _, b=adapter.audit(dashboard,worker,home,guard,cutoff)
    catalog_b=_identity_catalog(b)
    def snapshot(c, catalog):
        stores={}
        for key,source in STORE_MAP.items():
            present=source in c['snapshot']
            if key=='historical_imports' and c['snapshot'].get('missing_imports'):
                present=False
            stores[key]={'status':'verified' if present else 'unverified',
                         'sha256':_digest(c['snapshot'][source]) if present else None}
        stores['holdouts']={'status':'unverified','sha256':_digest(c['pool'])}
        rows=[]
        for k,r in catalog.items():
            valid=(catalog_a.get(k)==catalog_b.get(k) and raw_status.get(k,False))
            rows.append(dict(r,raw_sha_verified=bool(valid),clock_verified=False,
                             closed=False))
        direct=sorted(k for k,v in c['direct'].items() if v)
        return dict(fence_verified=False,fence_sha256=None,inventory_complete=False,
                    clock_mapping_verified=False,protection_complete=False,
                    stores=stores,records=rows,protected_ids=direct,
                    previously_exposed_hashes=[])
    result=preview(snapshot(a,catalog_a),snapshot(b,catalog_b),
                   hypothetical_cutoff_us)
    result['observed_catalog']={'first':len(catalog_a),'second':len(catalog_b),
        'added':len(catalog_b.keys()-catalog_a.keys()),
        'removed':len(catalog_a.keys()-catalog_b.keys()),
        'changed':sum(catalog_a[k]!=catalog_b[k] for k in catalog_a.keys()&catalog_b.keys()),
        'raw_hash_verified_stable':sum(bool(raw_status.get(k)) and catalog_a[k]==catalog_b[k]
                                      for k in catalog_a.keys()&catalog_b.keys()),
        'raw_hash_failed_first':sum(not v for v in raw_status.values())}
    result['collector_complete']=False
    return result
