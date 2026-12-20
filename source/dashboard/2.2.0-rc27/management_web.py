"""Dashboard management UI; LAN review only, isolated IPv4 loopback approval.
Local access is a trust boundary, not user authentication. Never reverse proxy.
"""
import hashlib, base64, json, re, secrets, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, parse_qs
import management as m
import approval_bridge
import checkpoint_verify

ID = re.compile(r'[0-9a-f]{32}\Z')
DIGEST = re.compile(r'[0-9a-f]{64}\Z')
MARKUP = '''<section class="panel section" id="management-page" hidden>
<div class="row"><h2>Management Center <span class="pill" id="mgCount">Loading…</span></h2><span class="spacer"></span><button id="mgRefresh" type="button">Refresh</button></div>
<p id="mgMode" class="note">Loading access status…</p><p id="mgStatus" role="status" class="small muted"></p>
<div id="mgPending" class="stack"></div><h2 class="section">Recent request history</h2>
<div class="scroll"><table><thead><tr><th>Request</th><th>Created</th><th>Status</th><th>Checkpoint</th></tr></thead><tbody id="mgHistory"></tbody></table></div>
<p class="tiny">Latest 20 requests. Refreshes every 10 seconds. Backup approval requires the offline Terminal utility with recorder and dashboard stopped. Requests expire after 30 minutes. Checkpoint hashes are compared to the original local request, not an external tamper-proof record.</p>
</section>'''
SCRIPT = r'''(()=>{
const by=id=>document.getElementById(id), node=(tag,t)=>{const e=document.createElement(tag);if(t!==undefined)e.textContent=t;return e};
let busy=false, fetching=false, current=null, csrf=null;
function label(r){if(r.operation==='settings'){const k=Object.keys(r.arguments)[0];return ({debug:'Debug logging',threshold:'Sensitivity',gap:'Episode gap'})[k]||'Settings'}return r.operation==='forest'?'Rebuild RF18 shadow model':'Full offline backup'}
function val(k,v){if(k==='debug')return v?'Enabled':'Disabled';if(k==='threshold')return (v*100).toFixed(0)+'%';if(k==='gap')return v+' seconds';return String(v)}
function fmt(t){return new Date(t*1000).toLocaleString()}
async function req(path,options){const res=await fetch(path,{cache:'no-store',credentials:'same-origin',...options});const d=await res.json();if(!res.ok||d.ok===false)throw Error(d.error||'Request failed');return d}
function putStatus(s){by('mgStatus').textContent=s}
function btn(name,fn,primary=false){const b=node('button',name);b.type='button';if(primary)b.className='primary';b.onclick=fn;return b}
async function decide(r,action){if(busy||!current||!current.local||!csrf)return;const k=Object.keys(r.arguments)[0];const details=r.operation==='settings'?label(r)+': '+val(k,r.before[k])+' → '+val(k,r.arguments[k]):label(r);if(!window.confirm(action.toUpperCase()+' this exact request?\n\n'+details+'\nID: '+r.id+'\nFingerprint: '+r.digest.slice(0,12)+'\nExpires: '+fmt(r.expires)))return;busy=true;for(const b of by('mgPending').querySelectorAll('button'))b.disabled=true;putStatus('Processing '+action+'…');try{const d=await req('/api/management/decision',{method:'POST',headers:{'Content-Type':'application/json','X-BarkMonitor-Management-Token':csrf},body:JSON.stringify({id:r.id,digest:r.digest,action})});putStatus(d.message||'Operation completed.')}catch(e){putStatus(String(e)+' — refresh before retrying.')}finally{busy=false;await refresh(false)}}
async function verify(r,out,b){b.disabled=true;out.textContent='Checking…';try{const d=await req('/api/management/checkpoint?id='+encodeURIComponent(r.id));out.textContent=(d.verified?'Verified':'Verification failed')+' · '+d.files.map(x=>x.file+': '+x.status).join('; ')+(d.unexpected_entries.length?' · Unexpected files: '+d.unexpected_entries.join(', '):'')}catch(e){out.textContent=String(e)}finally{b.disabled=false}}
function render(d){current=d;csrf=d.token||null;const p=by('mgPending'),h=by('mgHistory'),mode=by('mgMode');mode.replaceChildren();mode.append(document.createTextNode(d.local?'Local management access. Review each request before approving. This trusts users and programs on this Mac.':'LAN review only. Approve or reject on the BarkMonitor MacBook. '));if(!d.local){const a=node('a','Open local approval on this Mac');a.href=d.local_url;a.rel='noopener';mode.append(a)}
const pending=d.requests.filter(r=>r.state==='pending');by('mgCount').textContent=d.pending_count+' pending';p.replaceChildren();h.replaceChildren();if(!pending.length)p.append(node('p','No pending requests in the latest 20.'));
for(const r of pending){const c=node('div');c.className='card blue';c.append(node('h3',label(r)));if(r.operation==='settings'){const k=Object.keys(r.arguments)[0];c.append(node('p','Current at request: '+val(k,r.before[k])+' → Requested: '+val(k,r.arguments[k])));c.append(node('p',k==='debug'?'Debug logging may increase disk use.':'Changing detection settings may affect evidence collection and statistics.'))}else c.append(node('p',r.operation==='forest'?'Shadow only. Model and labels are checked before execution; training can briefly occupy the dashboard.':'Stop recorder and dashboard first; approve with Terminal.'));
const small=node('p','Request '+r.id+' · Expires '+fmt(r.expires));small.className='tiny';c.append(small);if(d.local){const row=node('div');row.className='row';row.append(btn('Reject',()=>decide(r,'reject')));if(r.operation!=='backup')row.append(btn('Approve',()=>decide(r,'approve'),true));c.append(row)}p.append(c)}
for(const r of d.requests){const tr=node('tr'),detail=node('td');detail.append(node('strong',label(r)));if(r.operation==='settings'){const k=Object.keys(r.arguments)[0];detail.append(node('div',val(k,r.before[k])+' → '+val(k,r.arguments[k])))}const ident=node('div',r.id);ident.className='tiny';detail.append(ident);tr.append(detail,node('td',fmt(r.created)),node('td',r.state.toUpperCase()));const td=node('td');if(r.state==='completed'&&r.operation!=='backup'){const out=node('div');out.className='tiny';const b=btn('Verify',()=>verify(r,out,b));td.append(b,out)}else td.textContent=r.state==='completed'?'Offline backup completed':'—';tr.append(td);h.append(tr)}}
let lastSignature='';async function refresh(force=true){if(busy||fetching)return;fetching=true;try{const d=await req('/api/management/requests');const signature=JSON.stringify(d);if(signature!==lastSignature||force){render(d);lastSignature=signature}if(force)putStatus('Updated '+new Date().toLocaleTimeString());const link=document.getElementById('mgMenuCount');if(link)link.textContent=d.pending_count?' ('+d.pending_count+' pending)':''}catch(e){putStatus(String(e));csrf=null;current=null;by('mgPending').replaceChildren();by('mgCount').textContent='Unavailable'}finally{fetching=false}}
by('mgRefresh').onclick=()=>refresh();refresh(false);setInterval(()=>refresh(false),10000);
})();'''
LOCAL_STYLE = '''body{font:15px/1.5 -apple-system,BlinkMacSystemFont,Arial,sans-serif;background:#edf1f5;color:#162b3a;margin:0}main{max-width:1100px;margin:auto;padding:24px}h1{margin:0}h2{font-size:19px}h3{font-size:16px;margin:0}p{margin:8px 0}.panel,.card{background:#fff;border:1px solid #dce4eb;border-radius:10px;padding:16px;margin:12px 0}.row{display:flex;align-items:center;gap:12px;flex-wrap:wrap}.spacer{flex:1}.pill{font-size:13px;background:#e9eef3;border-radius:6px;padding:5px 8px}.note{background:#edf5ff;padding:12px;border-radius:7px}.tiny,.muted{font-size:12px;color:#506477;overflow-wrap:anywhere}button{border:1px solid #aebecd;background:white;border-radius:6px;padding:8px 14px;cursor:pointer;font:inherit}button.primary{background:#245b9b;color:white}button:disabled{opacity:.5;cursor:not-allowed}table{border-collapse:collapse;width:100%;font-size:13px}th,td{padding:10px;text-align:left;border-bottom:1px solid #dce4eb;vertical-align:top;overflow-wrap:anywhere}.scroll{overflow:auto}a{color:#245b9b}'''

def exact_header(h,name,value):
    return h.headers.get_all(name,[]) == [value]
def local(h):
    return (getattr(h.server,'management_local',False) is True and h.server.server_address[0]=='127.0.0.1' and h.client_address[0]=='127.0.0.1' and exact_header(h,'Host',h.server.management_host) and not any(h.headers.get_all(k,[]) for k in ('Forwarded','X-Forwarded-For','X-Forwarded-Host','X-Forwarded-Proto','X-Real-IP')))
def send(h,d,status=200):
    b=json.dumps(d,allow_nan=False).encode();h.send_response(status);h.send_header('Content-Type','application/json');h.send_header('Content-Length',str(len(b)));h.send_header('Cache-Control','no-store');h.send_header('X-Content-Type-Options','nosniff');h.send_header('Cross-Origin-Resource-Policy','same-origin');h.send_header('X-Frame-Options','DENY');h.end_headers();h.wfile.write(b)
def get(h,path,query):
    if path not in ('/api/management/requests','/api/management/checkpoint'):return False
    try:
        if h.headers.get('Sec-Fetch-Site') in ('cross-site','same-site'):send(h,{'error':'Cross-origin request refused'},403);return True
        if path.endswith('/requests'):
            rows=m.list_requests();islocal=local(h);visible=[]
            # Latest 20 history rows; count pending separately (the queue is capped at 10).
            with m.db() as c:
                count=sum(m.unpack(r)['state']=='pending' for r in c.execute("SELECT * FROM requests WHERE state='pending'"))
            for r in rows:
                v={k:r[k] for k in ('id','operation','arguments','created','expires','state')};v['before']={k:r['before'][k] for k in r['arguments']} if r['operation']=='settings' else None
                if islocal:v['digest']=r['digest']
                visible.append(v)
            d={'requests':visible,'pending_count':count,'local':islocal,'local_url':'http://127.0.0.1:'+str(h.server.server_port)+'/management'}
            if islocal:d['token']=h.server.management_token
            send(h,d)
        else:
            q=parse_qs(query);rid=q.get('id',[''])[0]
            if not ID.fullmatch(rid):raise ValueError('Invalid request ID')
            send(h,checkpoint_verify.verify(rid))
    except (ValueError, OSError, KeyError, TypeError) as e:send(h,{'error':str(e)[:300]},400)
    return True

def post(h,path):
    if path!='/api/management/decision':return False
    # This gate runs before any body parsing or state mutation, including on LAN.
    if not local(h) or not exact_header(h,'Origin','http://'+h.server.management_host) or h.headers.get('Sec-Fetch-Site') not in (None,'same-origin') or not exact_header(h,'X-BarkMonitor-Management-Token',h.server.management_token):
        send(h,{'error':'Local same-origin approval required'},403);return True
    try:
        if not exact_header(h,'Content-Type','application/json') or h.headers.get_all('Transfer-Encoding',[]):raise ValueError('JSON required')
        lengths=h.headers.get_all('Content-Length',[])
        if len(lengths)!=1:raise ValueError('Invalid request length')
        n=int(lengths[0]);
        if not 0<n<=2048:raise ValueError('Invalid request length')
        h.connection.settimeout(10);q=json.loads(h.rfile.read(n))
        if type(q) is not dict or set(q)!={'id','digest','action'} or not all(type(v) is str for v in q.values()) or not ID.fullmatch(q['id']) or not DIGEST.fullmatch(q['digest']) or q['action'] not in ('approve','reject'):raise ValueError('Invalid decision')
        r=m.get(q['id'])
        if r['state']!='pending' or not secrets.compare_digest(r['digest'],q['digest']):raise ValueError('Request no longer pending or fingerprint differs')
        if q['action']=='reject':m.reject(r['id'],r['digest']);send(h,{'ok':True,'message':'Request rejected.'})
        else:
            if r['operation']=='backup':raise ValueError('Full backup requires offline Terminal approval.')
            out=approval_bridge.execute(h.server.store,h.server.management_api,r['id'],r['digest'])
            send(h,{'ok':out['ok'],'message':'Approved operation completed. Check live health.' if out['ok'] else 'Operation failed.','error':out.get('error')},200 if out['ok'] else 409)
    except (ValueError,OSError,KeyError,TypeError) as e:send(h,{'error':str(e)[:300]},409)
    return True

def page(h):
    if not local(h):send(h,{'error':'Local management only'},403);return
    import html
    back=html.escape(h.server.management_back,quote=True)
    markup=MARKUP.replace(' hidden>','>',1)
    b=('<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>BarkMonitor Management</title><style>'+LOCAL_STYLE+'</style><main id="mgLocalPage"><header><h1>BarkMonitor</h1><p>Management v0.2.2 · Local approval</p><nav><a href="'+back+'">Dashboard &amp; Graphs</a> · <a href="'+back+'#settings-page">Settings</a> · <a href="'+back+'#evidence-page">Evidence</a> · <strong>Management</strong></nav></header>'+markup+'</main><script>'+SCRIPT+'</script></html>').encode()
    digest=base64.b64encode(hashlib.sha256(SCRIPT.encode()).digest()).decode()
    h.send_response(200);h.send_header('Content-Type','text/html; charset=utf-8');h.send_header('Content-Length',str(len(b)));h.send_header('Cache-Control','no-store');h.send_header('X-Frame-Options','DENY');h.send_header('X-Content-Type-Options','nosniff');h.send_header('Referrer-Policy','no-referrer');h.send_header('Cross-Origin-Resource-Policy','same-origin');h.send_header('Content-Security-Policy',"default-src 'none'; script-src 'sha256-"+digest+"'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'");h.end_headers();h.wfile.write(b)
class LocalHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if not local(self):send(self,{'error':'Local management only'},403);return
        p=urlsplit(self.path)
        if p.path in ('/','/management'):page(self)
        elif not get(self,p.path,p.query):send(self,{'error':'Not found'},404)
    def do_POST(self):
        if not post(self,self.path):send(self,{'error':'Not found'},404)
    def log_message(self,*args):pass

def configure(server,store,api,back,enabled=False):
    server.management_local=enabled;server.management_host='127.0.0.1:'+str(server.server_port);server.management_token=secrets.token_urlsafe(32) if enabled else None;server.management_api=api;server.management_back=back;server.store=store

def start_local(port,store,api,back):
    s=ThreadingHTTPServer(('127.0.0.1',port),LocalHandler);configure(s,store,api,back,True);t=threading.Thread(target=s.serve_forever,daemon=True);t.start();return s
