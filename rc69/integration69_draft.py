"""Exact-draft local authorization integration tests, no actual recorder."""
import email.message,importlib.util,pathlib,sys,types,unittest
from unittest.mock import patch
p=pathlib.Path(sys.argv.pop(1));spec=importlib.util.spec_from_file_location('candidate69',p);d=importlib.util.module_from_spec(spec);sys.modules[spec.name]=d;spec.loader.exec_module(d)
class Tests(unittest.TestCase):
    def test_source_proof(self):
        self.assertTrue(d.m67_base_proof(d.__file__));self.assertEqual(d.DASHBOARD_VERSION,'2.2.0-rc69')
    def test_existing_trusted_status_no_write(self):
        h=types.SimpleNamespace(headers=email.message.Message(),server=types.SimpleNamespace(store=types.SimpleNamespace(ai_management=types.SimpleNamespace(home=pathlib.Path('/fixture')))))
        h.headers['Sec-Fetch-Site']='same-origin';data={'state':'failed','failure_code':None,'current_report':None}
        with patch.object(d,'ai_admin',return_value=True),patch.object(d,'m69_local_status',return_value=data) as read,patch.object(d.management_web,'send') as send:
            self.assertTrue(d.ai_get(h,'/api/ai-management/maintenance68/status'));read.assert_called_once_with(pathlib.Path('/fixture'));self.assertEqual(send.call_args.args[-1],data)
    def test_cross_site_and_untrusted_rejected(self):
        h=types.SimpleNamespace(headers=email.message.Message());h.headers['Sec-Fetch-Site']='cross-site'
        with patch.object(d,'ai_admin',return_value=True),patch.object(d,'m69_local_status') as read,patch.object(d.management_web,'send') as send:
            self.assertTrue(d.ai_get(h,'/api/ai-management/maintenance68/status'));read.assert_not_called();self.assertEqual(send.call_args.args[-1],403)
        h.headers.replace_header('Sec-Fetch-Site','same-origin')
        with patch.object(d,'ai_admin',return_value=False),patch.object(d,'m69_local_status') as read,patch.object(d.management_web,'send') as send:
            self.assertTrue(d.ai_get(h,'/api/ai-management/maintenance68/status'));read.assert_not_called();self.assertEqual(send.call_args.args[-1],403)
    def test_root_exact_navigation(self):
        self.assertIn('<a href="/ai-management">AI development</a>',d.HTML)
        self.assertIn('Gen2 evidence preflight',d.AI_CURRENT_MARKUP);self.assertNotIn('id="m68Run"',d.AI_CURRENT_MARKUP)
if __name__=='__main__':unittest.main()
