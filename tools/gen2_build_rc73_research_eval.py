"""Build an offline RC73 research-evaluation prototype. Never deploys."""
import base64
import hashlib
import io
from pathlib import Path
import re
import zipfile

import gen2_build_dashboard_preflight_draft as draft
import gen2_build_rc73_candidate as rc73

PINS={
 'prospective_eval.py':'1863f0ca69d9dd3d101b5f8d151788a8a6980d11bb7bab4d416af4763c0233b6',
 'fresh_experiment.py':'f837db98d3634c3e429b664e07fc725d43ff4ceebfb686cdb36db200d863dd93',
 'existing_features_and_forest.py':'df62fd1baedef00604ce0eef4a6a31dc260c8b38ec4afdf6a4f4336fd46b9b13',
}
MAIN=b'''import json
from pathlib import Path
from prospective_eval import evaluate
try:
 print(json.dumps(evaluate(Path.home()),sort_keys=True,allow_nan=False))
except Exception:
 raise SystemExit(1)
'''

BLOCK=r'''
# Fixed research-only evaluation; the embedded worker cannot accept arguments.
_re_payload=__PAYLOAD__
_re_sha=__SHA__
_re_guard=threading.Lock()
_re_state={'state':'not_started','production_ready':False}

def _re_run(manager,fd):
    global _re_state
    import base64, subprocess
    try:
        raw=base64.b64decode(_re_payload,validate=True)
        if len(raw)>262144 or hashlib.sha256(raw).hexdigest()!=_re_sha:raise ValueError('worker integrity')
        with tempfile.TemporaryDirectory(dir=manager.root,prefix='.gen2-eval-') as temp:
            path=Path(temp)/'worker.pyz'
            with path.open('xb') as f:f.write(raw);f.flush();os.fsync(f.fileno())
            result=subprocess.run([sys.executable,'-I','-B',str(path)],stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                env={'HOME':str(manager.home),'PATH':'/usr/bin:/bin','LC_ALL':'C'},timeout=300,check=True)
        if len(result.stdout)>8192:raise ValueError('report too large')
        report=json.loads(result.stdout)
        if (not isinstance(report,dict) or report.get('production_ready') is not False or
                report.get('model_sha256')!='5bc7d9faae95353760ad03b532c873bf8449207bc6e834fe27e563f55369e614' or
                report.get('state') not in ('no_reviews','no_eligible_reviews','scored')):
            raise ValueError('invalid report')
        with _re_guard:_re_state={'state':'completed','report':report,'production_ready':False}
    except Exception:
        with _re_guard:_re_state={'state':'failed','message':'Evaluation unavailable; check model and reviews.','production_ready':False}
    finally:os.close(fd)

_re_old_get=ai_get
def ai_get(h,path):
    if path!='/api/ai-management/gen2-research-eval/status':return _re_old_get(h,path)
    if not ai_admin(h) or h.headers.get('Sec-Fetch-Site') in ('cross-site','same-site'):
        management_web.send(h,{'error':'Trusted management access required'},403);return True
    with _re_guard:result=dict(_re_state)
    management_web.send(h,result);return True

_re_old_post=ai_post
def ai_post(h,path):
    global _re_state
    if path!='/api/ai-management/gen2-research-eval/run':return _re_old_post(h,path)
    exact=management_web.exact_header
    if (not ai_admin(h) or not exact(h,'Origin',admin_origin(h)) or
        h.headers.get('Sec-Fetch-Site') not in (None,'same-origin') or
        not exact(h,'X-BarkMonitor-Management-Token',h.server.management_token)):
        management_web.send(h,{'error':'Trusted local authorization required'},403);return True
    fd=None
    try:
        if not exact(h,'Content-Type','application/json') or not exact(h,'Content-Length','2') or h.headers.get_all('Transfer-Encoding',[]):raise ValueError('Invalid request')
        h.connection.settimeout(10)
        if h.rfile.read(2)!=b'{}':raise ValueError('Invalid request')
        manager=h.server.store.ai_management
        manager.safe_root()
        management_web.m.check_protection(manager.home/'BarkMonitor')
        with _re_guard:
            if _re_state.get('state')=='running':raise ValueError('Evaluation already running')
            fd=manager.lock()
            _re_state={'state':'running','production_ready':False}
            try:threading.Thread(target=_re_run,args=(manager,fd),daemon=True).start()
            except BaseException:
                os.close(fd);fd=None;_re_state={'state':'failed','production_ready':False};raise
        management_web.send(h,{'state':'running','production_ready':False},202)
    except (OSError,ValueError,PermissionError):
        management_web.send(h,{'error':'Evaluation not accepted; check protection and job status.'},409)
    return True

AI_CURRENT_MARKUP += """<section class="panel"><h2>Research model evaluation</h2>
<p>Scores saved blind reviews against the frozen research model. Audit and detector-selected clips are reported separately. Does not activate a model.</p>
<button id="reRun" disabled>Evaluate saved blind reviews</button><p id="reStatus" role="status"></p><pre id="reResult"></pre></section>"""
AI_CURRENT_JS += r"""
;(()=>{const b=document.getElementById('reRun'),s=document.getElementById('reStatus'),o=document.getElementById('reResult');if(!b||!s||!o)return;
let busy=false;async function refresh(){try{const r=await fetch('/api/ai-management/gen2-research-eval/status',{cache:'no-store'}),d=await r.json();if(!r.ok)throw Error();s.textContent=d.state;o.textContent=d.report?JSON.stringify(d.report,null,2):'';b.disabled=busy||d.state==='running';}catch(e){b.disabled=true;s.textContent='Status unavailable';}}
b.addEventListener('click',async()=>{if(busy||b.disabled)return;busy=true;b.disabled=true;try{const a=await fetch('/api/ai-management/status',{cache:'no-store'}),t=await a.json();if(!a.ok||typeof t.token!=='string')throw Error();const r=await fetch('/api/ai-management/gen2-research-eval/run',{method:'POST',headers:{'Content-Type':'application/json','X-BarkMonitor-Management-Token':t.token},body:'{}'});if(!r.ok)throw Error();}catch(e){s.textContent='Evaluation could not start';}finally{busy=false;await refresh();}});refresh();setInterval(refresh,15000);})();
"""
'''

def build(base, preflight_dir, research_dir):
    candidate=rc73.build(base,preflight_dir)
    files={}
    for name,expected in PINS.items():
        raw=(Path(research_dir)/name).read_bytes()
        if hashlib.sha256(raw).hexdigest()!=expected:raise ValueError('research source mismatch: '+name)
        files[name]=raw
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,'w',compression=zipfile.ZIP_STORED) as z:
        for name,raw in sorted({'__main__.py':MAIN,**files}.items()):
            info=zipfile.ZipInfo(name,date_time=(1980,1,1,0,0,0));info.create_system=3;info.external_attr=0o100644<<16
            z.writestr(info,raw)
    payload=buf.getvalue()
    block=BLOCK.replace('__PAYLOAD__',repr(base64.b64encode(payload).decode())).replace('__SHA__',repr(hashlib.sha256(payload).hexdigest())).encode()
    before,tail=candidate.split(draft.BEGIN,1);old,after=tail.split(draft.END,1)
    match=re.search(rb"M73_BLOCK_SHA='([0-9a-f]{64})'",old)
    if not match:raise ValueError('RC73 proof missing')
    normalized=old[:match.start(1)]+b'0'*64+old[match.end(1):]+block
    digest=hashlib.sha256(normalized).hexdigest().encode()
    merged=normalized[:match.start(1)]+digest+normalized[match.end(1):]
    result=before+draft.BEGIN+merged+draft.END+after
    compile(result,'<offline-rc73-research-eval>','exec')
    return result
