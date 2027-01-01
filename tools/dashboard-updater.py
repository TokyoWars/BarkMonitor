#!/usr/bin/env python3
"""Local dashboard-only updater. No remote approval or arbitrary commands."""
import base64, hashlib, html, io, json, os, re, secrets, struct, subprocess, sys, tempfile, time, urllib.request, zipfile, zlib
from pathlib import Path
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs
HOME=Path.home(); APP=HOME/'BarkMonitor-App'; sys.path.insert(0,str(APP))
import dashboard_release as release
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
    return commit,json.loads(data)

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
    try:commit,pkg=get_package()
    except Exception:raise ValueError('GitHub fetch failed; check existing Git credential access and repository permissions') from None
    status=release.status();active=status['selected_for_next_start']
    with release.db() as c:current=release.verified(c,active)
    if pkg['manifest']['sha256']==current['manifest']['sha256']:raise ValueError('Already selected')
    base=release.regular(release.payload_path(active));code=reconstruct(pkg,base)
    release.manifest_check(pkg['manifest'],code)
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,'w',zipfile.ZIP_DEFLATED) as z:
        z.writestr('manifest.json',json.dumps(pkg['manifest']));z.writestr('dashboard.py',code)
    with tempfile.TemporaryDirectory(dir=release.root()) as d:
        p=Path(d)/'dashboard.zip';p.write_bytes(buf.getvalue());v=release.stage(p,sha(buf.getvalue()))
    return {'commit':commit,'before':active,'target':v,'expires':time.time()+1800}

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
    status=release.status();before=status['selected_for_next_start'];target=candidate['target']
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
        body='<h1>BarkMonitor · Software updates</h1><p>Dashboard only. Local approval required. Neither recording engine will restart.</p><p>'+esc(LAST)+'</p><form method="post" action="/stage"><input type="hidden" name="token" value="'+TOKEN+'"><button>Check GitHub &amp; stage</button></form>'
        if c and time.time()<c['expires']:
            v=c['target'];body+='<h2>Verified candidate '+esc(v['manifest']['version'])+'</h2><pre>Commit: '+esc(c['commit'])+'\nCode SHA-256: '+esc(v['manifest']['sha256'])+'\nRelease: '+esc(v['hash'])+'</pre><p>Verify the commit and fingerprint with the release announcement. Hash checks alone do not establish publisher identity. Approval briefly stops the dashboard; failed health checks attempt rollback.</p><form method="post" action="/activate"><input type="hidden" name="token" value="'+TOKEN+'"><input type="hidden" name="release" value="'+v['hash']+'"><input type="hidden" name="commit" value="'+c['commit']+'"><button>Approve &amp; Install</button></form>'
        body+='<p><a href="http://192.168.1.150:8765/#management-page">Return to BarkMonitor</a></p>'
        data=('<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>BarkMonitor software updates</title><style>body{font:16px system-ui;max-width:850px;margin:36px auto;padding:18px}button{font:inherit;padding:10px 16px}pre{white-space:pre-wrap;overflow-wrap:anywhere}p{line-height:1.5}</style>'+body+'</html>').encode()
        self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8');self.send_header('Content-Length',str(len(data)));self.send_header('Cache-Control','no-store');self.send_header('X-Frame-Options','DENY');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Referrer-Policy','no-referrer');self.send_header('Content-Security-Policy',"default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'");self.end_headers();self.wfile.write(data)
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
