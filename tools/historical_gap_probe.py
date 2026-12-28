"""Source-only follow-up for the two known imports and legacy catalog gaps.

No CLI, network, writes, audio access, or caller-supplied filenames. An authorized
local maintenance runner may supply the existing safe reader and private metadata.
Only aggregate statuses/counters are returned; raw paths, identities and labels
of individual records never leave the caller. This module is not deployed.
"""
import collections
import errno
import hashlib
import json
import math
import re

IMPORTS=(('batch_1','BarkPrint-validation-results.json','3f478a058b677010114ca09566798da8e155c3d9f781a97b5118ae22ddfe1c14'),('batch_2','BarkPrint-validation-batch2-results.json','1c32967df11c41a61fff930e400bf29f3e7f8adef56157119662cc09c5d877d4'))
MAX_IMPORT=1024**2
SHA=re.compile(r'[0-9a-f]{64}\Z')
ORIGINAL=re.compile(r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}/bark-[0-9a-fA-F-]{36}\.wav\Z')

def probe_imports(safe_read, archive, whole, history):
    """Use the existing no-follow bounded reader with a fixed archive root.

    File diagnosis is an observation, never permission to retry through another
    identity or force access. A verified pinned file may be compared read-only.
    """
    result={}
    for key,name,expected in IMPORTS:
        try:raw=safe_read(archive,name,MAX_IMPORT)
        except FileNotFoundError:status='missing_at_expected_path'
        except PermissionError:status='access_denied'
        except ValueError:status='unsafe_or_oversized'
        except OSError as e:status='unsafe_path' if e.errno in (errno.ELOOP,errno.ENOTDIR) else 'io_error'
        else:
            if len(raw)>MAX_IMPORT:status='unsafe_or_oversized'
            elif hashlib.sha256(raw).hexdigest()!=expected:status='hash_mismatch'
            else:
                try:
                    doc=json.loads(raw);rows=doc['reviews']
                    if doc['schema']!='barkprint-listening-validation-v1' or not isinstance(rows,list):raise ValueError()
                    seen=set();counts=collections.Counter()
                    for row in rows:
                        ident,sha,label=row['id'],row['sha256'],row['label']
                        if not isinstance(ident,str) or not SHA.fullmatch(sha) or label not in {'T','O','N','U'}:raise ValueError()
                        k=ident+'|'+sha
                        if k in seen:raise ValueError()
                        seen.add(k);current=whole.get(k)
                        counts['rows']+=1
                        counts['absent_current' if current is None else 'same_current' if current.get('label')==label else 'changed_current']+=1
                        counts['historical_match']+=int(any(x.get('label')==label for x in history.get(k,())))
                    result[key]={'status':'verified','counts':dict(counts)};continue
                except (ValueError,TypeError,KeyError,AttributeError):status='invalid_schema'
        result[key]={'status':status}
    return result

def unmatched_legacy(legacy, windows, catalog, closed_metadata):
    """Classify effective unmatched legacy decisions using already-read metadata.

    A caller must construct closed_metadata from the exact session/event logs,
    not infer closure from filenames. No WAV reads; no claim of audio verification.
    """
    effective={r['session']+'/'+r['name']:r for r in legacy}
    window_counts=collections.Counter(r['session']+'/'+r['name'] for r in windows.values())
    out=collections.Counter()
    for k,r in effective.items():
        if k in catalog or r['status']=='test':continue
        out['unmatched']+=1
        if not ORIGINAL.fullmatch(k):out['invalid_identity']+=1;continue
        c=closed_metadata.get(k)
        if not isinstance(c,dict) or c.get('closed_verified') is not True or c.get('id')!=k:out['closed_metadata_unverified']+=1;continue
        try:
            n=c['end']-c['start'];sha=c['sha256']
            if not math.isfinite(n) or n<=0 or not SHA.fullmatch(sha):raise ValueError()
        except (ValueError,KeyError,TypeError):out['invalid_closed_metadata']+=1;continue
        if n>600:
            if window_counts[k]:out['long_with_sample_windows']+=1
            elif r['status']=='confirmed':out['long_confirmed_without_sample_windows']+=1
            else:out['long_other_whole_without_sample_windows']+=1
        else:out['ordinary_unmatched_closed_metadata']+=1
    assert sum(v for k,v in out.items() if k!='unmatched')==out['unmatched']
    return dict(out)
