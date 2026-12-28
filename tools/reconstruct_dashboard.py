"""Reconstruct/test an exact historical dashboard from GitHub checkout only.

This writes source to a requested output path; it never installs, deploys or
touches the live recorder. Research candidates remain explicitly non-production.
"""
import argparse,base64,hashlib,io,json,pathlib,struct,tarfile,zlib,subprocess

FIXTURE_SHA='b73bb1f24894edab406b86b2cd404ebc20593f56d39ef6651b7f3490dc72e440'
def sha(x):return hashlib.sha256(x).hexdigest()

def delta_apply(base,release):
    if sha(base)!=release['base_sha256']:raise ValueError('Release base hash mismatch')
    packed=zlib.decompress(base64.b64decode(release['delta'],validate=True));i=0;out=bytearray()
    while i<len(packed):
        op=packed[i:i+1];i+=1
        if op==b'C':
            offset,n=struct.unpack_from('>II',packed,i);i+=8
            if offset+n>len(base):raise ValueError('Invalid copy range')
            out+=base[offset:offset+n]
        elif op==b'L':
            n,=struct.unpack_from('>I',packed,i);i+=4
            if i+n>len(packed):raise ValueError('Invalid literal range')
            out+=packed[i:i+n];i+=n
        else:raise ValueError('Invalid delta operation')
        if len(out)>32*1024*1024:raise ValueError('Unexpected dashboard size')
    if sha(out)!=release['manifest']['sha256']:raise ValueError('Reconstructed dashboard hash mismatch')
    return bytes(out)

def load_fixture(repo,bundle=None):
    raw=pathlib.Path(bundle).read_bytes() if bundle else b''.join(p.read_bytes() for p in sorted((repo/'regression').glob('bundle.part*')))
    if sha(raw)!=FIXTURE_SHA:raise ValueError('GitHub source fixture missing or corrupt')
    return tarfile.open(fileobj=io.BytesIO(raw),mode='r:xz')

def reconstruct(repo,version,ledger,bundle=None):
    version=str(version);entry=ledger['versions'].get(version) or ledger.get('revisions',{})[version]
    if 'git_blob' in entry:
        result=subprocess.check_output(['git','-C',str(repo),'cat-file','blob',entry['git_blob']])
    elif 'git_manifest_commit' in entry:
        base=reconstruct(repo,entry['base_version'],ledger,bundle)
        package=json.loads(subprocess.check_output(['git','-C',str(repo),'show',entry['git_manifest_commit']+':releases/dashboard-release.json']))
        result=delta_apply(base,package)
    elif 'archive_member' in entry:
        with load_fixture(repo,bundle) as t:
            m=t.getmember(entry['archive_member'])
            if not m.isfile():raise ValueError('Invalid archive member')
            result=t.extractfile(m).read()
    else:
        base=reconstruct(repo,entry['base_version'],ledger,bundle)
        source=json.loads((repo/entry['source_bundle']).read_text(encoding='utf-8'))
        release=json.loads(source[entry['manifest_key']]);result=delta_apply(base,release)
    if sha(result)!=entry['sha256']:raise ValueError('Ledger source hash mismatch for RC'+version)
    return result

def main():
    p=argparse.ArgumentParser();p.add_argument('--repo',type=pathlib.Path,default=pathlib.Path(__file__).resolve().parent.parent);p.add_argument('--version',help='exact version or revision; defaults to latest indexed published release');p.add_argument('--output',type=pathlib.Path);p.add_argument('--verify-all',action='store_true');p.add_argument('--bundle',type=pathlib.Path,help='optional exact source-only fixture for local testing');a=p.parse_args()
    ledger=json.loads((a.repo/'history/release-index.json').read_text(encoding='utf-8'))
    if a.verify_all:
        for v,e in list(sorted(ledger['versions'].items(),key=lambda pair:int(pair[0])))+list(sorted(ledger.get('revisions',{}).items())):
            data=reconstruct(a.repo,v,ledger,a.bundle);print('RC'+v,sha(data),e['status'])
        return
    if a.version is None:
        published=[v for v,e in ledger['versions'].items() if e.get('production_commit')]
        if not published:raise ValueError('No indexed published release; specify --version explicitly')
        a.version=max(published,key=int)
    data=reconstruct(a.repo,a.version,ledger,a.bundle)
    if a.output:
        a.output.parent.mkdir(parents=True,exist_ok=True);a.output.write_bytes(data)
    print('RC'+a.version,sha(data),(ledger['versions'].get(a.version) or ledger.get('revisions',{})[a.version])['status'])
if __name__=='__main__':main()
