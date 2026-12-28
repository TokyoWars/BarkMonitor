#!/usr/bin/env python3
"""RC66 local metadata audit; stdout contains aggregates only, never rows/notes/audio.
No dashboard imports, fitting, network, writes, recorder controls or evidence changes.
Run as the existing recorder account with Python 3.9+.
"""
import argparse
import collections as C
import hashlib
import json
import math
from pathlib import Path
import re
import wave

PREFIX = '[Sound events v1 (0.1s): '
TAGS = set('target other_dog unsure_dog wind leaves water birds rooster aircraft vehicles machinery other'.split())
SHA = re.compile(r'[0-9a-f]{64}\Z')
ORIGINAL = re.compile(r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}/bark-[0-9a-fA-F-]{36}\.wav\Z')
IMPORTS = {
    'BarkPrint-validation-results.json':'3f478a058b677010114ca09566798da8e155c3d9f781a97b5118ae22ddfe1c14',
    'BarkPrint-validation-batch2-results.json':'1c32967df11c41a61fff930e400bf29f3e7f8adef56157119662cc09c5d877d4'
}
MAX = 64 * 1024 * 1024

def digest(data):
    return hashlib.sha256(data).hexdigest()

def safe_file(root, rel):
    if root.is_symlink():
        raise ValueError('unsafe root')
    p = root
    for part in rel.split('/'):
        if not part or part in ('.','..') or '\\' in part:
            raise ValueError('unsafe relative path')
        p = p / part
        if p.is_symlink():
            raise ValueError('unsafe symlink')
    if not p.is_file():
        raise FileNotFoundError()
    return p

def read(root, rel, limit=MAX):
    p = safe_file(root, rel)
    with p.open('rb') as f:
        data = f.read(limit+1)
    if len(data) > limit:
        raise ValueError('oversized store')
    return data

def key(row):
    return row['id']+'|'+row['sha256']

def label_counts(rows, field='label'):
    return dict(C.Counter(r[field] for r in rows))

def markers(whole):
    raw=C.Counter(); relative=C.defaultdict(set); absolute=C.defaultdict(set)
    same_relative_different_absolute=C.defaultdict(set)
    invalid=0; other=set(); mixed=0
    for r in whole.values():
        sha=r['sha256']
        if not SHA.fullmatch(sha):raise ValueError('bad identity')
        cohort='independent' if r.get('provenance',{}).get('queue_mode')=='independent' else 'development'
        if r['label']=='O' or (r.get('provenance',{}).get('suggested_decision')=='no' and r.get('provenance',{}).get('suggested_reason')=='other_dog'):
            other.add(sha)
        note=r.get('notes') or ''
        if not note.startswith(PREFIX):continue
        head,sep,_=note.partition('\n')
        events=head[len(PREFIX):-1].split(';')
        parsed=[]
        try:
            if not sep or not head.endswith(']') or not 1<=len(events)<=50:raise ValueError()
            last=-1
            for e in events:
                m=re.fullmatch(r'(0|[1-9][0-9]{0,3})=([a-z_]+)',e)
                if not m:raise ValueError()
                pos=int(m[1]);tag=m[2]
                if tag not in TAGS or not last<=pos<=math.floor((r['end']-r['start'])*10+1e-7):raise ValueError()
                parsed.append((pos,tag));last=pos
        except (ValueError, TypeError, KeyError):
            invalid+=1;continue
        found=False
        for pos,tag in parsed:
            k=cohort+'/'+tag
            a=round(r['start']*48000)+4800*pos
            raw[k]+=1;relative[k].add((sha,pos));absolute[k].add((sha,a))
            same_relative_different_absolute[k,sha,pos].add(a)
            if tag=='other_dog':found=True;other.add(sha)
        mixed+=int(found and r['label']=='N')
    collision=C.Counter(k for (k,sha,pos),values in same_relative_different_absolute.items() if len(values)>1)
    return {'raw':dict(raw),'source59_relative_dedup':{k:len(v) for k,v in relative.items()},
            'absolute_frame_dedup':{k:len(v) for k,v in absolute.items()},
            'relative_key_different_absolute_groups':dict(collision),'invalid_note_headers':invalid,
            'other_dog_marked_no_barking':mixed},other

def archive_imports(archive, whole, history):
    out={}
    for name,expected in IMPORTS.items():
        try:
            raw=read(archive,name,1024**2)
            if digest(raw)!=expected:
                out[name]={'status':'hash_mismatch'};continue
            d=json.loads(raw)
            if d['schema']!='barkprint-listening-validation-v1' or not isinstance(d['reviews'],list):
                raise ValueError()
            c=C.Counter()
            for r in d['reviews']:
                k=key(r);current=whole.get(k)
                c['rows']+=1
                c['absent_current' if current is None else 'same_current' if current['label']==r['label'] else 'changed_current']+=1
                c['historical_match']+=int(any(x['label']==r['label'] for x in history.get(k,())))
            out[name]={'status':'verified','counts':dict(c)}
        except FileNotFoundError:out[name]={'status':'missing_at_expected_path'}
        except (ValueError,TypeError,KeyError,OSError):out[name]={'status':'invalid_or_unreadable'}
    return out

def long_originals(root, windows):
    by=C.defaultdict(list)
    for r in windows.values():
        by[r['session']+'/'+r['name']].append(r)
    out=C.Counter();labels=C.Counter()
    for cid,rows in by.items():
        if not ORIGINAL.fullmatch(cid):out['invalid_original_id']+=1;continue
        try:
            p=safe_file(root,cid)
            before=p.stat()
            with wave.open(str(p),'rb') as w:
                rate=w.getframerate();frames=w.getnframes()
                if rate<=0:raise ValueError()
                seconds=frames/rate
                if seconds<=600:continue
                out['long_header_files']+=1
                if w.getparams()[:3]!=(1,2,48000) or w.getcomptype()!='NONE':
                    out['format_mismatch']+=1;continue
            out['over_64_mib' if before.st_size>MAX else 'within_64_mib']+=1
            expected={r['sha256'] for r in rows}
            if len(expected)!=1 or not all(SHA.fullmatch(v) for v in expected):
                out['ambiguous_expected_hash']+=1;continue
            h=hashlib.sha256()
            # Only long sample-labelled originals; streaming checksum, no decoding.
            with p.open('rb') as f:
                for chunk in iter(lambda:f.read(1024**2),b''):h.update(chunk)
            after=p.stat()
            if (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):
                out['changed_during_read']+=1;continue
            if h.hexdigest() not in expected:out['hash_mismatch']+=1;continue
            out['verified_long_files']+=1
            for r in rows:
                a,b=r['offset']
                if 0<=a<b<=seconds+.01:
                    labels[r['label']]+=1
                else:out['invalid_window_bounds']+=1
        except (OSError,ValueError,TypeError,KeyError,EOFError,wave.Error):
            out['unreadable_or_invalid_original']+=1
    return {'counts':dict(out),'verified_long_window_counts':dict(labels),
            'limitation':'WAV header/hash audit only; not catalog membership, closure-log or protected-cohort certification'}

def audit(home):
    root=home/'BarkMonitor'; dev=home/'BarkPrint-Development'; archive=home/'Documents'/'BarkMonitor-Archive'
    paths={'whole':(root,'target-dog-validation-v1.json'),
           'active':(dev,'historical-active-labels-v1.json'),
           'short':(dev,'rc33-excerpt-reviews.json'),
           'legacy':(root,'reviews-v02.jsonl'),
           'windows':(root,'sample-labels-v082.json')}
    raw={k:read(*v) for k,v in paths.items()}
    # Incident review is optional in RC66; it is evidence review, not training truth.
    incident_path=(dev,'rc62-incident-reviews.json')
    try:
        incident_raw=read(*incident_path)
    except FileNotFoundError:
        incident_raw=None
    incidents=json.loads(incident_raw) if incident_raw is not None else {'format':1,'reviews':{},'history':[]}
    if incidents['format']!=1:raise ValueError('incident schema')
    d=json.loads(raw['whole']);whole=d['reviews'];hist=d['history']
    if d['schema']!=1 or not isinstance(whole,dict) or not isinstance(hist,list):raise ValueError('whole store schema')
    active_doc=json.loads(raw['active']);quick_doc=json.loads(raw['short'])
    if active_doc['schema']!=1 or quick_doc['schema']!=1:raise ValueError('excerpt schema')
    active=active_doc['labels'];quick=quick_doc['labels'];windows=json.loads(raw['windows'])
    history=C.defaultdict(list)
    for r in hist:history[key(r)].append(r)
    mismatch=sum(not history.get(k) or any(history[k][-1].get(f)!=r.get(f) for f in ('label','notes')) for k,r in whole.items())
    mark,other=markers(whole)
    short={k:r for k,r in quick.items() if not k.startswith('recheck37|')}
    # Do not expose protected blind labels or per-record membership.
    other.update(r['sha256'] for r in active.values() if r['label']=='O')
    other.update(r['sha256'] for r in short.values() if r['label']=='O')
    legacy={}
    for line in raw['legacy'].splitlines():
        if line.strip():
            r=json.loads(line);legacy[r['session'],r['name']]=r
    result={'schema':1,'state':'aggregate_local_metadata_only','recordings_modified':False,
            'whole':{'current':len(whole),'history':len(hist),'superseded':len(hist)-len(whole),
                     'latest_mismatch':mismatch,'history_only':len(set(history)-set(whole)),
                     'undo':len(d.get('undo_history',[])),
                     'counts':label_counts(whole.values()),'marks':mark},
            'active':{'count':len(active),'counts':label_counts(active.values())},
            'short':{'raw':len(quick),'reportable':len(short),'blind_withheld':len(quick)-len(short),
                     'counts':label_counts(short.values()),'undo':len(quick_doc['undo_history'])},
            'distinct_other_dog_audio_nonblind_short_scope':len(other),
            'legacy':{'raw':sum(bool(x.strip()) for x in raw['legacy'].splitlines()),'effective':len(legacy),'counts':label_counts(legacy.values(),'status')},
            'windows':{'count':len(windows),'counts':label_counts(windows.values())},
            'incident_evidence_only':{'current':len(incidents['reviews']),'history':len(incidents['history']),
                'decisions':label_counts(incidents['reviews'].values(),'decision'),'store_present':incident_raw is not None},
            'imports':archive_imports(archive,whole,history),
            'long_originals':long_originals(root,windows),
            'training_membership_verified':False,
            'open_gate':'Exact historical model membership and full corpus partitions need separate provenance audit; no fit was run.'}
    result['source_snapshot_sha256']={k:digest(v) for k,v in raw.items()}
    # Refuse stale cross-store result if any source changed during collection.
    try:
        end_incident=read(*incident_path)
    except FileNotFoundError:
        end_incident=None
    result['snapshot_stable']=incident_raw==end_incident and all(digest(read(*v))==result['source_snapshot_sha256'][k] for k,v in paths.items())
    return result

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--home',type=Path,default=Path.home(),help='Recorder account home, containing the fixed BarkMonitor stores')
    a=p.parse_args()
    try:
        d=audit(a.home)
        if not d['snapshot_stable']:
            print(json.dumps({'state':'retry_snapshot_changed'}));return 2
        print(json.dumps(d,indent=2,sort_keys=True));return 0
    except (OSError,ValueError,TypeError,KeyError,AttributeError,EOFError) as e:
        print(json.dumps({'state':'incomplete_or_unreadable','error_type':type(e).__name__}));return 2
if __name__=='__main__':
    raise SystemExit(main())
