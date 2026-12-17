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


def sr_reserved(row):
    """Pre-score deterministic partition of prospective periodic audits (25%)."""
    return row.get('source')=='audit' and row['start']>=SR_CUTOFF and int(hashlib.sha256(('v05-independent-audit-v1:'+row['id']).encode()).hexdigest(),16)%4==0


class ShadowIndex:
    def __init__(self, live):
        self.blocks={};self.ends={};self.windows={};self.errors=[];self.bytes=0
        try:
            runs=Path(live)/'runs'
            if runs.is_symlink():raise ValueError('Unsafe run directory')
            ids=sorted((p.name for p in runs.iterdir() if SR_RUN.fullmatch(p.name) and not p.is_symlink() and p.is_dir()),reverse=True)
        except (OSError,ValueError) as e:
            self.errors.append('Run inventory: '+type(e).__name__);return
        if len(ids)>32:self.errors.append('Older runs omitted by 32-run observation bound')
        for run in ids[:32]:
            prefix='runs/'+run+'/'
            try:w=sr_json(live,prefix+'v05-shadow-status.json')
            except FileNotFoundError:continue # pre-v0.5 sessions
            except (OSError,ValueError,TypeError) as e:self.errors.append(run+': '+type(e).__name__);continue
            try:
                b=sr_json(live,prefix+'report.json');sr_pair(b,w,run)
                raw=sr_read(live,prefix+'v05-shadow-blocks.jsonl',min(32*1024**2,SR_LIMIT-self.bytes));self.bytes+=len(raw)
                blocks=[];windows=[];seen=set();prev=-math.inf
                for line in raw[:raw.rfind(b'\n')+1].splitlines():
                    x=json.loads(line);end=sr_epoch(x['block_end_utc']);frame=x['block_end_frame'];segment=x['segment']
                    if type(frame) is not int or frame<192000 or frame%96000 or type(segment) is not int or segment<0 or end<prev or (segment,frame) in seen or not isinstance(x['windows'],list) or len(x['windows'])>16:raise ValueError('Invalid scored block')
                    seen.add((segment,frame));prev=end;ws=[];frames=set()
                    for q in x['windows']:
                        f=q['frame'];t=sr_num(q['epoch_approx']);a=q['v04_strong'];z=q['v05_strong']
                        if type(f) is not int or f in frames or not frame-108000<=f<=frame-24000 or abs(t-(end+(f-frame)/48000))>.01 or q['duration_seconds']!=.5 or type(a) is not bool or type(z) is not bool or not(a or z):raise ValueError('Invalid scored window')
                        frames.add(f);ws.append((t,a,z,segment))
                    if (sum(z and not a for t,a,z,g in ws),sum(a and not z for t,a,z,g in ws),sum(a and z for t,a,z,g in ws))!=(x['v05_only'],x['v04_only'],x['both']):raise ValueError('Invalid disagreement counts')
                    blocks.append((end,segment,frame,ws));windows.extend(ws)
                self.blocks[run]=blocks;self.ends[run]=[b[0] for b in blocks];self.windows[run]=sorted(windows)
            except (OSError,ValueError,TypeError,KeyError,OverflowError,AttributeError) as e:self.errors.append(run+': '+type(e).__name__)

    def clip_windows(self,row):
        run=row['id'].split('/')[0]
        if run not in self.blocks or row['source'] not in ('live','audit','shadow'):return []
        a,b=row['start'],row['end'];es=self.ends[run];out=[]
        for end,seg,frame,ws in self.blocks[run][bisect.bisect_left(es,a-.01):bisect.bisect_right(es,b+2.3)]:
            out.extend(w for w in ws if a-.01<=w[0] and w[0]+.5<=b+.01)
        return out

    def disagreement(self,row):
        ws=self.clip_windows(row)
        return sum(z and not a for t,a,z,g in ws),sum(a and not z for t,a,z,g in ws)

    def audit_flags(self,row):
        # Existing scheduled audit WAV is exactly ten seconds ending at a block boundary.
        # No negative inference unless all five two-second blocks are present in one segment.
        if row['source']!='audit' or abs(row['end']-row['start']-10)>.01:return None
        run=row['id'].split('/')[0];es=self.ends.get(run,[]);bs=self.blocks.get(run,[]);selected=[]
        for i in range(1,6):
            want=row['start']+i*2;j=bisect.bisect_left(es,want-.01)
            if j==len(es) or abs(es[j]-want)>.01:return None
            selected.append(bs[j])
        if len({x[1] for x in selected})!=1 or any(b[2]-a[2]!=96000 for a,b in zip(selected,selected[1:])):return None
        ws=[w for block in selected for w in block[3] if row['start']-.01<=w[0] and w[0]+.5<=row['end']+.01]
        return any(w[1] for w in ws),any(w[2] for w in ws)

    def audit_summary(self, rows, reviews, verify, start, end):
        counts={k:{'clips':0,'v04_strong':0,'v05_strong':0} for k in ('T','O','N')};excluded=collections.Counter();n=0;seen=set();spans=[]
        for old in sorted(reviews.values(),key=lambda r:r['start']):
            if old.get('provenance',{}).get('queue_mode')!='independent' or not start<=old['start']<old['end']<=end:continue
            if n>=100:excluded['report_limit']+=1;continue
            n+=1;r=rows.get(old['id']);lab=old['label']
            if lab not in counts:excluded['unsure']+=1;continue
            if not r or r['sha256']!=old['sha256'] or abs(r['start']-old['start'])>.01 or abs(r['end']-old['end'])>.01 or not sr_reserved(r):excluded['provenance']+=1;continue
            if r['sha256'] in seen or any(a<r['end']+120 and b>r['start']-120 for a,b in spans):excluded['related_or_duplicate']+=1;continue
            flags=self.audit_flags(r)
            if flags is None:excluded['incomplete_scored_coverage']+=1;continue
            try:verify(r)
            except (OSError,ValueError,KeyError,EOFError,wave.Error):excluded['audio_verification']+=1;continue
            seen.add(r['sha256']);spans.append((r['start'],r['end']));c=counts[lab];c['clips']+=1;c['v04_strong']+=flags[0];c['v05_strong']+=flags[1]
        return {'counts':counts,'excluded':dict(excluded),'model_sha256':SR_MODEL,'production_ready':False,'note':'Frozen-model clip-level results on reserved periodic audits. Not population recall or source identity validation. Future training must exclude these audits.'}

    def timeline(self, rows, start, end):
        # The same-run recording index is not a hash check. Never report lead span as barking duration.
        intervals=collections.defaultdict(list)
        for r in rows.values():
            if r['source'] in ('live','audit','shadow') and r['start']<end and r['end']>start:intervals[r['id'].split('/')[0]].append((r['start'],r['end']))
        for v in intervals.values():v.sort()
        leads=[];total=collections.Counter()
        for run,ws in self.windows.items():
            coverage=intervals[run];starts=[x[0] for x in coverage];maxends=[]
            for a,b in coverage:maxends.append(max(b,maxends[-1] if maxends else b))
            lead=None
            for t,a,z,g in ws:
                if t<start or t+.5>end:continue
                k=bisect.bisect_right(starts,t+.01)-1;linked=k>=0 and maxends[k]>=t+.5-.01
                kind='both' if a and z else 'v04_only' if a else 'v05_only';total[kind]+=1
                if not linked:total['unlinked']+=1
                if kind=='v05_only' and not linked:total['v05_only_unlinked']+=1
                if lead is None or g!=lead['segment'] or t-lead['end']>60:
                    lead={'run_id':run,'segment':g,'start':t,'end':t+.5,'window_union_seconds':.5,'windows':1,'unlinked_windows':int(not linked),'v05_only_windows':int(kind=='v05_only')};leads.append(lead)
                else:
                    lead['window_union_seconds']+=max(0,t+.5-max(t,lead['end']));lead['end']=max(lead['end'],t+.5);lead['windows']+=1;lead['unlinked_windows']+=int(not linked);lead['v05_only_windows']+=int(kind=='v05_only')
        leads.sort(key=lambda x:x['start'],reverse=True)
        return {'leads':leads[:50],'total_leads':len(leads),'counts':dict(total),'errors':self.errors[:20],'note':'Unverified strong windows, grouped within 60s and one run/segment. Gaps are unknown. Window union is detector-positive time, not verified barking duration. Linked means indexed same-run WAV coverage, not hash verification or proof of identity.'}
