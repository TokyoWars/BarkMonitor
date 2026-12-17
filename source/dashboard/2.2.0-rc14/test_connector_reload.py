import json,os,plistlib,subprocess,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import sys,time,re
from test_audio_control import sha

def sr_read(root,rel,limit):return (root/rel).read_bytes()
def connector_status(home,helper):return {'state':'installed_on_disk'}
def connector_probe(path):return [],{'barkprint':{'v05_shadow':{'fresh_running_report':True}}}
exec(compile(Path(__file__).with_name('connector_reload.py').read_bytes(),'connector_reload.py','exec'))
class ReloadTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.home=Path(self.temp.name);self.key=self.home/'BarkMonitor-App/tunnel-service/keychain-tunnel';self.exe=self.home/'BarkMonitor-App/tunnel-client-source/bin/tunnel-client';self.plist=self.home/'Library/LaunchAgents'/(TUNNEL_LABEL+'.plist');self.plist.parent.mkdir(parents=True)
        for p in (self.key,self.exe):p.parent.mkdir(parents=True,exist_ok=True);p.touch();p.chmod(0o700)
        self.data={'Label':TUNNEL_LABEL,'ProgramArguments':[str(self.key),'run',str(self.exe)],'KeepAlive':True};self.plist.write_bytes(plistlib.dumps(self.data));self.calls=[];self.pid=100
    def cmd(self,*a):
        self.calls.append(a)
        if a[0]==str(self.key):return subprocess.CompletedProcess(a,0,'','')
        if a[1]=='kickstart':self.pid=101
        return subprocess.CompletedProcess(a,0,'pid = '+str(self.pid),'')
    def run_reload(self,**kwargs):
        with patch.object(sys,'platform','darwin'),patch.object(os,'getuid',return_value=501):return tunnel_reload(self.home,'test',command=self.cmd,**kwargs)
    def test_exact_service(self):
        self.assertEqual(self.run_reload()['state'],'complete');self.assertIn(('/bin/launchctl','kickstart','-k','gui/501/'+TUNNEL_LABEL),self.calls);self.assertEqual(self.plist.read_bytes(),plistlib.dumps(self.data))
    def test_unknown_agent(self):
        self.data['ProgramArguments'][1]='other';self.plist.write_bytes(plistlib.dumps(self.data))
        with self.assertRaises(ValueError):self.run_reload()
        self.assertEqual(self.calls,[])
    def test_unhealthy_local_adapter(self):
        with self.assertRaises(ValueError):self.run_reload(probe=lambda p:([],{}))
        self.assertEqual(self.calls,[])
if __name__=='__main__':unittest.main()
