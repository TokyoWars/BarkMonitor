"""Bounded metadata-indexed lookup for surviving feedback audio.

Checks only exact source log references, then verifies candidate file bytes.
Returns aggregate counts, not filenames, audio, labels or individual results.
No metadata claim alone is a verified match. An unreferenced hash is not
proof of absent audio. Does not train, mutate files or certify completeness.
"""
import collections
import hashlib
import json
import os
import re
from pathlib import Path
import stat
import time
STORES=('historical-active-labels-v1.json','rc33-excerpt-reviews.json')
SHA=re.compile(r'[0-9a-f]{64}\Z')
RUN=re.compile(r'\d{8}T\d{6}Z-[0-9a-f]{8}\Z')
SESSION=re.compile(r'[0-9a-fA-F-]{36}\Z')
MAX_META=16*1024*1024
def open_fixed(homefd,parts,flags=os.O_RDONLY):
    if not parts or any(not isinstance(x,str) or not x or x in ('.','..') or '/' in x or '\\' in x for x in parts):raise ValueError('invalid path')
    current=os.dup(homefd)
    try:
        for part in parts[:-1]:
            new=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=current)
            os.close(current);current=new
        result=os.open(parts[-1],flags|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=current)
        return result
    finally:os.close(current)

def read_fixed(homefd,parts,limit):
    fd=open_fixed(homefd,parts)
    try:
        s=os.fstat(fd)
        if not stat.S_ISREG(s.st_mode) or not 0<=s.st_size<=limit:raise ValueError('invalid fixed file')
        with os.fdopen(os.dup(fd),'rb') as f:raw=f.read(limit+1)
        after=os.fstat(fd)
        if len(raw)!=s.st_size or (s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns)!=(after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns):raise ValueError('file changed')
        return raw
    finally:os.close(fd)

def roots_for(ident):
    if not isinstance(ident,str) or len(ident)>1000:return []
    parts=ident.split('/')
    if len(parts)<2 or any(not x or x in ('.','..') or '\\' in x for x in parts):return []
    if RUN.fullmatch(parts[0]):return [('live',['BarkPrint-Live','runs']+parts)]
    if SESSION.fullmatch(parts[0]):
        return [('original',['BarkMonitor']+parts),
                ('backup',['BarkMonitor-Backups','Pre-Migration-20261209-134356','data']+parts),
                ('backup',['BarkMonitor-Backup-20261209-103756','data']+parts)]
    return []


MAX_LOG=32*1024*1024
MAX_INDEX_BYTES=256*1024*1024
MAX_HASH_BYTES=1024*1024*1024
MAX_SECONDS=60
MAX_ENTRIES=5000
MAX_REFS=8
LOGS=('audits.jsonl','v05-standalone-blocks.jsonl','candidates.jsonl')

def log_prefix(homefd,parts,remaining):
    fd=open_fixed(homefd,parts)
    try:
        before=os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or before.st_size>MAX_LOG or before.st_size>remaining:raise ValueError('log bound')
        raw=bytearray()
        while len(raw)<before.st_size:
            chunk=os.read(fd,min(1024*1024,before.st_size-len(raw)))
            if not chunk:raise ValueError('log shortened')
            raw.extend(chunk)
        after=os.fstat(fd)
        if (before.st_dev,before.st_ino)!=(after.st_dev,after.st_ino) or after.st_size<before.st_size:raise ValueError('log replaced')
        return bytes(raw)
    finally:os.close(fd)

def find(home, *, hash_limit=MAX_HASH_BYTES, seconds=MAX_SECONDS):
    if type(hash_limit) is not int or not 0<hash_limit<=MAX_HASH_BYTES or type(seconds) is not int or not 0<seconds<=MAX_SECONDS:raise ValueError('invalid bounds')
    homefd=os.open(Path(home),os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    index=collections.defaultdict(list);docs={};digests={};stats=collections.Counter();used=0;start=time.monotonic()
    try:
        wanted=set()
        for name in STORES:
            raw=read_fixed(homefd,['BarkPrint-Development',name],MAX_META);digests[name]=hashlib.sha256(raw).digest()
            d=json.loads(raw);rows=d.get('labels')
            if not isinstance(rows,dict) or len(rows)>MAX_ENTRIES:raise ValueError('invalid label store')
            docs[name]=rows
            for row in rows.values():
                if isinstance(row,dict) and isinstance(row.get('sha256'),str) and SHA.fullmatch(row['sha256']):wanted.add(row['sha256'])
        live=os.open('BarkPrint-Live',os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=homefd)
        try:
            runs=os.open('runs',os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=live)
            try:names=sorted(n for n in os.listdir(runs) if RUN.fullmatch(n))
            finally:os.close(runs)
        finally:os.close(live)
        for run in names:
            if time.monotonic()-start>=seconds:stats['index_time_limited']=1;break
            for log in LOGS:
                try:
                    raw=log_prefix(homefd,['BarkPrint-Live','runs',run,log],MAX_INDEX_BYTES-stats['log_bytes_read'])
                except FileNotFoundError:continue
                except (OSError,ValueError):stats['logs_unavailable_or_over_limit']+=1;continue
                stats['logs_read']+=1;stats['log_bytes_read']+=len(raw)
                if raw and not raw.endswith(b'\n'):
                    raw=raw.rsplit(b'\n',1)[0] if b'\n' in raw else b'';stats['partial_log_tails']+=1
                for line in raw.splitlines():
                    if time.monotonic()-start>=seconds:stats['index_time_limited']=1;break
                    try:
                        row=json.loads(line)
                        if not isinstance(row,dict):raise ValueError()
                        audio=row.get('audio')
                        if isinstance(audio,dict):rel=audio.get('path');sha=audio.get('sha256')
                        else:rel=audio;sha=row.get('sha256')
                        if sha not in wanted or not isinstance(rel,str):continue
                        ident=run+'/'+rel;roots=roots_for(ident)
                        if not roots or roots[0][0]!='live' or not rel.lower().endswith('.wav'):continue
                        ids=index[sha]
                        if ident not in ids:
                            if len(ids)<MAX_REFS:ids.append(ident)
                            else:stats['references_capped']+=1
                    except (ValueError,TypeError,json.JSONDecodeError):stats['invalid_log_lines']+=1
                if stats['index_time_limited']:break
            if stats['index_time_limited']:break
        # Read budget begins after bounded metadata indexing, for predictable
        # I/O use. Check shorter reviews first because previous pass exhausted
        # its budget before reading any excerpt-review audio.
        start_hash=time.monotonic();cache={};out={};verified_by_store={}
        for name in reversed(STORES):
            counts=collections.Counter();verified=set();verified_by_store[name]=verified
            for row in docs[name].values():
                counts['entries']+=1
                if not isinstance(row,dict) or not isinstance(row.get('sha256'),str) or not SHA.fullmatch(row['sha256']):
                    counts['invalid_record']+=1;continue
                sha=row['sha256'];refs=index.get(sha,[])
                if not refs:counts['no_indexed_live_reference']+=1;continue
                if sha in cache:
                    counts[cache[sha]]+=1
                    if cache[sha]=='verified_live_by_audio_hash':verified.add(sha)
                    continue
                result='referenced_but_unverified'
                for ident in refs:
                    if time.monotonic()-start_hash>=seconds:result='hash_budget_exhausted';break
                    try:
                        _,parts=roots_for(ident)[0];fd=open_fixed(homefd,parts)
                        try:
                            s=os.fstat(fd)
                            if not stat.S_ISREG(s.st_mode) or not 0<s.st_size<=64*1024*1024:continue
                            if used+s.st_size>hash_limit:result='hash_budget_exhausted';break
                            h=hashlib.sha256();remaining=s.st_size
                            while remaining:
                                if time.monotonic()-start_hash>=seconds:result='hash_budget_exhausted';break
                                # Never read past the observed length: a file can
                                # grow concurrently and must not consume the
                                # rest of the bounded private read budget.
                                data=os.read(fd,min(1024*1024,remaining))
                                if not data:break
                                used+=len(data);remaining-=len(data);h.update(data)
                            if result=='hash_budget_exhausted':break
                            if remaining:continue
                            t=os.fstat(fd)
                            if (s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns)!=(t.st_dev,t.st_ino,t.st_size,t.st_mtime_ns):continue
                            if h.hexdigest()==sha:result='verified_live_by_audio_hash';break
                        finally:os.close(fd)
                    except (OSError,ValueError):continue
                if result!='hash_budget_exhausted':cache[sha]=result
                counts[result]+=1
                if result=='verified_live_by_audio_hash':verified.add(sha)
            out[name]=dict(counts)
        stable=True
        for name,old in digests.items():
            try:
                if hashlib.sha256(read_fixed(homefd,['BarkPrint-Development',name],MAX_META)).digest()!=old:stable=False
            except (OSError,ValueError):stable=False
        return {'schema':2,'stores':out,'label_stores_stable':stable,'log_scan':dict(stats),
            'distinct_feedback_hashes_observed':len(wanted),
            'distinct_verified_live_hashes_by_store':{name:len(v) for name,v in verified_by_store.items()},
            'distinct_verified_live_hashes_total':len(set().union(*verified_by_store.values())),
            'episode_groups_verified':False,
            'audio_bytes_read':used,'log_index_is_not_complete_inventory':True,
            'training_membership_verified':False,'production_ready':False}
    finally:os.close(homefd)

if __name__=='__main__':
    try:print(json.dumps(find(Path.home()),sort_keys=True,allow_nan=False))
    except (OSError,ValueError,TypeError,KeyError):print(json.dumps({'state':'unavailable','production_ready':False},sort_keys=True))
