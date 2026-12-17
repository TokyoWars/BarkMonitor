# RC14: locally approved reload of the existing dedicated diagnostics tunnel only.
import os, plistlib, re, subprocess, sys, time
from pathlib import Path

TUNNEL_LABEL='local.barkmonitor.tunnel.permanent'


def tunnel_reload(home,helper,command=None,probe=connector_probe):
    if sys.platform!='darwin' or os.getuid()==0:raise ValueError('Logged-in Mac required')
    home=Path(home);app=home/'BarkMonitor-App';root=app/'barkmonitor-plugin';path=root/'server.py'
    if connector_status(home,helper).get('state')!='installed_on_disk':raise ValueError('Verified diagnostics adapter not installed')
    _,health=probe(path)
    if not health.get('barkprint',{}).get('v05_shadow',{}).get('fresh_running_report'):raise ValueError('Local shadow diagnostics not verified')
    p=plistlib.loads(sr_read(home/'Library'/'LaunchAgents',TUNNEL_LABEL+'.plist',128*1024));key=app/'tunnel-service'/'keychain-tunnel';exe=app/'tunnel-client-source'/'bin'/'tunnel-client'
    if p.get('Label')!=TUNNEL_LABEL or p.get('Program') is not None or p.get('ProgramArguments')!=[str(key),'run',str(exe)] or p.get('KeepAlive') is not True:raise ValueError('Unexpected tunnel LaunchAgent; no reload attempted')
    if any(x.is_symlink() or not x.is_file() or not os.access(x,os.X_OK) for x in (key,exe)):raise ValueError('Unexpected tunnel executable')
    run=command or (lambda *a:subprocess.run(list(a),capture_output=True,text=True,timeout=25))
    # Check Keychain access without reading or printing the credential.
    if run(str(key),'check').returncode:raise ValueError('Keychain access not verified; no reload attempted')
    target=f'gui/{os.getuid()}/{TUNNEL_LABEL}'
    def pid():
        r=run('/bin/launchctl','print',target);m=re.search(r'(?m)^\s*pid = (\d+)\s*$',r.stdout)
        return int(m[1]) if r.returncode==0 and m else None
    old=pid()
    if old is None:raise ValueError('Dedicated tunnel not verified running; no reload attempted')
    result=run('/bin/launchctl','kickstart','-k',target)
    deadline=time.monotonic()+40
    while time.monotonic()<deadline:
        new=pid()
        if new is not None and new!=old:return {'state':'complete','note':'Dedicated diagnostic tunnel process reloaded; remote connection must be verified separately. Recorders unchanged.'}
        time.sleep(1)
    # No repeated kills or configuration changes. KeepAlive may recover the service.
    if pid() is None:run('/bin/launchctl','kickstart',target)
    raise RuntimeError('Tunnel reload not verified (exit '+str(result.returncode)+'); recording engines untouched')
