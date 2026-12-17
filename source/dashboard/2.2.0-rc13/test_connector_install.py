import json, tempfile, unittest
from pathlib import Path
import shadow_review as sr
import connector_install as ci

# Adapter helpers have the same source in dashboard and connector.
ci.sr_read=sr.sr_read;ci.SR_MODEL=sr.SR_MODEL
HELPER=Path(__file__).with_name('shadow_review.py').read_text().split('\ndef sr_reserved(')[0]
BASE="import json\nfrom pathlib import Path\nTOOLS={'get_system_health':('Health',None,None)}\nEMPTY={}\n"+ci.CONNECTOR_ANCHOR+ci.CONNECTOR_BIND+'\n'
class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.home=Path(self.tmp.name);self.root=self.home/'BarkMonitor-App'/'barkmonitor-plugin';self.root.mkdir(parents=True);self.path=self.root/'server.py';self.path.write_text(BASE);self.calls=[]
    def tearDown(self):self.tmp.cleanup()
    def probe(self,p):
        self.calls.append(p);shadow=ci.CONNECTOR_MARKER in p.read_text();h={'run_id':'r','pid':1}
        if shadow:h['v05_shadow']={'model_sha256':sr.SR_MODEL,'run_id':'r','pid':1,'fresh_running_report':True}
        return [{'name':'get_system_health'}],{'barkprint':h}
    def test_candidate_on_actual_archive(self):
        old=Path(__file__).with_name('server220.py').read_bytes();new=ci.connector_code(old,HELPER);self.assertNotEqual(old,new);self.assertEqual(ci.connector_code(new,HELPER),new);compile(new,'server.py','exec')
    def test_install_preserve_catalog_backup(self):
        r=ci.connector_install(self.home,HELPER,self.probe);self.assertEqual(r['state'],'complete');self.assertEqual((self.root/r['backup']).read_text(),BASE);self.assertEqual(ci.connector_status(self.home,HELPER)['state'],'installed_on_disk');self.assertEqual(ci.connector_install(self.home,HELPER,self.probe)['state'],'unchanged')
    def test_unknown_source_no_change(self):
        self.path.write_text('print(1)\n');self.assertRaises(ValueError,ci.connector_install,self.home,HELPER,self.probe);self.assertEqual(self.path.read_text(),'print(1)\n')
    def test_catalog_mismatch(self):
        def probe(p):
            t,h=self.probe(p);return t+([{'name':'unknown'}] if p!=self.path else []),h
        self.assertRaises(ValueError,ci.connector_install,self.home,HELPER,probe);self.assertEqual(self.path.read_text(),BASE)
    def test_post_install_rollback(self):
        def probe(p):
            t,h=self.probe(p)
            if len(self.calls)==3:raise RuntimeError('post-install probe failed')
            return t,h
        self.assertRaises(RuntimeError,ci.connector_install,self.home,HELPER,probe);self.assertEqual(self.path.read_text(),BASE);self.assertEqual(len(list(self.root.glob('*.pre-shadow-diagnostics-*'))),1)
if __name__=='__main__':unittest.main(verbosity=2)
