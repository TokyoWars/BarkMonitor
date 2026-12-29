"""RC68 fixed local approval/runtime, appended to exact RC67 in candidate."""
def m67_base_proof(path):
    raw=Path(path).read_bytes()
    recovered=m68_restore_rc67(raw)
    if hashlib.sha256(recovered).hexdigest()!=M68_BASE:raise ValueError('RC67 source proof failed')
    return True

def m68_restore_rc67(raw):
    a=b'\n# BEGIN RC68 MAINTENANCE ONLY\n';b=b'\n# END RC68 MAINTENANCE ONLY\n'
    if raw.count(a)!=1 or raw.count(b)!=1:raise ValueError('unexpected RC68 source')
    pre,rest=raw.split(a,1);_,post=rest.split(b,1)
    out=pre+post
    before,after=out.split(b'\n# BEGIN RC67 MAINTENANCE ONLY\n',1)
    for new,old in ((b"DASHBOARD_VERSION='2.2.0-rc68'",b"DASHBOARD_VERSION='2.2.0-rc67'"),(b'int(version[1])>68',b'int(version[1])>67')):
        if before.count(new)!=1:raise ValueError('unexpected version anchor')
        before=before.replace(new,old,1)
    return before+b'\n# BEGIN RC67 MAINTENANCE ONLY\n'+after

def m68_status(manager,state):
    if state not in M68_STATES:raise ValueError('invalid state')
    atomic_json(manager.root/M68_STATUS,{'schema':1,'state':state,'updated_epoch':int(time.time())})

def m68_audit(manager,guard):
    import sys
    d=sys.modules[__name__];m67_base_proof(d.__file__);guard()
    adapter=m67_module(M67_ADAPTER_SOURCE,'m68_metadata_adapter')
    adapter.check_source=m67_source_check
    if hashlib.sha256(d.RC33_CODE.encode()).hexdigest()!=M67_WORKER:raise ValueError('worker mismatch')
    worker=m67_module(M67_WORKER_METADATA_SOURCE,'m68_exact_worker');worker._m67_source_sha256=M67_WORKER
    audit=m67_module(M68_AUDIT_SOURCE,'m68_fixed_audit')
    return m68_validate(audit.audit68(adapter,d,worker,manager.home,guard,int(time.time()),lambda:sr_health(manager.home/'BarkPrint-Live')))

def m68_connector_code(old):
    if m67_connector_code(old)!=old:raise ValueError('verified RC67 connector required')
    s=old.decode('utf8');anchor='# END RC67 fixed reconciliation readback\n'
    if s.count(anchor)!=1:raise ValueError('unexpected connector anchor')
    block='\n# BEGIN RC68 fixed Gen2 readback\n'+M68_READBACK_SOURCE+"\n_m68_previous_training=TOOLS['get_training_progress'][2]\ndef _m68_training():\n    r=_m68_previous_training()\n    r['gen2_preflight']=m68_readback(Path.home(),sr_read)\n    return r\nTOOLS['get_training_progress']=(TOOLS['get_training_progress'][0],EMPTY,_m68_training)\n# END RC68 fixed Gen2 readback\n"
    if '# BEGIN RC68 fixed Gen2 readback' in s:
        if s.count(anchor+block)!=1:raise ValueError('unexpected existing readback')
        return old
    if 'gen2_preflight' in s:raise ValueError('readback conflict')
    out=s.replace(anchor,anchor+block,1).encode();compile(out,'server.py','exec');return out

def m68_probe(path):
    tools,health=connector_probe(path)
    msg={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'get_training_progress','arguments':{}}}
    p=subprocess.run([sys.executable,'-B',str(path)],input=(json.dumps(msg)+'\n').encode(),capture_output=True,timeout=40)
    if p.returncode or len(p.stdout)>4*1024**2:raise ValueError('Gen2 readback probe failed')
    response=json.loads(p.stdout.splitlines()[0])['result']
    if response.get('isError'):raise ValueError('Gen2 readback unavailable')
    return tools,health,json.loads(response['content'][0]['text']).get('gen2_preflight')

def m68_start(manager):
    deadline=time.monotonic()+1800;m67_guard(manager,deadline);fd=manager.lock()
    def run():
        report=None
        try:
            guard=lambda:m67_guard(manager,deadline)
            report=m68_audit(manager,guard);guard()
            atomic_json(manager.root/M68_REPORT,report)
            m68_install(manager,report);guard()
            if tunnel_reload(manager.home,SR_CONNECTOR_HELPER).get('state')!='complete':raise ValueError('diagnostic reload unverified')
            m68_status(manager,'completed')
        except Exception:m68_status(manager,'connector_failed' if report is not None else 'failed')
        finally:os.close(fd)
    try:m68_status(manager,'running');threading.Thread(target=run,daemon=True).start()
    except BaseException:os.close(fd);raise

_m68_old_get=ai_get
_m68_old_post=ai_post
def ai_get(h,path):
    if path!='/api/ai-management/maintenance68/status':return _m68_old_get(h,path)
    if not ai_admin(h) or h.headers.get('Sec-Fetch-Site') in ('cross-site','same-site'):
        management_web.send(h,{'error':'Trusted management access required'},403);return True
    management_web.send(h,m68_readback(h.server.store.ai_management.home,sr_read));return True

def ai_post(h,path):
    if path!='/api/ai-management/maintenance68/run':return _m68_old_post(h,path)
    exact=management_web.exact_header
    if not ai_admin(h) or not exact(h,'Origin',admin_origin(h)) or h.headers.get('Sec-Fetch-Site') not in (None,'same-origin') or not exact(h,'X-BarkMonitor-Management-Token',h.server.management_token):
        management_web.send(h,{'error':'Trusted local same-origin approval required'},403);return True
    try:
        if not exact(h,'Content-Type','application/json') or not exact(h,'Content-Length','2') or h.headers.get_all('Transfer-Encoding',[]):raise ValueError('Invalid fixed request')
        h.connection.settimeout(10)
        if h.rfile.read(2)!=b'{}':raise ValueError('Invalid fixed request')
        m68_start(h.server.store.ai_management);management_web.send(h,{'ok':True},202)
    except (OSError,ValueError,TimeoutError):management_web.send(h,{'error':'Audit not started: busy, unavailable or invalid request'},409)
    return True

AI_CURRENT_MARKUP=AI_CURRENT_MARKUP.replace('BarkMonitor 2.2.0-rc67 (maintenance only)','BarkMonitor 2.2.0-rc68 (maintenance only)')+'''<section class="panel" id="maintenance68"><h2>Gen2 evidence preflight</h2><p>Read-only integrity verification and snapshot observations. This does not activate Gen2. Only aggregate counts are returned.</p><button id="m68Run" disabled>Approve &amp; verify Gen2 evidence</button><p id="m68State" role="status">Checking audit status…</p><pre id="m68Report">No verified report</pre></section>'''
AI_CURRENT_JS+=r'''
;(()=>{const btn=document.getElementById('m68Run'),state=document.getElementById('m68State'),report=document.getElementById('m68Report');if(!btn||!state||!report)return;
let pending=false;async function inspect(){try{const r=await fetch('/api/ai-management/maintenance68/status',{cache:'no-store'}),d=await r.json();if(!r.ok)throw Error('Unavailable');state.textContent=d.state==='completed'?'Local audit observed; cutoff not certified':d.state;report.textContent=d.latest_successful_report?JSON.stringify(d.latest_successful_report,null,2):'No verified report';btn.disabled=pending||d.state==='running';}catch(e){state.textContent='Audit status unavailable';btn.disabled=true;}}
btn.addEventListener('click',async()=>{if(pending||!confirm('Run the fixed read-only Gen2 audit and verify/reload only diagnostics? No AI or recording changes.'))return;pending=true;btn.disabled=true;try{const auth=await fetch('/api/ai-management/status',{cache:'no-store'}),a=await auth.json();if(!auth.ok||typeof a.token!=='string')throw Error('Management approval unavailable');const r=await fetch('/api/ai-management/maintenance68/run',{method:'POST',headers:{'Content-Type':'application/json','X-BarkMonitor-Management-Token':a.token},body:'{}'});if(!r.ok)throw Error('Audit could not start');}catch(e){state.textContent=String(e);}finally{pending=false;await inspect();}});inspect();setInterval(inspect,15000);})();
'''
