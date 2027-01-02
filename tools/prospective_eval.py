"""Read-only clip-level research evaluation of the frozen Gen2 prototype.

Scores independent-queue whole-clip labels only for reported capture after the
owner-reported cutoff. Reports aggregates; it cannot attest clocks or prove the
dashboard's provenance claims. Never changes a model, review, or recording.
"""
import array
import collections
import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import sys
import wave

from existing_features_and_forest import audio_features, forest_probability
from fresh_experiment import open_fixed, read_fixed, identity, roots_for, SHA

MODEL_DIR='gen2-fresh-research-64nym3dp'
MODEL_SHA='5bc7d9faae95353760ad03b532c873bf8449207bc6e834fe27e563f55369e614'
CUTOFF=1798828834  # 2027-01-01T18:40:34Z, owner-reported Mac clock
MAX_AUDIO=64*1024*1024
MAX_TOTAL=1024*1024*1024
RATE=48000
SOUND_PREFIX='[Sound events v1 (0.1s): '
SOUND_TAGS={'target','other_dog','unsure_dog','wind','leaves','water','birds',
            'rooster','aircraft','vehicles','machinery','other'}

def utc_seconds(value):
    if not isinstance(value,str): raise ValueError('missing UTC time')
    value=value.replace('Z','+00:00')
    t=datetime.datetime.fromisoformat(value)
    if t.tzinfo is None:raise ValueError('missing timezone')
    return t.timestamp()

def annotation_conflict(label, notes, seconds):
    """Validate RC72's optional sound-event header and detect clear conflicts.

    A target-labeled clip may contain other sounds too, so those do not negate
    target presence. An unsure-dog mark prevents declaring a clip dog-free.
    """
    if not isinstance(notes,str):raise ValueError('invalid notes')
    if not notes.startswith(SOUND_PREFIX):return False
    head,sep,_=notes.partition('\n')
    if not sep or not head.endswith(']'):raise ValueError('invalid marker header')
    events=head[len(SOUND_PREFIX):-1].split(';')
    if not 1<=len(events)<=50:raise ValueError('invalid marker count')
    tags=set();last=-1
    for event in events:
        m=re.fullmatch(r'(0|[1-9][0-9]{0,3})=([a-z_]+)',event)
        if not m:raise ValueError('invalid marker')
        t=int(m[1]);tag=m[2]
        if t<last or t>math.floor(seconds*10+1e-7) or tag not in SOUND_TAGS:raise ValueError('invalid marker')
        tags.add(tag);last=t
    return (label=='N' and bool(tags & {'target','other_dog','unsure_dog'})) or (label=='O' and 'target' in tags)

def evaluate(home, *, expected=MODEL_SHA, cutoff=CUTOFF, byte_limit=MAX_TOTAL):
    fd=os.open(Path(home),os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    stats=collections.Counter();used=0
    try:
        raw=read_fixed(fd,['BarkPrint-Development',MODEL_DIR,'model.json'],32*1024*1024)
        if hashlib.sha256(raw).hexdigest()!=expected: raise ValueError('frozen model mismatch')
        model=json.loads(raw)
        if model.get('recipe')!='rc72-acoustic18-binary-forest-research-v1' or model.get('threshold')!=0.5 or model.get('production_ready') is not False:
            raise ValueError('unexpected model')
        members=model.get('train_members',[])+model.get('holdout_members',[])
        if not isinstance(members,list) or any(not isinstance(x,list) or len(x)!=5 or not isinstance(x[0],str) or not isinstance(x[1],str) or not SHA.fullmatch(x[1]) for x in members):raise ValueError('invalid model membership')
        hashes={x[1] for x in members};groups={x[0].split('/')[0] for x in members}
        try: reviews_raw=read_fixed(fd,['BarkMonitor','target-dog-validation-v1.json'],32*1024*1024)
        except FileNotFoundError:
            return {'state':'no_reviews','model_sha256':expected,'counts':{},'production_ready':False,'independence_verified':False}
        reviews=json.loads(reviews_raw)
        if reviews.get('schema')!=1 or not isinstance(reviews.get('reviews'),dict):raise ValueError('invalid review store')
        seen=set();results={'audit':collections.Counter(),'shadow':collections.Counter()}
        for r in reviews['reviews'].values():
            stats['reviews_seen']+=1
            if not isinstance(r,dict) or not isinstance(r.get('provenance'),dict) or r['provenance'].get('queue_mode')!='independent':
                stats['other_queue']+=1;continue
            ident=r.get('id');sha=r.get('sha256');label=r.get('label');a=r.get('start');b=r.get('end')
            if label not in ('T','N','O'):
                stats['unsure_or_unsupported']+=1;continue
            if (not isinstance(sha,str) or not SHA.fullmatch(sha) or not roots_for(ident)
                or type(a) not in (float,int) or type(b) not in (float,int) or not math.isfinite(a) or not math.isfinite(b) or not a<b):
                stats['invalid']+=1;continue
            try:
                if annotation_conflict(label,r.get('notes',''),b-a):
                    stats['annotation_conflict']+=1;continue
            except ValueError:
                stats['invalid_annotation']+=1;continue
            # Shadow clips were selected by the current live detector. They
            # cannot be combined with periodic audits for a recall estimate.
            source=r.get('source')
            if source not in ('audit','shadow') or ('/shadow-audio/' in ident) != (source=='shadow'):
                stats['unsupported_source']+=1;continue
            try:saved=utc_seconds(r.get('saved_utc'))
            except (ValueError,OverflowError):stats['invalid']+=1;continue
            if a<cutoff or saved<cutoff:
                stats['before_cutoff']+=1;continue
            if sha in hashes or ident.split('/')[0] in groups:
                stats['model_partition_overlap']+=1;continue
            if sha in seen:stats['duplicate']+=1;continue
            seen.add(sha);processed=False
            for parts in roots_for(ident):
                try:
                    audiofd=open_fixed(fd,parts)
                    try:
                        st=os.fstat(audiofd)
                        if not stat.S_ISREG(st.st_mode) or not 0<st.st_size<=MAX_AUDIO:continue
                        if used+st.st_size>byte_limit:stats['hash_budget_exhausted']+=1;processed=True;break
                        h=hashlib.sha256()
                        while True:
                            chunk=os.read(audiofd,1024*1024)
                            if not chunk:break
                            h.update(chunk);used+=len(chunk)
                        if h.hexdigest()!=sha or identity(st)!=identity(os.fstat(audiofd)):continue
                        os.lseek(audiofd,0,os.SEEK_SET);valid=0;positive=False
                        with os.fdopen(os.dup(audiofd),'rb') as stream:
                            with wave.open(stream,'rb') as wav:
                                if (wav.getnchannels(),wav.getsampwidth(),wav.getframerate(),wav.getcomptype())!=(1,2,RATE,'NONE') or wav.getnframes()>RATE*60:continue
                                while True:
                                    data=wav.readframes(RATE//2)
                                    if len(data)<RATE:break
                                    pcm=array.array('h');pcm.frombytes(data)
                                    if sys.byteorder!='little':pcm.byteswap()
                                    features=audio_features(pcm)
                                    if not features:continue
                                    valid+=1
                                    if forest_probability(model['trees'],features)>=model['threshold']:positive=True
                        if not valid or identity(st)!=identity(os.fstat(audiofd)):continue
                        results[source][label+'_total']+=1;results[source][label+'_predicted_target']+=int(positive)
                        stats['scored_clips']+=1;processed=True;break
                    finally:os.close(audiofd)
                except (OSError,ValueError,EOFError,wave.Error):continue
            if not processed:stats['audio_unavailable_or_invalid']+=1
        if hashlib.sha256(read_fixed(fd,['BarkMonitor','target-dog-validation-v1.json'],32*1024*1024)).digest()!=hashlib.sha256(reviews_raw).digest():raise ValueError('reviews changed')
        return {'state':'scored' if stats['scored_clips'] else 'no_eligible_reviews','model_sha256':expected,
                'counts':dict(stats),'clip_results_by_source':{k:dict(v) for k,v in results.items()},'audio_bytes_read':used,
                'protocol':'0.5s nonoverlapping windows; clip positive if any scored window is target',
                'cutoff_utc':'2027-01-01T18:40:34Z','clock_and_provenance_independently_verified':False,
                'independence_verified':False,'production_ready':False}
    finally:os.close(fd)

if __name__=='__main__':
    try: print(json.dumps(evaluate(Path.home()),sort_keys=True,allow_nan=False))
    except (OSError,ValueError,TypeError,KeyError,OverflowError) as e:
        print(json.dumps({'state':'stopped','reason':type(e).__name__,'production_ready':False}))
