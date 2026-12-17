import base64, hashlib, io, json, shutil, struct, sys, tempfile, types, zipfile, zlib
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parent
LIMIT=2*1024*1024

def sha(b):return hashlib.sha256(b).hexdigest()

def delta(base,target):
    # Deterministic byte-copy/literal generator; first match of 16 bytes, extend.
    out=bytearray();literal=bytearray();i=0
    def flush():
        if literal:out.extend(b'L'+struct.pack('>I',len(literal))+literal);literal.clear()
    while i<len(target):
        p=base.find(target[i:i+16]) if i+16<=len(target) else -1
        if p>=0:
            n=16
            while p+n<len(base) and i+n<len(target) and base[p+n]==target[i+n]:n+=1
            flush();out.extend(b'C'+struct.pack('>II',p,n));i+=n
        else:literal.append(target[i]);i+=1
    flush();return bytes(out)

def stored(raw):
    # RFC 1950 zlib envelope, one uncompressed DEFLATE block (bounded).
    assert 0<len(raw)<=65535
    return b'\x78\x01\x01'+struct.pack('<HH',len(raw),len(raw)^65535)+raw+struct.pack('>I',zlib.adler32(raw))

# Exact reconstruct() from the deployed GitHub dashboard updater.
def reconstruct(pkg,base):
    if set(pkg)!={'format','base_sha256','manifest','delta'} or pkg['format']!=1 or pkg['base_sha256']!=sha(base):raise ValueError('Release requires a different baseline')
    d=zlib.decompressobj();raw=d.decompress(base64.b64decode(pkg['delta'],validate=True),LIMIT+1)
    if len(raw)>LIMIT or not d.eof or d.unused_data or d.unconsumed_tail:raise ValueError('Invalid delta stream')
    i=0;out=bytearray()
    while i<len(raw):
        op=raw[i:i+1];i+=1
        if op==b'C':
            p,n=struct.unpack_from('>II',raw,i);i+=8
            if n==0 or p+n>len(base) or len(out)+n>LIMIT:raise ValueError('Invalid copy')
            out.extend(base[p:p+n])
        elif op==b'L':
            n=struct.unpack_from('>I',raw,i)[0];i+=4
            if n==0 or i+n>len(raw) or len(out)+n>LIMIT:raise ValueError('Invalid literal')
            out.extend(raw[i:i+n]);i+=n
        else:raise ValueError('Invalid delta operation')
    b=bytes(out)
    if sha(b)!=pkg['manifest']['sha256']:raise ValueError('Reconstructed code hash mismatch')
    return b

def main():
    base=(ROOT/'rc9.py').read_bytes();target=(ROOT/'dashboard_lan.py').read_bytes()
    assert sha(base)=='2e5dbac50963ba97afe1b27f0d6e3176ef39a6d4641e04ab4a89f3bc7a2e6d90'
    assert sha(target)=='78879232c1c7294b7f91af2992c454e271670096cd695b114d8f70ccf5c4596f'
    manifest={'format':1,'component':'dashboard','version':'2.2.0-rc11','sha256':sha(target),'dependencies':{n:sha((ROOT/n).read_bytes()) for n in ('management.py','management_web.py','approval_bridge.py','checkpoint_verify.py')}}
    raw=delta(base,target);packed=stored(raw)
    pkg={'format':1,'base_sha256':sha(base),'manifest':manifest,'delta':base64.b64encode(packed).decode()}
    assert reconstruct(pkg,base)==target
    for bad in (dict(pkg,base_sha256='0'*64),dict(pkg,delta=base64.b64encode(packed[:-1]).decode())):
        try:reconstruct(bad,base)
        except (ValueError,zlib.error):pass
        else:raise AssertionError('Invalid release accepted')
    data=(json.dumps(pkg,separators=(',',':'))+'\n').encode();assert len(data)<LIMIT
    (ROOT/'release.json').write_bytes(data)
    # Actual release-manager stage and readback; no activation, no backup/recorder operations.
    # backup is not included in the source archive and is unused by these calls.
    with patch.dict(sys.modules,{'backup':types.ModuleType('backup')}):
        import dashboard_release as r
        with tempfile.TemporaryDirectory() as tmp:
            app=Path(tmp);[shutil.copyfile(ROOT/n,app/n) for n in r.DEPS]
            with patch.object(r,'APP',app):
                with r.db() as c:
                    prev=dict(manifest,version='2.2.0-rc9',sha256=sha(base));h=r.add(c,prev,base);c.execute('INSERT INTO active VALUES(1,?,NULL)',(h,))
                archive=app/'rc11.zip'
                with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED) as z:z.writestr('manifest.json',json.dumps(manifest));z.writestr('dashboard.py',target)
                staged=r.stage(archive,sha(archive.read_bytes()));assert staged['manifest']==manifest
                with r.db() as c:assert r.active(c)['hash']==h;assert r.verified(c,staged['hash'])['manifest']==manifest;assert r.payload_path(staged['hash']).read_bytes()==target
                print('PASS: stage/readback; RC9 remains selected and unchanged; RC11 release hash:',staged['hash'])
    print('PASS: exact updater reconstruction and tamper rejection')
    print(json.dumps({'package_bytes':len(data),'delta_bytes':len(raw),'package_sha256':sha(data),'package_git_blob':hashlib.sha1(f'blob {len(data)}\0'.encode()+data).hexdigest(),'source_sha256':sha(target),'source_git_blob':hashlib.sha1(f'blob {len(target)}\0'.encode()+target).hexdigest()},indent=2))
if __name__=='__main__':main()
