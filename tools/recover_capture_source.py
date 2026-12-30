"""Search software-only Git objects/archived source for the observed recorder SHA.

Never execute recorder code, open recordings, private label stores, live data,
or network from this script. No reconstruction by guessed patches. Recovery
requires exact SHA-256 equality. Output only public-to-private-repository
software provenance and counts, not source bytes or operational data.
"""
import ast,base64,gzip,hashlib,json,pathlib,re,subprocess,tarfile,zlib
EXPECTED='5dfb84023caa67dc3aac25494607b26b93017debd07fefdcee6e240c2515e9f2'
MAX=4*1024*1024
MAX_BLOBS=300
SOURCE_RE=re.compile(r'(?:^|/)(?:standalone(?:_live|_v05|_core_pinned)?|transition|dashboard(?:-rc\d+(?:-draft)?)?)\.py(?:\.gz\.b64)?$')
def sha(x):return hashlib.sha256(x).hexdigest()
def bounded_inflate(b):
    for mode in (15,31):
        try:
            d=zlib.decompressobj(mode);v=d.decompress(b,MAX+1)
            if d.eof and not d.unused_data and not d.unconsumed_tail and len(v)<=MAX:return v
        except zlib.error:pass
    return None
def decoded(v):
    if not isinstance(v,(str,bytes)):return []
    try:b=v.encode('ascii') if isinstance(v,str) else v
    except UnicodeError:return []
    if not 16<=len(b)<=MAX or not re.fullmatch(rb'[A-Za-z0-9+/=\r\n]+',b):return []
    try:v=base64.b64decode(b.replace(b'\n',b'').replace(b'\r',b''),validate=True)
    except ValueError:return []
    if not 0<len(v)<=MAX:return []
    d=bounded_inflate(v)
    return [v]+([d] if d is not None else [])
def contains_pin(raw,expected=EXPECTED):
    if not isinstance(raw,bytes) or not 0<len(raw)<=MAX:return None
    if sha(raw)==expected:return 'exact_raw'
    if any(sha(v)==expected for v in decoded(raw)):return 'exact_encoded'
    try:n=ast.parse(raw)
    except (SyntaxError,ValueError,UnicodeError,MemoryError):return None
    for x in ast.walk(n):
        if not isinstance(x,ast.Constant) or not isinstance(x.value,(str,bytes)):continue
        v=x.value.encode('utf-8') if isinstance(x.value,str) else x.value
        if len(v)<=MAX and sha(v)==expected:return 'exact_literal'
        if any(sha(d)==expected for d in decoded(v)):return 'exact_encoded_literal'
    return None
def run(repo,expected=EXPECTED):
    from reconstruct_dashboard import reconstruct, load_fixture
    ledger=json.loads((repo/'history/release-index.json').read_text())
    candidates={}
    # Git object history specifically for source paths already identified in
    # the private repo. Only object IDs reported by Git are read.
    pathspecs=['source/dashboard/*/standalone_live.py','source/dashboard/*/standalone_v05.py','source/dashboard/*/standalone_core_pinned.py','source/dashboard/*/transition.py']
    out=subprocess.check_output(['git','-C',str(repo),'rev-list','--objects','--all','--',*pathspecs],text=True,timeout=30)
    for row in out.splitlines():
        oid,sep,path=row.partition(' ')
        if sep and re.fullmatch('[0-9a-f]{40}',oid) and SOURCE_RE.search(path):
            candidates[oid]=path
    if len(candidates)>MAX_BLOBS:raise ValueError('bounded source search exceeded')
    hits=[];checked=0
    for oid,path in sorted(candidates.items()):
        if subprocess.check_output(['git','-C',str(repo),'cat-file','-t',oid],text=True).strip()!='blob':continue
        size=int(subprocess.check_output(['git','-C',str(repo),'cat-file','-s',oid],text=True))
        if not 0<size<=MAX:continue
        raw=subprocess.check_output(['git','-C',str(repo),'cat-file','blob',oid],timeout=10);checked+=1
        kind=contains_pin(raw,expected)
        if kind:hits.append({'software_path':path,'git_blob':oid,'kind':kind})
    archived=0
    with load_fixture(repo) as t:
        for item in t.getmembers():
            if not item.isfile() or not 0<item.size<=MAX or not SOURCE_RE.search(item.name):continue
            archived+=1
            if archived>MAX_BLOBS:raise ValueError('bounded archive search exceeded')
            raw=t.extractfile(item).read()
            kind=contains_pin(raw,expected)
            if kind:hits.append({'archive_source_member':item.name,'kind':kind})
    # The current exact verified dashboard may carry the standalone source in
    # code literals even if the source was not separately committed.
    dash=reconstruct(repo,72,ledger)
    kind=contains_pin(dash,expected)
    if kind:hits.append({'exact_dashboard_version':72,'kind':kind})
    return dict(observed_sha256=expected,git_source_blobs_checked=checked,archive_source_members_checked=archived,exact_rc72_static_literals_checked=True,exact_matches=hits,clock_mapping_verified=False,production_ready=False)
if __name__=='__main__':
    print(json.dumps(run(pathlib.Path(__file__).resolve().parent.parent),sort_keys=True))
