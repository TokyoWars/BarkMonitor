"""Source-only RC68 status-first readback contract. Never executes an audit.
No private paths, rows, exception strings, timestamps of recordings, or model actions
are returned. Callers supply the existing fixed-path bounded reader.
"""
import hashlib
import json
import time

STATUS = 'gen2-preflight-rc68-status.json'
REPORT = 'gen2-preflight-rc68.json'
LIMIT = 65536
MAX_AGE = 1860
STAGES = frozenset(('precheck', 'catalog_first', 'integrity', 'catalog_second',
                    'validate_report', 'persist_report', 'connector_verify', 'reload'))
FAILURES = frozenset(('deadline', 'protection_or_health', 'inventory_or_source',
                      'report_invalid', 'storage_io', 'connector_verification',
                      'reload_unverified', 'unexpected'))
TERMINAL = frozenset(('completed', 'failed', 'connector_failed'))
LEGACY = frozenset(('not_started', 'running', 'completed', 'failed', 'connector_failed', 'interrupted', 'unavailable'))
COUNTS = ('records_first','records_second','matched','mismatch','unavailable','added','removed','changed','held_records')
GATES = ('clock_mapping_verified','inventory_fence_verified','exposure_inventory_verified','training_membership_verified','cutover_authorized','production_ready')

def report_digest(report):
    return hashlib.sha256(json.dumps(report,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()

def valid_report(r):
    if not isinstance(r,dict) or set(r)!=set(COUNTS+GATES+('schema','state','metadata_stable','current_clock_discontinuities')):
        raise ValueError('report shape')
    if type(r['schema']) is not int or r['schema']!=1 or r['state']!='observed_not_certified': raise ValueError('report version')
    if any(type(r[x]) is not int or not 0<=r[x]<=50000 for x in COUNTS): raise ValueError('count')
    a,b=r['records_first'],r['records_second']; rm,add=r['removed'],r['added']
    if r['matched']+r['mismatch']+r['unavailable']!=a: raise ValueError('hash partition')
    if rm>a or add>b or a-rm+add!=b or r['changed']>a-rm or r['held_records']>a: raise ValueError('catalog partition')
    if type(r['metadata_stable']) is not bool or any(r[x] is not False for x in GATES): raise ValueError('gate')
    if r['metadata_stable'] and (rm or add or r['changed']): raise ValueError('stability')
    c=r['current_clock_discontinuities']
    if c is not None and (type(c) is not int or not 0<=c<=50000): raise ValueError('clock')
    return r

def _digest(v):
    return isinstance(v,str) and len(v)==64 and all(c in '0123456789abcdef' for c in v)

def status_record(state, stage, epoch, failure=None, digest=None):
    """Strict local status writer payload only; this function does no I/O."""
    if state not in TERMINAL|{'running'} or stage not in STAGES or type(epoch) is not int or epoch<0: raise ValueError('status')
    if state in ('failed','connector_failed'):
        if failure not in FAILURES: raise ValueError('failure')
    elif failure is not None: raise ValueError('failure')
    if digest is not None and not _digest(digest): raise ValueError('digest')
    if state=='completed' and (stage not in ('persist_report','reload') or digest is None): raise ValueError('completion')
    if state=='connector_failed' and (stage not in ('connector_verify','reload') or digest is None): raise ValueError('connector failure')
    if state=='failed' and digest is not None: raise ValueError('failed report')
    if state=='running' and digest is not None: raise ValueError('running report')
    return {'schema':2,'state':state,'stage':stage,'updated_epoch':epoch,'failure_code':failure,'report_sha256':digest}

def failure_code(stage, exc):
    """Only closed stage/type taxonomy; never serialize str(exc) or traceback."""
    if isinstance(exc, TimeoutError): return 'deadline'
    if stage=='precheck': return 'protection_or_health'
    if stage in ('catalog_first','integrity','catalog_second'): return 'inventory_or_source'
    if stage=='validate_report': return 'report_invalid'
    if stage=='persist_report': return 'storage_io'
    if stage=='connector_verify': return 'connector_verification'
    if stage=='reload': return 'reload_unverified'
    return 'unexpected'

def _read(root, name, reader):
    try:
        raw=reader(root,name,LIMIT)
        if not isinstance(raw,(bytes,str)) or len(raw)>LIMIT: return 'invalid',None
        return 'present',json.loads(raw)
    except FileNotFoundError: return 'missing',None
    except (OSError,ValueError,TypeError,KeyError): return 'unavailable',None

def readback(home, reader, now=None):
    """Never schedules, reruns, installs, writes or requires audit success."""
    root=home/'BarkPrint-Development'
    now=time.time() if now is None else now
    sr,s=_read(root,STATUS,reader); rr,r=_read(root,REPORT,reader)
    out={'status_schema':None,'state':'unavailable','stage':None,'failure_code':None,
         'report_state':'unavailable','current_report':None,'previous_report':None,
         'production_ready':False,'cutover_authorized':False}
    try:
        r=valid_report(r) if rr=='present' else None
    except (ValueError,TypeError,KeyError): r=None; rr='invalid'
    out['report_state']='unlinked' if r is not None else rr
    if r is not None: out['previous_report']=r
    if sr=='missing': out['state']='not_started'; return out
    if sr!='present' or not isinstance(s,dict): return out
    try:
        if set(s)=={'schema','state','updated_epoch'} and type(s['schema']) is int and s['schema']==1 and s['state'] in LEGACY and type(s['updated_epoch']) is int and s['updated_epoch']>=0:
            out.update(status_schema=1,state=s['state'])
            # RC68 status has no report linkage; never call old report current.
            if s['state']=='completed': out['state']='completed_unlinked' if r is not None else 'unavailable'
        elif set(s)=={'schema','state','stage','updated_epoch','failure_code','report_sha256'} and type(s['schema']) is int and s['schema']==2:
            status_record(s['state'],s['stage'],s['updated_epoch'],s['failure_code'],s['report_sha256'])
            out.update(status_schema=2,state=s['state'],stage=s['stage'],failure_code=s['failure_code'])
            if s['report_sha256'] is not None:
                if r is not None and report_digest(r)==s['report_sha256']:
                    out.update(current_report=r,previous_report=None,report_state='linked')
                else:
                    out['report_state']='digest_mismatch_or_missing'
                    if s['state']=='completed': out['state']='unavailable'
        else: return out
        if out['state']=='running' and not 0<=now-s['updated_epoch']<=MAX_AGE: out['state']='interrupted'
    except (ValueError,KeyError,TypeError):
        out.update(status_schema=None,state='unavailable',stage=None,failure_code=None,current_report=None)
    return out
