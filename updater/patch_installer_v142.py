#!/usr/bin/env python3
"""Generate corrected local installer from exact verified v1.4.1 source; no deployment."""
import hashlib,sys
from pathlib import Path
OLD='bdc911aba8155d7b3ae77c00b3d750b946fcfbd04571c55f1039fd99245afcf8'
def patch(raw):
    if hashlib.sha256(raw).hexdigest()!=OLD:raise ValueError('Unexpected installer fingerprint; no change')
    s=raw.decode()
    a=s.index('def check_http(');b=s.index('def wait_service(',a)
    s=s[:a]+'''def check_http(port,path,marker,host='127.0.0.1'):
    url=f'http://{host}:{port}{path}'
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    last='No response'
    for _ in range(25):
        try:
            with opener.open(url,timeout=4) as r:
                data=r.read(2_000_000)
                if r.status==200 and marker in data:
                    print('PASS HTTP:',url,flush=True);return
                last=f'HTTP {r.status}; expected marker {marker!r} absent'
        except Exception as e:last=f'{type(e).__name__}: {e}'
        time.sleep(1)
    raise RuntimeError(f'Health check failed: {url}; {last}')
'''+s[b:]
    old="check_http(8765,'/',b'BarkMonitor v1.4.0');check_http(8765,'/ai-review',b'AI recording review')"
    new="check_http(8765,'/',b'BarkMonitor v1.4.0',host='192.168.1.150');check_http(8765,'/ai-review',b'AI recording review',host='192.168.1.150')"
    if s.count(old)!=1:raise ValueError('Unexpected HTTP call sites')
    s=s.replace(old,new)
    compile(s,'install-v142.py','exec')
    return s.encode()
def main():
    p=Path(sys.argv[1]).expanduser()
    if p.is_symlink() or not p.is_file():raise ValueError('Unsafe input')
    out=p.with_name('install-v142.py')
    with out.open('xb') as f:f.write(patch(p.read_bytes()))
    print('Created',out,'SHA256',hashlib.sha256(out.read_bytes()).hexdigest())
if __name__=='__main__':main()
