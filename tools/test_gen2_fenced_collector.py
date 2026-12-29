import hashlib,json,unittest
from types import SimpleNamespace
from gen2_fenced_collector import collect

RAW=b'synthetic-private-audio'
H=hashlib.sha256(RAW).hexdigest()
def context(keys=('private-1',), bad=False, missing=False):
    cat={k:dict(sha256=H,start=1.,end=2.,source='original') for k in keys}
    snap={k:[] for k in ('whole','active','quick','legacy','windows','incidents','imports')}
    snap['missing_imports']={'private-batch':'unreadable'} if missing else {}
    return dict(catalog=cat,snapshot=snap,pool={},direct={k:[] for k in keys},
                inventory=SimpleNamespace(verified=lambda x: b'bad' if bad else RAW))
def run(a,b):
    it=iter([a,b]); adapter=SimpleNamespace(audit=lambda *args: ({},next(it)))
    return collect(adapter,None,None,None,lambda:None,5_000_000)
class Tests(unittest.TestCase):
    def test_matching_raw_not_certified(self):
        r=run(context(),context())
        self.assertEqual(r['observed_catalog']['raw_hash_verified_stable'],1)
        self.assertFalse(r['snapshot_checks_pass'])
        self.assertFalse(r['cutover_authorized'])
        self.assertNotIn('private-1',json.dumps(r));self.assertNotIn(H,json.dumps(r))
    def test_wrong_hash(self):
        r=run(context(bad=True),context())
        self.assertEqual(r['observed_catalog']['raw_hash_failed_first'],1)
    def test_live_catalog_change(self):
        r=run(context(),context(('private-1','private-2')))
        self.assertEqual(r['observed_catalog']['added'],1)
        self.assertIn('inventory_changed',r['blockers'])
    def test_missing_import(self):
        r=run(context(missing=True),context(missing=True))
        self.assertIn('missing_or_unverified_historical_imports',r['blockers'])
    def test_guard_failure(self):
        with self.assertRaises(RuntimeError):
            collect(None,None,None,None,lambda: (_ for _ in ()).throw(RuntimeError()),1)
if __name__=='__main__':unittest.main()
