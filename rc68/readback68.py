"""Aggregate-only fixed RC68 readback schema, never private rows."""
import json
M68_REPORT='gen2-preflight-rc68.json'
M68_STATUS='gen2-preflight-rc68-status.json'
M68_COUNTS=('records_first','records_second','matched','mismatch','unavailable','added','removed','changed','held_records')
M68_FALSE=('clock_mapping_verified','inventory_fence_verified','exposure_inventory_verified','training_membership_verified','cutover_authorized','production_ready')
M68_STATES=('not_started','running','completed','failed','connector_failed')
def m68_validate(r):
    keys=set(M68_COUNTS+M68_FALSE+('schema','state','metadata_stable','current_clock_discontinuities'))
    if not isinstance(r,dict) or set(r)!=keys or r['schema']!=1 or r['state']!='observed_not_certified':raise ValueError('invalid report schema')
    if any(type(r[k]) is not int or not 0<=r[k]<=50000 for k in M68_COUNTS):raise ValueError('invalid count')
    if sum(r[k] for k in ('matched','mismatch','unavailable'))!=r['records_first']:raise ValueError('invalid hash partition')
    if r['records_first']-r['removed']+r['added']!=r['records_second'] or r['held_records']>r['records_first'] or r['changed']>min(r['records_first'],r['records_second']):raise ValueError('invalid catalog partition')
    if type(r['metadata_stable']) is not bool or any(r[k] is not False for k in M68_FALSE):raise ValueError('uncertified gate')
    if r['metadata_stable'] and any(r[k] for k in ('added','removed','changed')):raise ValueError('invalid stability')
    c=r['current_clock_discontinuities']
    if c is not None and (type(c) is not int or not 0<=c<=50000):raise ValueError('invalid clock counter')
    return r

def m68_readback(home,reader):
    root=home/'BarkPrint-Development'
    state='not_started'
    try:
        st=json.loads(reader(root,M68_STATUS,65536))
        if set(st)=={'schema','state'} and st['schema']==1 and st['state'] in M68_STATES:state=st['state']
    except (OSError,ValueError,TypeError):pass
    report=None
    try:report=m68_validate(json.loads(reader(root,M68_REPORT,65536)))
    except (OSError,ValueError,TypeError,KeyError):pass
    return {'state':state,'latest_successful_report':report}
