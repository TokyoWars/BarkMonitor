"""Read-only bounded feedback/audio/model-manifest reconciliation.

Only aggregate counts leave the machine. No audio, labels, identifiers or
filenames are returned. Read-only observations are not stable inventory,
training-membership proof, inferred model influence, or release authorization.
"""
import collections
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import time

MODEL='0.5-dev1-20261216T222710Z'
MODEL_SHA='d90fb80faa02dd2321e9ca8d844de4d159679bcc23cda8094608b09abf4391b8'
MANIFEST_SHA='e72d4cbf8b62b7fe15fca07fd0607b7de88be5607b8902066aa57beaad169353'
STORES=('historical-active-labels-v1.json','rc33-excerpt-reviews.json')
SHA=re.compile(r'[0-9a-f]{64}\Z')
RUN=re.compile(r'\d{8}T\d{6}Z-[0-9a-f]{8}\Z')
SESSION=re.compile(r'[0-9a-fA-F-]{36}\Z')
MAX_META=16*1024*1024
MAX_AUDIO=64*1024*1024
MAX_BYTES=1024*1024*1024
MAX_SECONDS=60
MAX_ROWS=5000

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

def reconcile(home, *, byte_limit=MAX_BYTES, seconds=MAX_SECONDS):
    if type(byte_limit) is not int or not 0<byte_limit<=MAX_BYTES or type(seconds) is not int or not 0<seconds<=MAX_SECONDS:raise ValueError('invalid bounds')
    homefd=os.open(Path(home),os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    start=time.monotonic();used=0;cache={};stores={};raw_stores={};metadata_errors=0
    try:
        model_ok=False;manifest_ok=False;manifest_hashes=set()
        try:
            report=json.loads(read_fixed(homefd,['BarkPrint-Development',MODEL,'report.json'],2*1024*1024))
            model=read_fixed(homefd,['BarkPrint-Development',MODEL,'prototype.npz'],32*1024*1024)
            manifest=read_fixed(homefd,['BarkPrint-Development',MODEL,'dataset-manifest.json'],MAX_META)
            model_ok=report.get('model_sha256')==MODEL_SHA and hashlib.sha256(model).hexdigest()==MODEL_SHA
            rows=json.loads(manifest)
            manifest_ok=model_ok and hashlib.sha256(manifest).hexdigest()==MANIFEST_SHA and isinstance(rows,list) and len(rows)<=MAX_ROWS
            if manifest_ok:
                if any(not isinstance(x,dict) or not isinstance(x.get('sha256'),str) or not SHA.fullmatch(x['sha256']) for x in rows):raise ValueError('manifest rows')
                manifest_hashes={x['sha256'] for x in rows}
        except (OSError,ValueError,TypeError,KeyError,AttributeError):
            model_ok=False;manifest_ok=False;manifest_hashes=set();metadata_errors+=1
        def audio_status(row):
            nonlocal used
            ident=row.get('id');expected=row.get('sha256')
            if not isinstance(expected,str) or not SHA.fullmatch(expected):return 'invalid_record'
            candidates=roots_for(ident)
            if not candidates:return 'unsupported_identifier'
            key=(ident,expected)
            if key in cache:return cache[key]
            if time.monotonic()-start>=seconds: return 'budget_exhausted'
            saw_mismatch=False;saw_error=False
            for category,parts in candidates:
                try:
                    fd=open_fixed(homefd,parts)
                    try:
                        before=os.fstat(fd)
                        if not stat.S_ISREG(before.st_mode) or not 0<before.st_size<=MAX_AUDIO:saw_error=True;continue
                        if used+before.st_size>byte_limit or time.monotonic()-start>=seconds:return 'budget_exhausted'
                        h=hashlib.sha256()
                        while True:
                            if time.monotonic()-start>=seconds:return 'budget_exhausted'
                            chunk=os.read(fd,1024*1024)
                            if not chunk:break
                            used+=len(chunk);h.update(chunk)
                        after=os.fstat(fd)
                        if (before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns)!=(after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns):saw_error=True;continue
                        if h.hexdigest()!=expected:saw_mismatch=True;continue
                        cache[key]='matched_'+category;return cache[key]
                    finally:os.close(fd)
                except FileNotFoundError:continue
                except (OSError,ValueError):saw_error=True
            result='hash_mismatch' if saw_mismatch else 'unavailable' if saw_error else 'not_found_in_checked_roots'
            cache[key]=result;return result
        for name in STORES:
            counts=collections.Counter();raw=read_fixed(homefd,['BarkPrint-Development',name],MAX_META);raw_stores[name]=hashlib.sha256(raw).digest()
            doc=json.loads(raw);labels=doc.get('labels')
            if not isinstance(labels,dict) or len(labels)>MAX_ROWS:raise ValueError('invalid label store')
            for row in labels.values():
                counts['entries']+=1
                if not isinstance(row,dict):counts['invalid_record']+=1;continue
                label=row.get('label')
                if label in ('T','O','N','U'):counts['label_'+label]+=1
                else:counts['unrecognized_label']+=1
                state=audio_status(row);counts[state]+=1
                if manifest_ok:
                    h=row.get('sha256')
                    if isinstance(h,str) and SHA.fullmatch(h):counts['audio_hash_in_model_manifest' if h in manifest_hashes else 'audio_hash_not_in_model_manifest']+=1
                    else:counts['invalid_manifest_identity']+=1
            stores[name]=dict(counts)
        stable=True
        for name,old in raw_stores.items():
            try:
                if hashlib.sha256(read_fixed(homefd,['BarkPrint-Development',name],MAX_META)).digest()!=old:stable=False
            except (OSError,ValueError):stable=False
        return {'schema':1,'stores':stores,'label_stores_stable':stable,'model_file_matches_known_fingerprint':model_ok,
            'manifest_matches_saved_evaluation_fingerprint':manifest_ok,'metadata_errors':metadata_errors,'audio_bytes_read':used,
            'time_budget_exhausted':time.monotonic()-start>=seconds,
            'manifest_membership_is_not_label_training_proof':True,'model_influence_verified':False,'production_ready':False}
    finally:os.close(homefd)

if __name__=='__main__':
    try:print(json.dumps(reconcile(Path.home()),sort_keys=True,allow_nan=False))
    except (OSError,ValueError,TypeError,KeyError):
        print(json.dumps({'state':'unavailable','production_ready':False},sort_keys=True))
