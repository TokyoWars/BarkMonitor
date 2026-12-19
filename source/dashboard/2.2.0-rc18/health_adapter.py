# RC13 read-only observations; never change capture, retention or evidence.
import bisect
import collections
import datetime as dt
import hashlib
import json
import math
import os
import re
import stat
import time
import wave
from pathlib import Path

SR_RUN = re.compile(r'\d{8}T\d{6}Z-[0-9a-f]{8}\Z')
SR_MODEL = 'd90fb80faa02dd2321e9ca8d844de4d159679bcc23cda8094608b09abf4391b8'
SR_REF = 'a5e4c29be35beee08247ec051439f18cb03f9c0330a5f9a0d1fa893cd4c1dfdc'
SR_BASE = '610ee37caf53e665f7b2b10300b3fbc24a712c65535e40badc8eb8c38c4fc0bb'
SR_CUTOFF = 1797483391.114272 # First verified live v0.5 run (2026-12-17 04:56:31 UTC).
SR_LIMIT = 64*1024**2


def sr_read(root, relative, limit):
    """Read fixed relative regular file, no symlink path components or hardlinks."""
    p = Path(root).absolute() / relative
    if any(x in ('.', '..') for x in Path(relative).parts) or Path(relative).is_absolute():
        raise ValueError('Unsafe observation path')
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    fd = os.open(p.anchor, flags | os.O_DIRECTORY)
    try:
        for part in p.parts[1:-1]:
            child = os.open(part, flags | os.O_DIRECTORY, dir_fd=fd)
            os.close(fd); fd = child
        leaf = os.open(p.name, flags, dir_fd=fd)
    finally:
        os.close(fd)
    with os.fdopen(leaf,'rb') as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > limit:
            raise ValueError('Invalid/oversized observation file')
        raw = f.read(limit+1)
    if len(raw)>limit: raise ValueError('Oversized observation file')
    return raw


def sr_json(root, relative):
    d = json.loads(sr_read(root,relative,256*1024))
    if not isinstance(d,dict): raise ValueError('Expected observation object')
    return d


def sr_epoch(s):
    d=dt.datetime.fromisoformat(s.replace('Z','+00:00'))
    if d.tzinfo is None: raise ValueError('Unzoned observation timestamp')
    return d.timestamp()


def sr_num(x):
    if type(x) not in (int,float) or not math.isfinite(x): raise ValueError('Invalid observation number')
    return float(x)


def sr_pair(base, worker, run):
    if not SR_RUN.fullmatch(run) or base.get('run_id')!=run or worker.get('run_id')!=run or type(base.get('pid')) is not int or worker.get('pid')!=base['pid'] or base.get('script_sha256')!=SR_BASE or base.get('reference_sha256')!=SR_REF or worker.get('model_sha256')!=SR_MODEL or worker.get('reference_sha256')!=SR_REF or worker.get('mode') not in ('metadata_only_live_shadow','audio_linked_live_shadow') or worker.get('suppression') is not False:
        raise ValueError('Shadow provenance mismatch')


def sr_health(live, now=None):
    """Same bounded aggregate contract for dashboard and remote read-only diagnostics."""
    now=time.time() if now is None else now
    try:
        b=sr_json(live,'status.json');run=b['run_id']
        if not SR_RUN.fullmatch(run):raise ValueError('Invalid run ID')
        w=sr_json(live,'runs/'+run+'/v05-shadow-status.json');sr_pair(b,w,run)
        age=now-sr_epoch(w['updated_utc']);last=now-sr_epoch(w['last_scored_utc']) if w.get('last_scored_utc') else None
        base_age=now-sr_epoch(b['updated_utc']);packet=now-sr_epoch(b['last_packet_utc'])
        out={k:w.get(k) for k in ('run_id','pid','model_sha256','mode','state','scored_blocks','submitted_blocks','dropped_blocks','pending_blocks','errors','v05_only_strong_windows','v04_only_strong_windows','both_strong_windows','max_processing_seconds','shadow_audio_saved','shadow_audio_missing','shadow_audio_bytes','shadow_audio_budget_bytes','last_scored_utc')}
        out.update(heartbeat_age_seconds=round(age,2),last_scored_age_seconds=round(last,2) if last is not None else None,fresh_running_report=(w['state']=='running' and b['status']=='running' and all(-2<=v<=30 for v in (age,base_age,packet)) and last is not None and -2<=last<=30),suppression=False,identity_validated=False)
        return out
    except (OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError) as e:
        return {'state':'unavailable','fresh_running_report':False,'error':type(e).__name__}


# RC18: independent live provenance, no false comparison with retired v0.4.
SR_STANDALONE_SHA = '1d0467512102be789d171e04fb034e2694eb396836e10fba9bdc68c0c50bff0c'
SR_STANDALONE_MODE = 'v05_independent_live'
SR_STANDALONE_VERSION = '0.5-dev1-independent'
SR_CAPTURE = 'fe4394fd4c499716e80ff07743a4cb96a088d22fe869fb4810dd9988e18dc988'
_sr_pair_legacy = sr_pair
_sr_health_legacy = sr_health

def sr_pair(base,worker,run):
    if worker.get('mode')!=SR_STANDALONE_MODE:
        return _sr_pair_legacy(base,worker,run)
    if not SR_RUN.fullmatch(run) or base.get('run_id')!=run or worker.get('run_id')!=run or type(base.get('pid')) is not int or worker.get('pid')!=base['pid'] or base.get('version')!=SR_STANDALONE_VERSION or base.get('mode')!=SR_STANDALONE_MODE or base.get('script_sha256')!=SR_STANDALONE_SHA or base.get('capture_sha256')!=SR_CAPTURE or base.get('model_sha256')!=SR_MODEL or worker.get('model_sha256')!=SR_MODEL or base.get('reference_sha256')!=SR_REF or worker.get('reference_sha256')!=SR_REF or base.get('v04_evaluated') is not False or worker.get('v04_evaluated') is not False or worker.get('suppression') is not False or base.get('suppression') is not False:
        raise ValueError('Standalone provenance mismatch')

def sr_health(live,now=None):
    now=time.time() if now is None else now
    try:
        b=sr_json(live,'status.json')
        if b.get('mode')!=SR_STANDALONE_MODE:return dict(_sr_health_legacy(live,now),diagnostics_adapter='rc18')
        run=b['run_id']
        if not SR_RUN.fullmatch(run):raise ValueError('Invalid run')
        w=sr_json(live,'runs/'+run+'/v05-shadow-status.json');sr_pair(b,w,run)
        age=now-sr_epoch(w['updated_utc']);base_age=now-sr_epoch(b['updated_utc'])
        last=now-sr_epoch(w['last_scored_utc']) if w.get('last_scored_utc') else None
        packet=now-sr_epoch(b['last_packet_utc']) if b.get('last_packet_utc') else None
        keys=('run_id','pid','model_sha256','mode','state','v04_evaluated','scored_blocks','submitted_blocks','dropped_blocks','pending_blocks','errors','v05_strong_windows','v05_candidate_audio_missing_windows','max_processing_seconds','shadow_audio_saved','shadow_audio_missing','shadow_audio_bytes','shadow_audio_budget_bytes','audit_submitted','audit_files','audit_audio_missing','audit_pending','audit_errors','last_scored_utc')
        r={k:w.get(k) for k in keys};r.update(diagnostics_adapter='rc18',heartbeat_age_seconds=round(age,2),last_scored_age_seconds=round(last,2) if last is not None else None,fresh_running_report=w['state']=='running' and b['status']=='running' and last is not None and packet is not None and all(-2<=x<=30 for x in (age,base_age,last,packet)),suppression=False,identity_validated=False)
        return r
    except (OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError) as e:return {'diagnostics_adapter':'rc18','state':'unavailable','fresh_running_report':False,'error':type(e).__name__}

def sr18_base(live,now=None):
    """Return verified standalone summary; None means legacy mode, not standalone."""
    now=time.time() if now is None else now
    try:
        r=sr_json(live,'status.json')
        if r.get('mode')!=SR_STANDALONE_MODE:return None
        w=sr_health(live,now)
        if w.get('mode')!=SR_STANDALONE_MODE:return {'version':SR_STANDALONE_VERSION,'mode':SR_STANDALONE_MODE,'status':'unavailable','fresh_running_report':False,'v05_shadow':w}
        keys=('version','mode','run_id','pid','status','started_utc','updated_utc','last_packet_utc','requested_uid','model_sha256','reference_sha256','reference_role','capture_sha256','script_sha256','capture_seconds','elapsed_seconds','scored_blocks','strong_windows','possible_windows','candidate_audio_files','candidate_audio_missing_windows','audit_files','audit_audio_missing','audit_pending','audit_errors','sample_discontinuities','clock_discontinuities','invalid_sample_timestamps','discarded_frames','pending_unscored_frames','max_processing_seconds','disk_free_bytes','utc_day_audio_bytes','audio_budget_bytes','minimum_free_bytes','mic_rms_dbfs','v04_evaluated')
        return {**{k:r.get(k) for k in keys},'heartbeat_age_seconds':round(now-sr_epoch(r['updated_utc']),2),'packet_age_seconds':round(now-sr_epoch(r['last_packet_utc']),2) if r.get('last_packet_utc') else None,'fresh_running_report':w['fresh_running_report'],'v05_shadow':w,'note':'Standalone v0.5 screening, no v0.4 predictions; original Apple recorder independent.'}
    except (OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError):return None
