"""Local Unix socket only; not registered in MCP or the LAN HTTP API."""
import json, os, socket, socketserver, stat, threading, time
from pathlib import Path
import management as m

def execute(store,api,rid,digest):
    r=m.claim(rid,digest,{'settings','forest'}); cp=None
    try:
        with store.lock:
            m.preflight(store.root,r)
            if store.forest.busy or store.learner.busy: raise ValueError('Training busy; propose again when idle')
            if api.config(store.root)['calibrationUntil']>time.time(): raise ValueError('Calibration active')
            cp=m.checkpoint(store.root,r)
            if r['operation']=='settings':
                p=store.root/'settings-v02.json'; before=json.loads(m.filebytes(p)); after=dict(before,**r['arguments'])
                api.atomic_json(p,after)
                if json.loads(m.filebytes(p))!=after: raise ValueError('Settings verification failed')
                result={'before':before,'after':after,'checkpoint':cp,'note':'Recorder applies settings on next poll; verify live health.'}
            else:
                # Use same forest lock and trainer as dashboard button; keep store lock to block concurrent HTTP edits.
                with store.forest.lock:
                    if store.forest.busy: raise ValueError('RF fit already running')
                    store.forest.busy=True; store.forest.error=None
                try:
                    report=api.build_shadow_forest(store.root)
                    installed=json.loads(m.filebytes(store.root/api.RF_FILE))
                    if installed.get('version')!=report.get('version') or installed.get('algorithm')!='rf18-shadow': raise ValueError('Model verification failed')
                    result={'version':report['version'],'gate_met':report['gate_met'],'checkpoint':cp,'note':'Shadow only; verify live model version.'}
                except Exception as e:
                    store.forest.error=str(e); raise
                finally:
                    with store.forest.lock: store.forest.busy=False
        m.finish(rid,'completed',result); return {'ok':True,**result}
    except Exception as e:
        result={'error':str(e)[:500],'checkpoint':cp,'note':'Check live state; no automatic retry or restoration.'}
        m.finish(rid,'failed',result); return {'ok':False,**result}

def start(store,api):
    if store.root.resolve()!=m.ROOT.resolve(): raise ValueError('Management requires standard BarkMonitor data path')
    p=Path(m.socket_path())
    if p.exists() or p.is_symlink():
        if not stat.S_ISSOCK(p.lstat().st_mode) or p.lstat().st_uid!=os.getuid(): raise ValueError('Unsafe socket path')
        with socket.socket(socket.AF_UNIX) as s:
            try: s.connect(str(p))
            except ConnectionRefusedError: p.unlink()
            else: raise ValueError('Management bridge already running')
    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            self.request.settimeout(10)
            try:
                q=json.loads(self.rfile.readline(4096))
                if not isinstance(q,dict) or set(q)!={'id','digest'}: raise ValueError('Invalid local request')
                result=execute(store,api,q['id'],q['digest'])
            except Exception as e: result={'ok':False,'error':str(e)[:500]}
            self.wfile.write((json.dumps(result)+'\n').encode())
    server=socketserver.UnixStreamServer(str(p),Handler); os.chmod(p,0o600)
    t=threading.Thread(target=server.serve_forever,daemon=True);t.start()
    return server,p

def stop(bridge):
    server,p=bridge; server.shutdown();server.server_close();p.unlink(missing_ok=True)
