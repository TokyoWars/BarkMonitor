"""Source-only local integration. Does NOT provision or mutate a connector.
The local status route remains read-only and authorized exactly as RC68.
No remote or new execution path. Worker binder is intentionally not routed
until independently authorized status-first connector provision is verified.
"""

def m69_restore_rc68(raw):
    a=b'\n# BEGIN RC69 STATUS-FIRST DRAFT\n';b=b'\n# END RC69 STATUS-FIRST DRAFT\n'
    if raw.count(a)!=1 or raw.count(b)!=1:raise ValueError('unexpected draft markers')
    pre,rest=raw.split(a,1);_,post=rest.split(b,1)
    source=pre+post
    first,other=source.split(b'\n# BEGIN RC67 MAINTENANCE ONLY\n',1)
    for new,old in ((b"DASHBOARD_VERSION='2.2.0-rc69'",b"DASHBOARD_VERSION='2.2.0-rc68'"),(b'int(version[1])>69',b'int(version[1])>68')):
        if first.count(new)!=1:raise ValueError('unexpected version anchor')
        first=first.replace(new,old,1)
    return first+b'\n# BEGIN RC67 MAINTENANCE ONLY\n'+other

def m67_base_proof(path):
    raw=m69_restore_rc68(Path(path).read_bytes())
    if hashlib.sha256(raw).hexdigest()!=M69_BASE:raise ValueError('RC68 source proof failed')
    if hashlib.sha256(m68_restore_rc67(raw)).hexdigest()!=M68_BASE:raise ValueError('RC67 source proof failed')
    return True

def m69_local_status(home):
    return _m69_status.readback(home,sr_read)

_m69_previous_get=ai_get
def ai_get(h,path):
    if path!='/api/ai-management/maintenance68/status':return _m69_previous_get(h,path)
    if not ai_admin(h) or h.headers.get('Sec-Fetch-Site') in ('cross-site','same-site'):
        management_web.send(h,{'error':'Trusted management access required'},403);return True
    management_web.send(h,m69_local_status(h.server.store.ai_management.home));return True

# A draft must not imply the old run button can recover a failed audit. Keep
# disclosure in an explicit status-only panel and do not call any POST endpoint.
_old_section='<button id="m68Run" disabled>Approve &amp; verify Gen2 evidence</button>'
_new_section='<p id="m69NoRetry">Status only. Existing approval is not repeated. No audit is started by this page.</p>'
if AI_CURRENT_MARKUP.count(_old_section)!=1:raise ValueError('unexpected RC68 control')
AI_CURRENT_MARKUP=AI_CURRENT_MARKUP.replace(_old_section,_new_section).replace('BarkMonitor 2.2.0-rc68 (maintenance only)','BarkMonitor 2.2.0-rc69 (status-first draft)')
# Retain prior exact JS; its RC68 closure exits when the old button is absent.
AI_CURRENT_JS+=r'''
;(()=>{const state=document.getElementById('m68State'),report=document.getElementById('m68Report');if(!state||!report)return;
async function inspect(){try{const response=await fetch('/api/ai-management/maintenance68/status',{cache:'no-store'});if(!response.ok)throw Error('Unavailable');const d=await response.json();state.textContent=[d.state,d.stage,d.failure_code].filter(x=>typeof x==='string').join(' · ');report.textContent=d.current_report?JSON.stringify(d.current_report,null,2):(d.previous_report?'Previous report is not linked to this audit.':'No verified current report');}catch(e){state.textContent='Audit status unavailable';report.textContent='No verified current report';}}
inspect();setInterval(inspect,15000);})();
'''
