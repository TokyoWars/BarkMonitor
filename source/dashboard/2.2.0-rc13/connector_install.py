# Fixed browser-approved diagnostic adapter. No service control or arbitrary inputs.
import ast
import json
import hashlib
import os
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

CONNECTOR_ANCHOR = "def _combined_health():\n    result = health()\n    result['barkprint'] = _bp_health()\n    return result\n"
CONNECTOR_NEW = "def _combined_health():\n    result = health()\n    result['barkprint'] = _bp_health()\n    result['barkprint']['v05_shadow'] = sr_health(Path.home() / 'BarkPrint-Live')\n    return result\n"
CONNECTOR_BIND = "TOOLS['get_system_health'] = (TOOLS['get_system_health'][0] + ' Includes BarkPrint shadow heartbeat when installed.', EMPTY, _combined_health)"
CONNECTOR_MARKER = '# BEGIN v0.5 aggregate diagnostic adapter (RC13)\n'


def connector_code(old, helper):
    s=old.decode('utf-8');compile(s,'server.py','exec')
    if s.count(CONNECTOR_BIND)!=1:raise ValueError('Unknown get_system_health binding; existing connector retained')
    insertion=CONNECTOR_MARKER+helper+'\n# END v0.5 aggregate diagnostic adapter (RC13)\n'+CONNECTOR_NEW
    if CONNECTOR_MARKER in s:
        if s.count(insertion)!=1:raise ValueError('Unknown existing diagnostic adapter')
        return old
    if s.count(CONNECTOR_ANCHOR)!=1:raise ValueError('Unknown connector source; no changes made')
    # Refuse name conflicts instead of overriding unrelated installed functions.
    reserved={n.name for n in ast.parse(helper).body if isinstance(n,(ast.FunctionDef,ast.ClassDef))}
    if any(isinstance(n,(ast.FunctionDef,ast.ClassDef)) and n.name in reserved for n in ast.parse(s).body):raise ValueError('Existing diagnostic helper name conflict')
    new=s.replace(CONNECTOR_ANCHOR,insertion,1).encode('utf-8');compile(new,'server.py','exec');return new


def connector_probe(path,python=sys.executable):
    messages=[{'jsonrpc':'2.0','id':1,'method':'tools/list'},{'jsonrpc':'2.0','id':2,'method':'tools/call','params':{'name':'get_system_health','arguments':{}}}]
    p=subprocess.run([python,'-B',str(path)],input=''.join(json.dumps(x)+'\n' for x in messages).encode(),capture_output=True,timeout=40)
    if p.returncode or len(p.stdout)>4*1024**2:raise RuntimeError('Read-only connector subprocess probe failed (exit '+str(p.returncode)+')')
    vals={x['id']:x['result'] for x in map(json.loads,p.stdout.splitlines())}
    h=json.loads(vals[2]['content'][0]['text'])
    if vals[2].get('isError') or not isinstance(h.get('barkprint'),dict):raise ValueError('Connector health probe failed')
    return vals[1]['tools'],h


def connector_install(home,helper,probe=connector_probe):
    home=Path(home);root=home/'BarkMonitor-App'/'barkmonitor-plugin';path=root/'server.py'
    old=sr_read(root,'server.py',1024*1024);new=connector_code(old,helper)
    if old==new:return {'state':'unchanged','sha256':hashlib.sha256(old).hexdigest()}
    mode=stat.S_IMODE(path.stat().st_mode)
    fd,name=tempfile.mkstemp(prefix='.shadow-diagnostics-',suffix='.py',dir=root);stage=Path(name)
    try:
        with os.fdopen(fd,'wb') as f:f.write(new);f.flush();os.fsync(f.fileno())
        os.chmod(stage,mode)
        old_tools,old_health=probe(path);new_tools,new_health=probe(stage)
        if old_tools!=new_tools:raise ValueError('Connector tool catalog changed')
        w=new_health['barkprint'].get('v05_shadow',{})
        if w.get('model_sha256')!=SR_MODEL or w.get('run_id')!=new_health['barkprint'].get('run_id') or w.get('pid')!=new_health['barkprint'].get('pid') or not w.get('fresh_running_report'):raise ValueError('Live v0.5 diagnostics did not verify; connector untouched')
        if sr_read(root,'server.py',1024*1024)!=old:raise ValueError('Connector changed during probe')
        backup=root/('server.py.pre-shadow-diagnostics-'+str(time.time_ns()))
        with backup.open('xb') as f:f.write(old);f.flush();os.fsync(f.fileno())
        os.chmod(backup,mode)
        os.replace(stage,path)
        try:
            if sr_read(root,'server.py',1024*1024)!=new:raise RuntimeError('Connector readback mismatch')
            t,h=probe(path)
            if t!=old_tools or h.get('barkprint',{}).get('v05_shadow',{}).get('model_sha256')!=SR_MODEL:raise RuntimeError('Post-install connector probe failed')
        except Exception:
            fd,tmp=tempfile.mkstemp(prefix='.shadow-diagnostics-rollback-',suffix='.py',dir=root)
            with os.fdopen(fd,'wb') as f:f.write(old);f.flush();os.fsync(f.fileno())
            os.chmod(tmp,mode);os.replace(tmp,path)
            if sr_read(root,'server.py',1024*1024)!=old:raise RuntimeError('Connector rollback readback failed')
            raise
        return {'state':'complete','sha256':hashlib.sha256(new).hexdigest(),'previous_sha256':hashlib.sha256(old).hexdigest(),'backup':backup.name,'note':'Local subprocess verified. Existing tunnel not restarted; remote connector visibility must be checked separately.'}
    finally:
        if stage.exists():stage.unlink()


def connector_status(home,helper):
    try:
        raw=sr_read(Path(home)/'BarkMonitor-App'/'barkmonitor-plugin','server.py',1024*1024)
        return {'state':'installed_on_disk' if connector_code(raw,helper)==raw else 'eligible','source_sha256':hashlib.sha256(raw).hexdigest()}
    except (OSError,ValueError,SyntaxError,TypeError) as e:return {'state':'unavailable','error':str(e)[:200]}
