"""Offline RC73 candidate, not a release, installer, or trusted publisher.

The in-file digest detects accidental drift, but authenticating the complete
source must be done externally using an owner-trusted signing key.
"""
import hashlib
import gen2_build_dashboard_preflight_draft as prior

SENTINEL = '0' * 64
PROOF = r'''
M73_BLOCK_SHA='__BLOCK_SHA__'
def m73_restore_rc72(raw):
    a=b'\n# BEGIN GEN2 PREFLIGHT OFFLINE DRAFT\n'; b=b'\n# END GEN2 PREFLIGHT OFFLINE DRAFT\n'
    if raw.count(a)!=1 or raw.count(b)!=1: raise ValueError('unexpected RC73 source')
    pre,rest=raw.split(a,1); block,post=rest.split(b,1)
    assignment = b"M73_BLOCK_SHA='" + M73_BLOCK_SHA.encode('ascii') + b"'"
    normalized = b"M73_BLOCK_SHA='" + b'0'*64 + b"'"
    if len(M73_BLOCK_SHA)!=64 or block.count(assignment)!=1: raise ValueError('invalid RC73 proof')
    if hashlib.sha256(block.replace(assignment,normalized,1)).hexdigest()!=M73_BLOCK_SHA:
        raise ValueError('RC73 block mismatch')
    first,other=pre.split(b'\n# BEGIN RC67 MAINTENANCE ONLY\n',1)
    for new,old in ((b"DASHBOARD_VERSION='2.2.0-rc73'",b"DASHBOARD_VERSION='2.2.0-rc72'"),(b'int(version[1])>73',b'int(version[1])>72')):
        if first.count(new)!=1: raise ValueError('unexpected version anchor')
        first=first.replace(new,old,1)
    return first+b'\n# BEGIN RC67 MAINTENANCE ONLY\n'+other+post

def m67_base_proof(path):
    raw=m73_restore_rc72(Path(path).read_bytes())
    if hashlib.sha256(raw).hexdigest()!='ace16d3ab068c269fe495bc2a6ba94fc0fd3ef4b069e56ad7ed2ebc431a05a5c':
        raise ValueError('RC72 source proof failed')
    rc71=m72_restore_rc71(raw)
    if hashlib.sha256(rc71).hexdigest()!=M72_BASE: raise ValueError('RC71 source proof failed')
    rc70=m71_restore_rc70(rc71)
    if hashlib.sha256(rc70).hexdigest()!=M71_BASE: raise ValueError('RC70 source proof failed')
    rc69=m70_restore_rc69(rc70)
    if hashlib.sha256(rc69).hexdigest()!=M70_BASE: raise ValueError('RC69 source proof failed')
    rc68=m69_restore_rc68(rc69)
    if hashlib.sha256(rc68).hexdigest()!=M69_BASE or hashlib.sha256(m68_restore_rc67(rc68)).hexdigest()!=M68_BASE:
        raise ValueError('earlier base proof failed')
    return True
'''

def build(base, source_dir):
    candidate=prior.build(base,source_dir)
    pre, tail=candidate.split(prior.BEGIN,1)
    block,post=tail.split(prior.END,1)
    first,other=pre.split(b'\n# BEGIN RC67 MAINTENANCE ONLY\n',1)
    for old,new in ((b"DASHBOARD_VERSION='2.2.0-rc72'",b"DASHBOARD_VERSION='2.2.0-rc73'"),(b'int(version[1])>72',b'int(version[1])>73')):
        if first.count(old)!=1: raise ValueError('unexpected version anchor')
        first=first.replace(old,new,1)
    pre=first+b'\n# BEGIN RC67 MAINTENANCE ONLY\n'+other
    proof=PROOF.replace('__BLOCK_SHA__',SENTINEL).encode()
    provisional=proof+block
    digest=hashlib.sha256(provisional).hexdigest()
    assignment=("M73_BLOCK_SHA='"+SENTINEL+"'").encode()
    if provisional.count(assignment)!=1: raise ValueError('invalid proof anchor')
    provisional=provisional.replace(assignment,("M73_BLOCK_SHA='"+digest+"'").encode(),1)
    candidate=pre+prior.BEGIN+provisional+prior.END+post
    compile(candidate,'<offline-rc73>','exec')
    return candidate
