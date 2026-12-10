#!/usr/bin/env python3
"""Loopback-only control center. Strict Host, Origin and form token; no network control."""
import html,json,os,secrets,threading,time
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from urllib.parse import parse_qs,urlsplit
import research as r
import services as s
import continuous
HOST='127.0.0.1:8766';ORIGIN='http://'+HOST;TOKEN=secrets.token_urlsafe(32);LOCK=threading.Lock()

def esc(v):return html.escape(str(v),quote=True)
def form(fields,caption,confirm=False):
    hidden=''.join(f'<input type="hidden" name="{esc(k)}" value="{esc(v)}">' for k,v in dict(fields,token=TOKEN).items())
    return '<form action="/action" method="post">'+hidden+'<button'+(' class="warning"' if confirm else '')+'>'+esc(caption)+'</button></form>'
def page(message=''):
    body=['<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>BarkMonitor Control Center</title><style>body{font:16px system-ui,sans-serif;background:#f4f6f8;color:#172331;max-width:960px;margin:28px auto;padding:0 18px}section{background:white;border:1px solid #dae1e7;border-radius:12px;padding:18px;margin:14px 0}h1,h2{margin:0 0 10px}h2{font-size:19px}p{line-height:1.5}small{color:#546574}form{display:inline-block;margin:4px}button,a.btn{font:inherit;font-size:14px;border:1px solid #b9c6d2;border-radius:7px;background:white;color:#172331;padding:8px 12px;cursor:pointer;text-decoration:none}button.warning{border-color:#b97b48;color:#914a20}pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:12px;background:#edf1f5;padding:12px;border-radius:7px}hr{border:0;border-top:1px solid #e2e7ed}summary{cursor:pointer}</style></head><body><h1>BarkMonitor Control Center</h1><small>BarkMonitor 1.0 review preview · This Mac only · Refresh to see current status</small><p><a class="btn" href="/">Refresh</a> <a class="btn" href="http://127.0.0.1:8765/management">Management approvals</a> <a class="btn" href="http://192.168.1.150:8765/">Regular dashboard</a> <a class="btn" href="/episode-review">Evidence review</a> <a class="btn" href="/evidence-report">Daily evidence summary</a></p>']
    if message:body.append('<section>'+esc(message)+'</section>')
    jobs=r.status()['jobs'];pending=[j for j in jobs if j['state']=='pending']
    body.append('<section><h2>Approval overview</h2><p>Research: <strong>'+str(len(pending))+' pending</strong> · <a href="#research">Review research requests</a></p>')
    try:
        import sqlite3
        from pathlib import Path
        db=Path.home()/'.barkmonitor-management-v02/requests.sqlite3'
        if db.is_symlink() or not db.is_file():raise ValueError('Legacy queue unavailable')
        con=sqlite3.connect(db.as_uri()+'?mode=ro',uri=True,timeout=2)
        try:count=sum(json.loads(b)['expires']>time.time() for (b,) in con.execute("SELECT body FROM requests WHERE state='pending'"))
        finally:con.close()
        body.append('<p>Settings, backup and RF18 requests: <strong>'+str(count)+' pending</strong> · <a href="http://127.0.0.1:8765/management">Open existing approvals</a></p>')
    except Exception:body.append('<p>Existing management queue unavailable; <a href="http://127.0.0.1:8765/management">Open existing approvals</a></p>')
    body.append('</section>')
    body.append('<section><h2>Services</h2><p>Recorder stop/restart creates a monitoring gap. Dashboard and research actions do not intentionally stop the recorder. A running process does not prove audio capture.</p>')
    for k in s.KEYS:
        try:v=s.inspect(k)
        except Exception as e:v={'state':'unknown','pid':None,'last_exit':str(e)[:150]}
        body.append('<hr><strong>'+esc(k.title())+'</strong> — '+esc(v['state'])+' · PID '+esc(v['pid'] or '—')+' · last exit '+esc(v['last_exit'] or '—')+'<br>')
        if k!='control':
            for action in ('start','stop','restart'):
                body.append(form({'op':'service-confirm' if action!='start' else 'service','service':k,'action':action},action.title(),action!='start'))
        try:body.append('<details><summary>Recent log</summary><pre>'+esc(s.log_tail(k))+'</pre></details>')
        except Exception as e:body.append('<small>'+esc(e)+'</small>')
    body.append('<hr><strong>MCP tunnel</strong><p>Managed independently. <a href="http://127.0.0.1:8767/">Software updates and tunnel status</a>. This service does not store or read the tunnel API key.</p></section>')
    policy=continuous.status()
    body.append('<section><h2>Automatic evidence review</h2><p>'+esc(policy['state'])+' · Fixed review-only batch every 15 minutes. No suppression, evidence writes, model training or downloads. Software/model changes or a failed automatic job pause processing. Disabling prevents future batches, not a batch already running.</p>')
    body.append(form({'op':'continuous','action':'disable' if policy['enabled'] else 'enable'},'Disable automatic review' if policy['enabled'] else 'Approve automatic review',True))
    if policy['enabled'] and policy['state']!='Enabled':body.append(form({'op':'continuous','action':'enable'},'Reauthorize automatic review',True))
    body.append('</section>')
    body.append('<section id="research"><h2>AI research</h2><p>Fixed experiments only. Proposals expire after 30 minutes. Setup downloads fixed Python packages and YAMNet v1 to a private research environment. Evaluation reads verified development audio locally and writes only private experimental models and aggregate results. Episode review writes a private review index, not evidence or model changes.</p>')
    for kind,desc in r.JOBS.items():body.append(form({'op':'propose','kind':kind},'Propose '+desc[0]))
    for j in jobs:
        body.append('<hr><strong>'+esc(j['description'])+'</strong> — '+esc(j['state'])+'<br><small>'+esc(j['id'])+' · '+esc(time.strftime('%Y-%m-%d %H:%M:%S',time.localtime(j['created'])))+'</small>')
        if j['state']=='pending':
            body.append('<p>Approved job fingerprint: <small>'+esc(j['hash'])+'</small></p>')
            for action in ('approve','reject'):body.append(form({'op':'decide','id':j['id'],'hash':j['hash'],'action':action},action.title(),action=='approve'))
        elif j['state']=='completed':body.append('<details><summary>Aggregate report</summary><pre>'+esc(json.dumps(r.report(j['id'])['report'],indent=2))+'</pre></details>')
        elif j.get('progress'):body.append('<p>Batch progress: '+esc(j['progress']['attempted'])+' attempted · '+esc(j['progress']['analyzed'])+' analyzed · '+esc(j['progress']['reused'])+' cached</p>')
        elif j['error']:body.append('<p>'+esc(j['error'])+'</p>')
    body.append('</section><small>Original audio remains served by the existing dashboard. Private review index is local only. Keep the Mac awake and signed in for GUI-session agents.</small></body></html>')
    return ''.join(body).encode()

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def authorized(self):
        return self.client_address[0]=='127.0.0.1' and self.headers.get_all('Host')==[HOST] and not any(self.headers.get_all(x) for x in ('Forwarded','X-Forwarded-For','X-Forwarded-Host','X-Forwarded-Proto','X-Real-IP'))
    def send(self,status,data=b'',location=None):
        self.send_response(status);self.send_header('Content-Type','text/html; charset=utf-8');self.send_header('Content-Length',str(len(data)));self.send_header('Cache-Control','no-store');self.send_header('X-Frame-Options','DENY');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Referrer-Policy','same-origin');self.send_header('Content-Security-Policy',"default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
        if location:self.send_header('Location',location)
        self.end_headers();self.wfile.write(data)
    def do_GET(self):
        if not self.authorized():return self.send(403,b'Forbidden')
        u=urlsplit(self.path)
        if u.path not in ('/','/episode-review','/evidence-report'):return self.send(404,b'Not found')
        try:
            if u.path=='/evidence-report':
                import evidence_report
                args=parse_qs(u.query,max_num_fields=1)
                if set(args)-{'day'} or any(len(v)!=1 for v in args.values()):raise ValueError('Invalid report date')
                return self.send(200,evidence_report.page(args.get('day',[None])[0]))
            if u.path=='/episode-review':
                import episode_page
                return self.send(200,episode_page.page())
            self.send(200,page())
        except Exception as e:self.send(500,esc(str(e)[:300]).encode())
    def do_POST(self):
        if not self.authorized() or self.headers.get_all('Origin')!=[ORIGIN] or self.path!='/action':return self.send(403,b'Forbidden')
        try:
            if self.headers.get_all('Content-Type')!=['application/x-www-form-urlencoded'] or len(self.headers.get_all('Content-Length') or [])!=1 or self.headers.get('Transfer-Encoding'):raise ValueError('Invalid form encoding')
            n=int(self.headers['Content-Length']);
            if not 0<n<=4096:raise ValueError('Invalid form size')
            self.connection.settimeout(5);data=parse_qs(self.rfile.read(n).decode(),strict_parsing=True,max_num_fields=8)
            if any(len(v)!=1 for v in data.values()):raise ValueError('Duplicate fields')
            d={k:v[0] for k,v in data.items()};token=d.pop('token','')
            if not secrets.compare_digest(token,TOKEN):return self.send(403,b'Forbidden')
            with LOCK:
                if d.get('op')=='service-confirm' and set(d)=={'op','service','action'} and d['service'] in ('recorder','dashboard','research') and d['action'] in ('stop','restart'):
                    msg='Confirm '+d['action']+' '+d['service']+'. '+('This interrupts evidence monitoring.' if d['service']=='recorder' else 'This stops the selected service temporarily or persistently.')
                    return self.send(200,('<!doctype html><title>Confirm service action</title><h1>'+esc(msg)+'</h1>'+form(dict(d,op='service'),'Confirm '+d['action'],True)+' <a href="/">Cancel</a>').encode())
                if d.get('op')=='service' and set(d)=={'op','service','action'}:s.change(d['service'],d['action'])
                elif d.get('op')=='continuous' and set(d)=={'op','action'} and d['action'] in ('enable','disable'):continuous.authorize_local(d['action']=='enable')
                elif d.get('op')=='propose' and set(d)=={'op','kind'}:r.propose(d['kind'])
                elif d.get('op')=='decide' and set(d)=={'op','id','hash','action'} and d['action'] in ('approve','reject'):r.decide(d['id'],d['hash'],d['action']=='approve')
                else:raise ValueError('Invalid action')
            self.send(303,location='/')
        except Exception as e:self.send(400,page('Action refused: '+str(e)[:300]))

if __name__=='__main__':
    os.umask(0o077);server=ThreadingHTTPServer(('127.0.0.1',8766),Handler);print('Local control center:',ORIGIN,flush=True);server.serve_forever()
