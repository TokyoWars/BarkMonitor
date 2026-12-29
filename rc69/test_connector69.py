import hashlib
import unittest
from pathlib import Path
from connector69 import compose, START

BASE=b'''from pathlib import Path
EMPTY={}
STATUS='existing private constant'
def prior(): return {'legacy_aggregate':3}
def sr_read(root,name,limit): raise FileNotFoundError()
TOOLS={'get_training_progress':('unchanged description',EMPTY,prior),'get_system_health':('other',EMPTY,lambda:{})}
# END RC67 fixed reconciliation readback
'''
SRC=(Path(__file__).parent/'status69.py').read_text()

def pin(b): return hashlib.sha256(b).hexdigest()
class ConnectorTests(unittest.TestCase):
    def test_status_available_before_audit_and_catalog_unchanged(self):
        new=compose(BASE,expected_base_sha256=pin(BASE),status_source=SRC)
        self.assertTrue(new.startswith(BASE));scope={};exec(compile(new,'fixture.py','exec'),scope)
        self.assertEqual(set(scope['TOOLS']),{'get_training_progress','get_system_health'});self.assertEqual(scope['STATUS'],'existing private constant')
        self.assertEqual(scope['TOOLS']['get_training_progress'][:2],('unchanged description',{}))
        out=scope['TOOLS']['get_training_progress'][2]();self.assertEqual(out['legacy_aggregate'],3);self.assertEqual(out['gen2_preflight']['state'],'not_started')
    def test_existing_rc68_readback_not_duplicate_key(self):
        b=BASE+b"\n# BEGIN RC68 fixed Gen2 readback\n# END RC68 fixed Gen2 readback\n"
        new=compose(b,expected_base_sha256=pin(b),status_source=SRC);self.assertTrue(new.startswith(b))
    def test_wrong_base_cannot_compose(self):
        with self.assertRaises(ValueError):compose(BASE,expected_base_sha256='0'*64,status_source=SRC)
    def test_duplicate_extension_rejected(self):
        b=BASE+START.encode()
        with self.assertRaises(ValueError):compose(b,expected_base_sha256=pin(b),status_source=SRC)
if __name__=='__main__':unittest.main()
