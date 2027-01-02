"""Offline research using verified excerpt labels; no production activation.

The test partition is group-separated but historical exposure is unknown. It
is a development holdout, not an independent prospective validation set.
"""
import array
import collections
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import wave

from existing_features_and_forest import audio_features, forest_fit, forest_probability

STORES = ('historical-active-labels-v1.json', 'rc33-excerpt-reviews.json')
RUN = re.compile(r'\d{8}T\d{6}Z-[0-9a-f]{8}\Z')
SESSION = re.compile(r'[0-9a-fA-F-]{36}\Z')
SHA = re.compile(r'[0-9a-f]{64}\Z')
MAX_FILE = 64 * 1024 * 1024
MAX_TOTAL = 4 * 1024 * 1024 * 1024

def open_fixed(homefd, parts):
    if not parts or any(not isinstance(p, str) or not p or p in ('.', '..') or '/' in p or '\\' in p for p in parts):
        raise ValueError('invalid path')
    current = os.dup(homefd)
    try:
        for p in parts[:-1]:
            new = os.open(p, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=current)
            os.close(current); current = new
        return os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=current)
    finally:
        os.close(current)

def read_fixed(homefd, parts, limit):
    fd = open_fixed(homefd, parts)
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or not 0 <= before.st_size <= limit: raise ValueError('invalid file')
        with os.fdopen(os.dup(fd), 'rb') as f: data = f.read(limit + 1)
        after = os.fstat(fd)
        if len(data) != before.st_size or identity(before) != identity(after): raise ValueError('file changed')
        return data
    finally: os.close(fd)

def identity(s): return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns)

def roots_for(ident):
    if not isinstance(ident, str) or len(ident) > 1000: return []
    parts = ident.split('/')
    if len(parts) < 2 or any(not p or p in ('.','..') or '\\' in p for p in parts): return []
    if RUN.fullmatch(parts[0]): return [['BarkPrint-Live', 'runs'] + parts]
    if SESSION.fullmatch(parts[0]):
        return [['BarkMonitor'] + parts,
                ['BarkMonitor-Backups','Pre-Migration-20261209-134356','data'] + parts,
                ['BarkMonitor-Backup-20261209-103756','data'] + parts]
    return []

def run(home, byte_limit=MAX_TOTAL, *, candidate_v2=False, extended_features=False):
    if extended_features and not candidate_v2:raise ValueError('extended features require development validation')
    homefd = os.open(Path(home), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    counts = collections.Counter(); snapshots = {}; rows = []; seen = {}; used = 0
    try:
        # Current AND previously reviewed blind samples stay excluded from all
        # subsequent fits. Never assume an absent or malformed store is empty.
        validation=read_fixed(homefd,['BarkMonitor','target-dog-validation-v1.json'],32*1024*1024)
        validation_sha=hashlib.sha256(validation).hexdigest()
        doc=json.loads(validation)
        if doc.get('schema')!=1 or not isinstance(doc.get('reviews'),dict) or not isinstance(doc.get('history'),list):
            raise ValueError('invalid independent review store')
        protected_hashes=set();protected_spans=[]
        for r in list(doc['reviews'].values())+doc['history']:
            if not isinstance(r,dict):raise ValueError('invalid review record')
            if not isinstance(r.get('provenance'),dict):continue
            if r['provenance'].get('queue_mode')!='independent':continue
            sha,a,b=r.get('sha256'),r.get('start'),r.get('end')
            if (not isinstance(sha,str) or not SHA.fullmatch(sha) or type(a) not in (int,float)
                or type(b) not in (int,float) or not math.isfinite(a) or not math.isfinite(b) or not a<b):
                raise ValueError('invalid independent review')
            protected_hashes.add(sha);protected_spans.append((a-120,b+120))
        stores = {}
        for name in STORES:
            data = read_fixed(homefd, ['BarkPrint-Development',name], 16*1024*1024)
            snapshots[name] = hashlib.sha256(data).hexdigest()
            doc = json.loads(data); labels = doc.get('labels')
            if not isinstance(labels, dict) or len(labels)>5000: raise ValueError('invalid labels')
            stores[name] = labels
        # Preserve the old explicitly blind recheck partition, including any
        # byte-identical entry appearing under a different key or store.
        reserved = set()
        for key,row in stores[STORES[1]].items():
            if isinstance(key,str) and key.startswith('recheck37|') and isinstance(row,dict):
                sha=row.get('sha256')
                if isinstance(sha,str) and SHA.fullmatch(sha): reserved.add(sha)
        for name in STORES:
            for key,row in stores[name].items():
                counts['entries'] += 1
                if not isinstance(row,dict): counts['invalid'] += 1; continue
                label, ident, sha = row.get('label'), row.get('id'), row.get('sha256')
                if (name == STORES[1] and isinstance(key,str) and key.startswith('recheck37|')) or (isinstance(sha,str) and sha in reserved):
                    counts['reserved_recheck_excluded'] += 1; continue
                a,b = row.get('excerpt_start_frame'), row.get('excerpt_end_frame')
                if label not in ('T','N','O'):
                    counts['uncertain_or_unsupported'] += 1; continue
                if not isinstance(sha,str) or not SHA.fullmatch(sha):
                    counts['invalid_hash'] += 1; continue
                if sha in protected_hashes:
                    counts['independent_hash_excluded'] += 1; continue
                if protected_spans:
                    start,end=row.get('start'),row.get('end')
                    if (type(start) not in (int,float) or type(end) not in (int,float)
                        or not math.isfinite(start) or not math.isfinite(end) or not start<end):
                        counts['unverified_review_time_excluded'] += 1;continue
                    if any(start<hi and end>lo for lo,hi in protected_spans):
                        counts['independent_proximity_excluded'] += 1;continue
                if not roots_for(ident):
                    counts['unsupported_identifier'] += 1; continue
                if type(a)!=int or type(b)!=int or a<0 or not 24000<=b-a<=240000:
                    counts['invalid_excerpt_bounds'] += 1; continue
                key=(sha,a,b)
                if key in seen:
                    if seen[key] != label: seen[key] = 'conflict'
                    counts['duplicate_or_conflict'] += 1; continue
                seen[key]=label
                rows.append((ident,sha,a,b,label))
        rows=[r for r in rows if seen[(r[1],r[2],r[3])]!='conflict']
        # If the same bytes appear in different sessions, exclude them entirely:
        # no aliases can cross the split.
        groups=collections.defaultdict(set)
        for ident,sha,a,b,label in rows: groups[sha].add(ident.split('/')[0])
        examples=[]; verified={}
        for ident,sha,a,b,label in rows:
            if len(groups[sha])!=1: counts['cross_group_alias']+=1; continue
            found=False
            for parts in roots_for(ident):
                try:
                    fd=open_fixed(homefd,parts)
                    try:
                        st=os.fstat(fd)
                        if not stat.S_ISREG(st.st_mode) or not 0<st.st_size<=MAX_FILE: continue
                        key=(tuple(parts),identity(st))
                        if key not in verified:
                            if used+st.st_size>byte_limit: counts['budget_exhausted']+=1;found=True;break
                            h=hashlib.sha256()
                            while True:
                                chunk=os.read(fd,1024*1024)
                                if not chunk:break
                                used+=len(chunk);h.update(chunk)
                            if identity(os.fstat(fd))!=identity(st) or h.hexdigest()!=sha: continue
                            verified[key]=sha
                        if verified[key]!=sha: continue
                        os.lseek(fd,0,os.SEEK_SET)
                        with os.fdopen(os.dup(fd),'rb') as stream:
                            with wave.open(stream,'rb') as wav:
                                if (wav.getnchannels(),wav.getsampwidth(),wav.getframerate(),wav.getcomptype())!=(1,2,48000,'NONE') or b>wav.getnframes(): continue
                                wav.setpos(a);pcm=array.array('h',wav.readframes(b-a))
                        if sys.byteorder!='little':pcm.byteswap()
                        if len(pcm)!=b-a or identity(os.fstat(fd))!=identity(st):continue
                        feature=audio_features(pcm)
                        if not feature or any(not math.isfinite(x) for x in feature):continue
                        if extended_features:
                            from gen2_extended_features import extra_acoustic_features
                            feature=feature+extra_acoustic_features(pcm)
                            if len(feature)!=32 or any(not math.isfinite(x) for x in feature):continue
                        examples.append((ident,sha,a,b,label,feature));counts['verified_examples']+=1;found=True;break
                    finally:os.close(fd)
                except (OSError,ValueError,EOFError,wave.Error):continue
            if not found:counts['unavailable_or_invalid_audio']+=1
        for name,digest in snapshots.items():
            if hashlib.sha256(read_fixed(homefd,['BarkPrint-Development',name],16*1024*1024)).hexdigest()!=digest:
                raise ValueError('labels changed during experiment')
        if hashlib.sha256(read_fixed(homefd,['BarkMonitor','target-dog-validation-v1.json'],32*1024*1024)).hexdigest()!=validation_sha:
            raise ValueError('independent review store changed during experiment')
        # Group by session/run, holding out entire groups deterministically.
        train=[];test=[]
        for e in examples:
            group=e[0].split('/')[0]
            (test if int(hashlib.sha256(('gen2-research-v1:'+group).encode()).hexdigest(),16)%5==0 else train).append(e)
        counts.update({'training_examples':len(train),'holdout_examples':len(test),
                       'training_groups':len({e[0].split('/')[0] for e in train}),
                       'holdout_groups':len({e[0].split('/')[0] for e in test})})
        report={'schema':1,'counts':dict(counts),'audio_bytes_read':used,'state':'insufficient_data',
                'holdout_is_independent':False,'historical_exposure_known':False,'production_ready':False}
        # RC72 forest is binary. T means target, N and O are other sounds.
        if not train or not test or {e[4]=='T' for e in train}!={False,True} or {e[4]=='T' for e in test}!={False,True}:
            return report,None
        selection=None;threshold=0.5
        if candidate_v2:
            from gen2_calibrated_cv import select_threshold
            try:
                selection=select_threshold([(e[0].split('/')[0],e[4],e[5]) for e in train])
                threshold=selection['threshold']
            except ValueError as error:
                report.update(state='insufficient_development_validation',
                              reason=str(error),note='No model fitted; blind reviews were not used.')
                return report,None
            if threshold is None:
                report.update(state='insufficient_development_validation',
                              reason='no threshold meets development recall and false-positive rules',
                              development_selection=selection,
                              note='No model fitted; blind reviews were not used.')
                return report,None
        trees=forest_fit([e[5] for e in train],[int(e[4]=='T') for e in train],return_trees=True)
        metrics=collections.Counter()
        for e in test:
            actual=e[4];pred=forest_probability(trees,e[5])>=threshold
            metrics[actual+'_total']+=1;metrics[actual+'_predicted_target']+=int(pred)
        for name,digest in snapshots.items():
            if hashlib.sha256(read_fixed(homefd,['BarkPrint-Development',name],16*1024*1024)).hexdigest()!=digest:
                raise ValueError('labels changed during fit')
        if hashlib.sha256(read_fixed(homefd,['BarkMonitor','target-dog-validation-v1.json'],32*1024*1024)).hexdigest()!=validation_sha:
            raise ValueError('independent reviews changed during fit')
        report.update(state='research_fit_complete',holdout_counts=dict(metrics),development_selection=selection,
                      note='Historical group holdout; not proof of independent real-world performance or target-dog identity.')
        recipe=('rc72-acoustic32-binary-forest-calibrated-v4' if extended_features else
                'rc72-acoustic18-binary-forest-cv-v2' if candidate_v2 else 'rc72-acoustic18-binary-forest-research-v1')
        model={'schema':1,'recipe':recipe,
               'threshold':threshold,'trees':trees,'train_members':[[e[0],e[1],e[2],e[3],e[4]] for e in train],
               'holdout_members':[[e[0],e[1],e[2],e[3],e[4]] for e in test],
               'label_snapshot_sha256':snapshots,'independent_review_snapshot_sha256':validation_sha,
               'production_ready':False}
        return report,model
    finally:os.close(homefd)

def save_private(home, report, model):
    """Create a new private experiment directory; never overwrite existing data."""
    parent=Path(home)/'BarkPrint-Development'
    st=parent.lstat()
    if not stat.S_ISDIR(st.st_mode) or stat.S_ISLNK(st.st_mode) or st.st_uid!=os.getuid():
        raise ValueError('unsafe development directory')
    folder=Path(tempfile.mkdtemp(prefix='gen2-fresh-research-',dir=parent))
    for name,obj in (('model.json',model),('report.json',report)):
        data=(json.dumps(obj,sort_keys=True,allow_nan=False,separators=(',',':'))+'\n').encode()
        fd=os.open(folder/name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
        with os.fdopen(fd,'wb') as out:
            out.write(data);out.flush();os.fsync(out.fileno())
    return folder

if __name__=='__main__':
    try:
        report, model=run(Path.home())
        if model is not None:
            folder=save_private(Path.home(),report,model)
            report['private_research_directory']=str(folder)
        print(json.dumps(report,sort_keys=True,allow_nan=False))
    except (OSError,ValueError,TypeError,KeyError,json.JSONDecodeError) as e:
        print(json.dumps({'state':'stopped','reason':type(e).__name__,'production_ready':False}))
