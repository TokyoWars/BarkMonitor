"""Offline RC72 review-menu prototype, not a release or installer.

Exposes RC72's existing `suggested` queue and makes it the default. The
underlying legacy model flags bark-like sound; target-dog identity is not
validated. No capture, training, review, retention, or updater logic changes.
"""
import hashlib

BASE_SHA='ace16d3ab068c269fe495bc2a6ba94fc0fd3ef4b069e56ad7ed2ebc431a05a5c'
CHANGES=(
 (b'<option value="blind41" selected>Validate AI accuracy</option>',
  b'<option value="suggested" selected>AI-flagged sounds</option><option value="blind41">Validate AI accuracy</option>'),
 (b'const primary61=["blind41", "focus37", "other49"]',
  b'const primary61=["suggested", "blind41", "focus37", "other49"]'),
 (b'"suggested": "AI Suggested Target Dog \xe2\x80\x94 Yes / No"',
  b'"suggested": "AI-flagged sounds"'),
 (b"let selected61='blind41',lastPrimary61='blind41',advancedGroup61=null;",
  b"let selected61='suggested',lastPrimary61='suggested',advancedGroup61=null;"),
 (b"if(mode==='blind41')return new Date(now.getFullYear(),now.getMonth(),now.getDate());",
  b"if(mode==='blind41'||mode==='suggested')return new Date(now.getFullYear(),now.getMonth(),now.getDate());"),
 (b"let initial61='blind41';\ntry{const last=sessionStorage.getItem('review61');if(primary61.includes(last))initial61=last;}catch{}",
  b"let initial61='suggested';"),
)

def build(base):
    if not isinstance(base,bytes) or hashlib.sha256(base).hexdigest()!=BASE_SHA:
        raise ValueError('unexpected RC72 source')
    result=base
    for old,new in CHANGES:
        if result.count(old)!=1:raise ValueError('unexpected menu anchor')
        result=result.replace(old,new,1)
    compile(result,'<offline-flagged-review-draft>','exec')
    return result
