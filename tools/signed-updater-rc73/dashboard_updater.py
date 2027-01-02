#!/usr/bin/env python3
"""Local dashboard-only updater. No remote approval or arbitrary commands."""
import base64, hashlib, html, io, json, os, re, secrets, struct, subprocess, sys, tempfile, time, urllib.request, zipfile, zlib
from pathlib import Path
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs
HOME=Path.home(); APP=HOME/'BarkMonitor-App'; sys.path.insert(0,str(APP))
import dashboard_release as release
# Fixed RC73 publisher and release identity. This updater accepts only this release.
import stat
PIN_ROOT=HOME/'.barkmonitor-release-trust-v1'
KEY_SHA='0a6b2449edb15123cb2f60ed1444ea9408925097fd8372550054924a86543360'
RC73_COMMIT='8acb2b3bd6b4d31e15d6055ae47dcf9fc5fd6b9c'
PACKAGE_SHA='5a048c3257368cda38fe9436ee5db65352785abc83e65db7f8d0f7dce2180f74'
SOURCE_SHA='2efaabc0d01309ec76e60fa01fc16874826fa68eb5a1f9a194e5a1b23ac6be75'
BASE_SHA='ace16d3ab068c269fe495bc2a6ba94fc0fd3ef4b069e56ad7ed2ebc431a05a5c'
DEPS_SHA='cbf15582e7557798d7564cf4bb22368c7f87c982920fb812990d2477dec4ce57'
NAMESPACE='barkmonitor-dashboard-release-v1'

def canonical(obj):
    return json.dumps(obj,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False).encode()

def unique(pairs):
    obj={}
    for k,v in pairs:
        if k in obj:raise ValueError('Duplicate JSON field')
        obj[k]=v
    return obj

def read_pin(root=PIN_ROOT):
    fd=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        s=os.fstat(fd)
        if s.st_uid!=os.getuid() or stat.S_IMODE(s.st_mode)!=0o700:raise ValueError('Unsafe trust directory')
        f=os.open('publisher-pin.json',os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd)
        try:
            s=os.fstat(f)
            if not stat.S_ISREG(s.st_mode) or s.st_uid!=os.getuid() or stat.S_IMODE(s.st_mode)!=0o600 or s.st_nlink!=1 or not 0<s.st_size<=4096:
                raise ValueError('Unsafe publisher pin')
            with os.fdopen(os.dup(f),'rb') as stream:raw=stream.read(4097)
            if len(raw)!=s.st_size:raise ValueError('Publisher pin changed')
        finally:os.close(f)
    finally:os.close(fd)
    p=json.loads(raw,object_pairs_hook=unique)
    if set(p)!={'schema','repository','channel','scope','public_key','key_sha256'} or canonical(p)!=raw or type(p['schema']) is not int or p['schema']!=1 or (p['repository'],p['channel'],p['scope'])!=('TokyoWars/BarkMonitor','dashboard-releases','dashboard-only'):
        raise ValueError('Invalid publisher pin')
    key=p['public_key']
    if not isinstance(key,str) or not re.fullmatch(r'ssh-ed25519 [A-Za-z0-9+/]+={0,2}',key):
        raise ValueError('Invalid publisher key')
    if sha(base64.b64decode(key.split()[1],validate=True))!=KEY_SHA or p['key_sha256']!=KEY_SHA:
        raise ValueError('Publisher fingerprint mismatch')
    return key

def verify_receipt(raw,sig,commit,now=None,root=PIN_ROOT):
    key=read_pin(root)
    if type(raw) is not bytes or not 0<len(raw)<=8192 or type(sig) is not bytes or not 0<len(sig)<=4096:
        raise ValueError('Invalid receipt size')
    d=json.loads(raw,object_pairs_hook=unique)
    expected={'schema':1,'repository':'TokyoWars/BarkMonitor','channel':BRANCH,'scope':'dashboard-only',
        'commit':RC73_COMMIT,'ci_commit':RC73_COMMIT,'ci_run':53322479754,'ci_passed':True,
        'release_gate_passed':True,'rc':73,'package_sha':PACKAGE_SHA,'source_sha':SOURCE_SHA,
        'base_sha':BASE_SHA,'dependencies_sha':DEPS_SHA}
    if type(d) is not dict or set(d)!=set(expected)|{'issued','expires'} or canonical(d)!=raw or commit!=RC73_COMMIT:
        raise ValueError('Receipt identity mismatch')
    if any(type(d[k]) is not type(v) or d[k]!=v for k,v in expected.items()):raise ValueError('Receipt scope mismatch')
    now=int(time.time()) if now is None else now
    if type(d['issued']) is not int or type(d['expires']) is not int or not 0<=d['issued']<=now<d['expires']<=d['issued']+1800:
        raise ValueError('Receipt expired or invalid; request a new signed receipt')
    if not re.fullmatch(rb'-----BEGIN SSH SIGNATURE-----\n(?:[A-Za-z0-9+/=]+\n)+-----END SSH SIGNATURE-----\n',sig):
        raise ValueError('Invalid signature format')
    with tempfile.TemporaryDirectory() as tmp:
        p=Path(tmp); (p/'allowed').write_text(f'barkmonitor-release namespaces="{NAMESPACE}" {key}\n',encoding='ascii')
        (p/'sig').write_bytes(sig)
        r=subprocess.run(['/usr/bin/ssh-keygen','-Y','verify','-f',str(p/'allowed'),'-I','barkmonitor-release','-n',NAMESPACE,'-s',str(p/'sig')],input=raw,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=5)
        if r.returncode:raise ValueError('Publisher signature invalid')
    if read_pin(root)!=key:raise ValueError('Publisher pin changed')
    return d

def git_bytes(args,limit):
    git=['/usr/bin/git','-C',str(HOME/'BarkMonitor-Source'),'-c','core.hooksPath=/dev/null','-c','fetch.recurseSubmodules=false']
    env=dict(os.environ,GIT_TERMINAL_PROMPT='0')
    r=subprocess.run(git+args,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=60,check=True)
    if len(r.stdout)>limit:raise ValueError('Git response too large')
    return r.stdout

def fetch_receipt():
    ref='refs/barkmonitor/verified-attestation'
    git_bytes(['fetch','--no-tags','--no-recurse-submodules','https://github.com/TokyoWars/BarkMonitor.git','+refs/heads/dashboard-attestations:'+ref],4096)
    commit=git_bytes(['rev-parse','--verify',ref+'^{commit}'],128).decode('ascii').strip()
    if not re.fullmatch('[0-9a-f]{40}',commit):raise ValueError('Invalid attestation ref')
    out=[]
    for name,limit in [('releases/dashboard-receipt.json',8192),('releases/dashboard-receipt.sig',4096)]:
        obj=commit+':'+name
        size=int(git_bytes(['cat-file','-s',obj],64))
        if not 0<size<=limit:raise ValueError('Receipt object size')
        raw=git_bytes(['show',obj],limit)
        if len(raw)!=size:raise ValueError('Receipt object changed')
        out.append(raw)
    return tuple(out)

BRANCH='dashboard-releases'; HOST='127.0.0.1:8767'; ORIGIN='http://'+HOST
BACKUP=HOME/'BarkMonitor-Backups/Pre-Migration-20261209-134356'
DOMAIN='gui/'+str(os.getuid()); LABEL='local.barkmonitor.v04.dashboard'; TARGET=DOMAIN+'/'+LABEL
PLIST=HOME/'Library/LaunchAgents'/(LABEL+'.plist'); LIMIT=2*1024*1024
TOKEN=secrets.token_urlsafe(32); CANDIDATE=None; LAST='No update staged.'

def sha(b):return hashlib.sha256(b).hexdigest()
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None

def get_package():
    # Reuse the existing local Git credential helper; no token handling or checkout.
    git=['/usr/bin/git','-C',str(HOME/'BarkMonitor-Source')]
    env=dict(os.environ,GIT_TERMINAL_PROMPT='0')
    ref='refs/barkmonitor/dashboard-candidate'
    subprocess.run(git+['-c','core.hooksPath=/dev/null','-c','fetch.recurseSubmodules=false','fetch','--no-tags','--no-recurse-submodules','https://github.com/TokyoWars/BarkMonitor.git','+refs/heads/'+BRANCH+':'+ref],env=env,check=True,timeout=60,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    commit=subprocess.check_output(git+['rev-parse',ref],env=env,timeout=5).decode().strip()
    if not re.fullmatch('[0-9a-f]{40}',commit):raise ValueError('Invalid commit')
    obj=commit+':releases/dashboard-release.json'
    size=int(subprocess.check_output(git+['cat-file','-s',obj],env=env,timeout=5))
    if not 0<size<=LIMIT:raise ValueError('Unexpected release file size')
    data=subprocess.check_output(git+['show',obj],env=env,timeout=5)
    if len(data)!=size:raise ValueError('Release length mismatch')
    return commit,data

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

def stage():
    try:
        commit,raw=get_package()
        receipt,signature=fetch_receipt()
        verify_receipt(receipt,signature,commit)
        if sha(raw)!=PACKAGE_SHA:raise ValueError('Package fingerprint mismatch')
        pkg=json.loads(raw,object_pairs_hook=unique)
    except Exception as e:
        raise ValueError('Authenticated release fetch failed: '+str(e)) from None
    status=release.status();active=status['selected_for_next_start']
    with release.db() as c:current=release.verified(c,active)
    old=current['manifest']
    base=release.regular(release.payload_path(active))
    if sha(base)!=BASE_SHA or old['version']!='2.2.0-rc72':raise ValueError('Expected exact RC72 baseline')
    if set(pkg)!={'format','base_sha256','manifest','delta'} or type(pkg['format']) is not int or pkg['format']!=1:
        raise ValueError('Invalid package')
    m=pkg['manifest']
    if set(m)!=set(old) or any(m[k]!=old[k] for k in old if k not in ('version','sha256')):
        raise ValueError('Manifest scope changed')
    if m['version']!='2.2.0-rc73' or m['sha256']!=SOURCE_SHA or sha(canonical(m['dependencies']))!=DEPS_SHA:
        raise ValueError('Manifest fingerprint mismatch')
    code=reconstruct(pkg,base)
    if sha(code)!=SOURCE_SHA:raise ValueError('Source fingerprint mismatch')
    release.manifest_check(m,code)
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,'w',zipfile.ZIP_DEFLATED) as z:
        z.writestr('manifest.json',json.dumps(m));z.writestr('dashboard.py',code)
    with tempfile.TemporaryDirectory(dir=release.root()) as d:
        p=Path(d)/'dashboard.zip';p.write_bytes(buf.getvalue());v=release.stage(p,sha(buf.getvalue()))
    if release.status()['selected_for_next_start']!=active or v['manifest']!=m:
        raise ValueError('Staging identity changed')
    return {'commit':commit,'before':active,'target':v,'expires':time.time()+1800,
            'receipt':receipt,'signature':signature}

def ctl(*args):return subprocess.run(['/bin/launchctl',*args],capture_output=True,text=True,timeout=30)
def loaded():return ctl('print',TARGET).returncode==0
def stop():
    if loaded():ctl('bootout',TARGET)
    for _ in range(60):
        if not loaded():return
        time.sleep(1)
    raise RuntimeError('Dashboard did not unload')
def start():
    if not loaded():
        r=ctl('bootstrap',DOMAIN,str(PLIST))
        if r.returncode and not loaded():raise RuntimeError('Dashboard bootstrap failed')
def healthy(version):
    for _ in range(30):
        try:
            if loaded() and 'state = running' in ctl('print',TARGET).stdout:
                with urllib.request.build_opener(NoRedirect()).open('http://192.168.1.150:8765/',timeout=3) as r:
                    if r.status==200 and ('BarkMonitor v'+version).encode() in r.read(LIMIT):return
        except (OSError,ValueError):pass
        time.sleep(1)
    raise RuntimeError('Dashboard version/HTTP health check failed')

def activate(candidate):
    if time.time()>candidate['expires']:raise ValueError('Stage again; approval expired')
    verify_receipt(candidate['receipt'],candidate['signature'],candidate['commit'])
    status=release.status();before=status['selected_for_next_start'];target=candidate['target']
    with release.db() as db:checked=release.verified(db,target['hash'])
    if checked['manifest']['sha256']!=SOURCE_SHA or checked['manifest']['version']!='2.2.0-rc73':
        raise ValueError('Staged target changed')
    if before!=candidate['before']:raise ValueError('Selected release changed; stage again')
    if not PLIST.is_file() or PLIST.is_symlink() or not loaded():raise ValueError('Expected running dashboard service not found')
    old=next(x for x in status['releases'] if x['hash']==before and x['verified'])
    # Check backup while dashboard is still available; release manager verifies again on activation.
    healthy(old['manifest']['version']);release.verify_backup(BACKUP);release.m.check_protection(release.m.ROOT)
    req=release.propose('activate',target['hash'])
    try:
        stop();release.decide(req['id'],req['digest'],True,BACKUP);start();healthy(target['manifest']['version'])
        return 'Installed and checked '+target['manifest']['version']+' · previous release retained.'
    except Exception as e:
        try:
            selected=release.status()['selected_for_next_start']
            if selected==target['hash']:
                stop();r=release.propose('rollback');release.decide(r['id'],r['digest'],True)
            elif selected!=before:raise RuntimeError('Unexpected selected release; manual inspection required')
            start();healthy(old['manifest']['version'])
        except Exception as recovery:raise RuntimeError('Install failed; recovery needs attention: '+str(recovery)) from e
        raise RuntimeError('Install failed; previous dashboard restored: '+str(e)) from e

class Handler(BaseHTTPRequestHandler):
    def local(self):
        return self.client_address[0]=='127.0.0.1' and self.headers.get_all('Host',[])==[HOST] and (self.headers.get('Sec-Fetch-Site') not in ('cross-site','same-site') or (self.command=='GET' and self.headers.get('Sec-Fetch-Mode')=='navigate' and self.headers.get('Sec-Fetch-Dest')=='document')) and not any(self.headers.get_all(k,[]) for k in ('Forwarded','X-Forwarded-For','X-Forwarded-Host','X-Forwarded-Proto','X-Real-IP'))
    def send_page(self):
        esc=html.escape; c=CANDIDATE
        body='<h1>BarkMonitor · Software updates</h1><p>Dashboard only. Local approval required. Neither recording engine will restart.</p><p>'+esc(LAST)+'</p><form method="post" action="/stage"><input type="hidden" name="token" value="'+TOKEN+'"><button>Verify signed RC73 &amp; stage</button></form>'
        if c and time.time()<c['expires']:
            v=c['target'];body+='<h2>Verified candidate '+esc(v['manifest']['version'])+'</h2><pre>Commit: '+esc(c['commit'])+'\nCode SHA-256: '+esc(v['manifest']['sha256'])+'\nRelease: '+esc(v['hash'])+'</pre><p>Publisher signature and exact RC73 fingerprints verified against the local pin. Approval restarts only the dashboard. Approval briefly stops the dashboard; failed health checks attempt rollback.</p><form method="post" action="/activate"><input type="hidden" name="token" value="'+TOKEN+'"><input type="hidden" name="release" value="'+v['hash']+'"><input type="hidden" name="commit" value="'+c['commit']+'"><button>Approve &amp; Install</button></form>'
        body+='<p><a href="http://192.168.1.150:8765/#management-page">Return to BarkMonitor</a></p>'
        data=('<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>BarkMonitor software updates</title><style>body{font:16px system-ui;max-width:850px;margin:36px auto;padding:18px}button{font:inherit;padding:10px 16px}pre{white-space:pre-wrap;overflow-wrap:anywhere}p{line-height:1.5}</style>'+body+'</html>').encode()
        self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8');self.send_header('Content-Length',str(len(data)));self.send_header('Cache-Control','no-store');self.send_header('X-Frame-Options','DENY');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Referrer-Policy','same-origin');self.send_header('Content-Security-Policy',"default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'");self.end_headers();self.wfile.write(data)
    def do_GET(self):
        if not self.local() or self.path!='/':return self.send_error(403)
        self.send_page()
    def do_POST(self):
        global CANDIDATE,LAST
        if not self.local() or self.headers.get_all('Origin',[])!=[ORIGIN] or self.path not in ('/stage','/activate'):return self.send_error(403)
        try:
            n=int(self.headers.get('Content-Length','0'))
            if not 0<n<=2048:raise ValueError()
            q=parse_qs(self.rfile.read(n).decode(),strict_parsing=True)
            if q.get('token')!=[TOKEN]:raise ValueError()
        except Exception:return self.send_error(403)
        try:
            if self.path=='/stage':
                CANDIDATE=None;CANDIDATE=stage();LAST='Staged and verified. No production changes.'
            else:
                if not CANDIDATE or q.get('release')!=[CANDIDATE['target']['hash']] or q.get('commit')!=[CANDIDATE['commit']]:raise ValueError('Stage exact candidate first')
                c,CANDIDATE=CANDIDATE,None;LAST=activate(c)
        except Exception as e:LAST='Stopped: '+str(e)[:300]
        self.send_page()
    def log_message(self,*args):pass

if __name__=='__main__':HTTPServer(('127.0.0.1',8767),Handler).serve_forever()
