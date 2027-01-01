"""Bounded read-only BarkPrint WAV header observation; never eligibility proof.

No audio samples, labels, logs or file contents are returned. Parent directory
traversal is bounded but not an immutable inventory; a concurrent rename may
change what is seen. Failures are counted and never treated as silence.
"""
import collections
import math
import os
from pathlib import Path
import stat
import time
import wave

MAX_FILES=1000

def observe(home, *, max_files=MAX_FILES, now=None, min_age=60):
    if type(max_files) is not int or not 1<=max_files<=MAX_FILES:raise ValueError('invalid bound')
    if type(min_age) not in (int,float) or not math.isfinite(min_age) or min_age<0:raise ValueError('invalid age')
    now=time.time() if now is None else now
    if type(now) not in (int,float) or not math.isfinite(now):raise ValueError('invalid clock')
    home=Path(home);live=home/'BarkPrint-Live';runs=live/'runs'
    for p in (home,live,runs):
        s=p.lstat()
        if not stat.S_ISDIR(s.st_mode) or stat.S_ISLNK(s.st_mode):raise ValueError('unsafe root')
    counts=collections.Counter();categories=collections.Counter();errors=[];truncated=False
    def onerror(e):errors.append(type(e).__name__)
    for directory,dirs,files in os.walk(runs,topdown=True,onerror=onerror,followlinks=False):
        dirs[:]=[name for name in dirs if not (Path(directory)/name).is_symlink()]
        for name in files:
            if not name.lower().endswith('.wav'):continue
            if counts['considered']>=max_files:truncated=True;break
            counts['considered']+=1
            path=Path(directory)/name
            try:
                fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
                try:
                    first=os.fstat(fd)
                    if not stat.S_ISREG(first.st_mode):counts['unsafe_or_unreadable']+=1;continue
                    age=now-first.st_mtime
                    if age<min_age:counts['recent_or_future']+=1;continue
                    try:
                        with os.fdopen(os.dup(fd),'rb') as file:
                            with wave.open(file,'rb') as audio:
                                params=(audio.getnchannels(),audio.getsampwidth(),audio.getframerate(),audio.getcomptype())
                                frames=audio.getnframes()
                        last=os.fstat(fd)
                        if (first.st_dev,first.st_ino,first.st_size,first.st_mtime_ns)!=(last.st_dev,last.st_ino,last.st_size,last.st_mtime_ns):
                            counts['changed_during_read']+=1;continue
                        if params!=(1,2,48000,'NONE') or frames<=0:
                            counts['unexpected_format']+=1;continue
                        counts['expected_format']+=1;counts['reported_frames']+=frames
                        kind='audit' if name.startswith('audit-') else 'shadow' if name.startswith('shadow-') else 'candidate' if name.startswith('candidate-') else 'other'
                        categories[kind]+=1
                    except (EOFError,wave.Error,ValueError,OSError):counts['invalid_or_unreadable_header']+=1
                finally:os.close(fd)
            except OSError:counts['unsafe_or_unreadable']+=1
        if truncated:break
    return {'schema':1,'considered':counts['considered'],'expected_format':counts['expected_format'],
        'reported_frames':counts['reported_frames'],'categories':dict(categories),
        'invalid_or_unreadable_header':counts['invalid_or_unreadable_header'],
        'unexpected_format':counts['unexpected_format'],'unsafe_or_unreadable':counts['unsafe_or_unreadable'],
        'recent_or_future':counts['recent_or_future'],'changed_during_read':counts['changed_during_read'],
        'directory_errors':len(errors),'truncated':truncated,'inventory_stable':False,
        'payload_integrity_verified':False,'recordings_unique':False,'time_coverage_verified':False,
        'training_eligibility_verified':False,'production_ready':False}
