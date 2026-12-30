"""Read-only exact-package binding before the local updater stages anything.

The receipt is supplied only by a LOCAL trusted release/CI verifier. This
module does not authenticate a publisher, fetch Git, create a receipt, stage
files or activate anything. Existing manual approval remains unchanged.
"""
from dataclasses import dataclass
import hashlib,json
from eligibility import SHA,COMMIT,has,CHANNEL,SCOPE

LIMIT=2*1024*1024
def sha(data):return hashlib.sha256(data).hexdigest()
def canonical(obj):return json.dumps(obj,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False).encode()
def no_duplicate(pairs):
    d={}
    for k,v in pairs:
        if k in d:raise ValueError('ambiguous JSON key')
        d[k]=v
    return d
def no_constant(value):raise ValueError('invalid JSON constant')

@dataclass(frozen=True)
class Receipt:
    commit:str
    package_sha:str
    source_sha:str
    base_sha:str
    dependencies_sha:str
    channel:str
    scope:str
    rc:int
    publisher_verified:bool
    ci_verified:bool
    release_gate_verified:bool

@dataclass(frozen=True)
class PinnedPackage:
    commit:str
    package_sha:str
    source_sha:str
    base_sha:str
    manifest_bytes:bytes
    dashboard_bytes:bytes

def bind(receipt,commit,raw,base,previous_manifest,*,reconstruct):
    if not isinstance(receipt,Receipt) or (receipt.channel,receipt.scope)!=(CHANNEL,SCOPE) or not all(x is True for x in (receipt.publisher_verified,receipt.ci_verified,receipt.release_gate_verified)):
        raise ValueError('trusted release receipt unavailable')
    if not has(COMMIT,commit) or commit!=receipt.commit or not all(has(SHA,x) for x in (receipt.package_sha,receipt.source_sha,receipt.base_sha,receipt.dependencies_sha)):raise ValueError('unverified release identity')
    if type(raw) is not bytes or not 0<len(raw)<=LIMIT or sha(raw)!=receipt.package_sha:raise ValueError('package bytes differ')
    if type(base) is not bytes or not 0<len(base)<=LIMIT or sha(base)!=receipt.base_sha:raise ValueError('baseline bytes differ')
    pkg=json.loads(raw,object_pairs_hook=no_duplicate,parse_constant=no_constant)
    if not isinstance(pkg,dict) or set(pkg)!={'format','base_sha256','manifest','delta'} or type(pkg['format']) is not int or pkg['format']!=1 or pkg['base_sha256']!=receipt.base_sha:raise ValueError('unexpected package contract')
    m=pkg['manifest']
    if not isinstance(m,dict) or not isinstance(previous_manifest,dict) or type(receipt.rc) is not int or receipt.rc<=1:raise ValueError('manifest invalid')
    if m.get('version')!=f'2.2.0-rc{receipt.rc}' or previous_manifest.get('version')!=f'2.2.0-rc{receipt.rc-1}' or previous_manifest.get('sha256')!=receipt.base_sha or m.get('sha256')!=receipt.source_sha:
        raise ValueError('source or successor version differs')
    # Exact manifest schema and every other field must stay the same through
    # dashboard-only maintenance; dependencies and other fields never expand.
    if set(m)!=set(previous_manifest) or any(m[k]!=previous_manifest[k] for k in m if k not in ('version','sha256')):raise ValueError('manifest scope changed')
    if 'dependencies' not in m or sha(canonical(m['dependencies']))!=receipt.dependencies_sha:raise ValueError('dependency identity changed')
    code=reconstruct(pkg,base)
    if type(code) is not bytes or not 0<len(code)<=LIMIT or sha(code)!=receipt.source_sha or code==base:raise ValueError('reconstructed source differs')
    # Return bytes only. The real adapter must still apply release.manifest_check,
    # stage the exact package, bind local release IDs and recheck auth under lock.
    return PinnedPackage(commit,receipt.package_sha,receipt.source_sha,receipt.base_sha,canonical(m),code)
