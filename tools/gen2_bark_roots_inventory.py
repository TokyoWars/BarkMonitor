"""Read-only discovery of BarkMonitor/BarkPrint project roots.

Counts filesystem metadata only. Does not open audio or label contents, infer
unique recordings or coverage, verify clocks/hashes, or authorize training.
Results are observations from a changing filesystem, not a stable inventory.
"""
from collections import Counter
import json
import os
from pathlib import Path
import stat
import sys

PREFIXES=('BarkMonitor','BarkPrint')
SKIP_DIRS={'.git','.venv','venv','__pycache__','node_modules'}
CONFIG={'settings-v02.json','retention-v05.json','reviews-v02.jsonl',
        'sample-labels-v082.json','target-dog-validation-v1.json','upgrade-v082.json'}
MAX_ENTRIES=200000

def active_root_metadata(home):
    # Fixed names only, no file content or symlink traversal. Independently
    # probe the active root even if the recursive backup/live scan truncates.
    flags=os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW
    try:
        parent=os.open(home,flags)
    except OSError:
        return {'state':'unavailable','direct_config':{}}
    try:
        try:
            fd=os.open('BarkMonitor',flags,dir_fd=parent)
        except FileNotFoundError:
            return {'state':'missing','direct_config':{}}
        except OSError:
            return {'state':'unavailable_or_unsafe','direct_config':{}}
        try:
            result={}
            for name in sorted(CONFIG):
                try:
                    st=os.stat(name,dir_fd=fd,follow_symlinks=False)
                    result[name]='regular_file' if stat.S_ISREG(st.st_mode) else 'unsafe_or_nonregular'
                except FileNotFoundError:result[name]='missing'
                except OSError:result[name]='unavailable'
            return {'state':'observed','direct_config':result}
        finally:os.close(fd)
    finally:os.close(parent)

def inventory(home, *, limit=MAX_ENTRIES):
    if type(limit) is not int or limit<=0 or limit>MAX_ENTRIES:raise ValueError('invalid bound')
    home=Path(home)
    rootstat=home.lstat()
    if not stat.S_ISDIR(rootstat.st_mode) or stat.S_ISLNK(rootstat.st_mode):raise ValueError('invalid home')
    active=active_root_metadata(home)
    results=[]; errors=0; visited=0; truncated=False
    with os.scandir(home) as entries:
        # Inspect the active source before backups can consume the bound.
        roots=sorted((entry for entry in entries if entry.name.startswith(PREFIXES)),
                     key=lambda e:(0 if e.name=='BarkPrint-Live' else
                                   1 if e.name.startswith('BarkPrint') else 2,e.name))
    # The known archive is nested under Documents, not a direct home child.
    documents=home/'Documents'
    try:
        ds=documents.lstat()
        if stat.S_ISDIR(ds.st_mode) and not stat.S_ISLNK(ds.st_mode):
            with os.scandir(documents) as entries:
                roots.extend(sorted((e for e in entries if e.name=='BarkMonitor-Archive'),key=lambda e:e.name))
    except FileNotFoundError:pass
    except OSError:errors+=1
    for entry in roots:
        label='Documents/BarkMonitor-Archive' if Path(entry.path).parent==documents else entry.name
        counts=Counter();config=Counter(); stack=[]
        if entry.is_symlink():
            results.append({'root':label,'state':'symlink_skipped'});continue
        if not entry.is_dir(follow_symlinks=False):
            results.append({'root':label,'state':'non_directory_skipped'});continue
        stack.append(Path(entry.path))
        while stack:
            directory=stack.pop()
            try:
                with os.scandir(directory) as children:
                    for child in children:
                        visited+=1
                        if visited>limit:
                            truncated=True;break
                        try:
                            if child.is_symlink():counts['symlinks_skipped']+=1;continue
                            if child.is_dir(follow_symlinks=False):
                                if child.name not in SKIP_DIRS:stack.append(Path(child.path))
                                continue
                            if not child.is_file(follow_symlinks=False):continue
                            name=child.name
                            if name.lower().endswith('.wav'):
                                st=child.stat(follow_symlinks=False)
                                counts['wav_files']+=1;counts['wav_bytes']+=st.st_size
                                if st.st_size==0:counts['empty_wav_files']+=1
                            if name in CONFIG:config[name]+=1
                        except OSError:errors+=1
            except OSError:errors+=1
            if truncated:break
        results.append({'root':label,'state':'partial' if truncated else 'observed',
                        'wav_files':counts['wav_files'],'wav_bytes':counts['wav_bytes'],
                        'empty_wav_files':counts['empty_wav_files'],
                        'symlinks_skipped':counts['symlinks_skipped'],'config_file_counts':dict(config)})
        if truncated:break
    return {'schema':2,'active_default_root':active,'roots':results,'entries_examined':min(visited,limit),
            'truncated':truncated,'access_errors':errors,'concurrent_changes_possible':True,
            'unique_audio_verified':False,'audio_integrity_verified':False,
            'time_coverage_verified':False,'training_eligibility_verified':False,'production_ready':False}

def main():
    try:print(json.dumps(inventory(Path.home()),sort_keys=True,allow_nan=False))
    except (OSError,ValueError):
        print('Project root inventory unavailable',file=sys.stderr);return 1
    return 0

if __name__=='__main__':sys.exit(main())
