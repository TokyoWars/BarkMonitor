"""Exact candidate integration tests; no real recorder or private files."""
import email.message, importlib.util, io, pathlib, sys, tempfile, types, unittest
from unittest.mock import patch
p=pathlib.Path(sys.argv.pop(1))
spec=importlib.util.spec_from_file_location('candidate68',p)
d=importlib.util.module_from_spec(spec);sys.modules[spec.name]=d;spec.loader.exec_module(d)
class Tests(unittest.TestCase):
    def test_source(self):
        self.assertTrue(d.m67_base_proof(d.__file__))
        self.assertEqual(d.DASHBOARD_VERSION,'2.2.0-rc68')
    def test_connector_extension_idempotent(self):
        old=('def get_system_health():\n    pass\n'+d.CONNECTOR_MARKER+d.SR_CONNECTOR_HELPER+'\n# END v0.5 aggregate diagnostic adapter (RC13)\n'+d.RC18_COMBINED+'\n'+d.RC18_READBACK+d.RC20_READBACK_APPEND+d.RC21_READBACK_APPEND+d.RC22_READBACK_APPEND+d.RC23_READBACK_APPEND+d.RC24_READBACK_APPEND+d.RC25_READBACK_APPEND+d.RC29_READBACK_APPEND).encode()
        if d.CONNECTOR_BIND.encode() not in old:old+=('\n'+d.CONNECTOR_BIND+'\n').encode()
        old=d.m67_connector_code(old);new=d.m68_connector_code(old)
        self.assertEqual(d.m68_connector_code(new),new)
        self.assertEqual(d.m67_connector_code(new),new)
        a=new.index(b'\n# BEGIN RC68 fixed Gen2 readback');b=new.index(b'# END RC68 fixed Gen2 readback\n',a)+len(b'# END RC68 fixed Gen2 readback\n')
        self.assertEqual(new[:a]+new[b:],old)
        with self.assertRaises(ValueError):d.m68_connector_code(b'pass\n')
    def test_connector_rollback(self):
        with tempfile.TemporaryDirectory() as td:
            home=pathlib.Path(td);root=home/'BarkMonitor-App'/'barkmonitor-plugin';root.mkdir(parents=True);path=root/'server.py';old=b'old\n';new=b'new\n';path.write_bytes(old);report={};manager=types.SimpleNamespace(home=home)
            health={'replay43_probe':'rc43','barkprint':{'v05_shadow':{'fresh_running_report':True}}};tools=[{'name':'get_training_progress'}]
            def probe(p):
                if p==path and p.read_bytes()==new:raise ValueError('simulated failure')
                return tools,health,{'latest_successful_report':report}
            with patch.object(d,'sr_read',lambda root,name,limit:(root/name).read_bytes()),patch.object(d,'m68_connector_code',return_value=new),patch.object(d,'connector_verify_readback'):
                with self.assertRaises(ValueError):d.m68_install(manager,report,probe)
            self.assertEqual(path.read_bytes(),old)
            self.assertEqual([p.read_bytes() for p in root.glob('server.py.pre-maintenance68-*')],[old])
            self.assertFalse(list(root.glob('.maintenance68-*')))
    def test_fixed_local_authorization(self):
        h=types.SimpleNamespace(headers=email.message.Message(),server=types.SimpleNamespace(management_token='token',management_host='localhost:8080',store=types.SimpleNamespace(ai_management=object())),connection=types.SimpleNamespace(settimeout=lambda x:None),rfile=io.BytesIO(b'{}'))
        for k,v in {'Origin':'http://localhost:8080','Sec-Fetch-Site':'same-origin','X-BarkMonitor-Management-Token':'token','Content-Type':'application/json','Content-Length':'2'}.items():h.headers[k]=v
        with patch.object(d,'ai_admin',return_value=True),patch.object(d,'m68_start') as start,patch.object(d.management_web,'send') as send:
            self.assertTrue(d.ai_post(h,'/api/ai-management/maintenance68/run'));start.assert_called_once_with(h.server.store.ai_management);self.assertEqual(send.call_args.args[-1],202)
            start.reset_mock();h.headers.replace_header('Origin','https://untrusted.example');d.ai_post(h,'/api/ai-management/maintenance68/run');start.assert_not_called();self.assertEqual(send.call_args.args[-1],403)
            h.headers.replace_header('Origin','http://localhost:8080');h.rfile=io.BytesIO(b'[]');d.ai_post(h,'/api/ai-management/maintenance68/run');start.assert_not_called();self.assertEqual(send.call_args.args[-1],409)
if __name__=='__main__':unittest.main()
