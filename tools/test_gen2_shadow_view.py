import unittest,json
from gen2_shadow_view import build_view
def fixture(epochs=('generation_1','bridge','generation_2'),ok=True):
    a={f'private-{i}':{'epoch':e} for i,e in enumerate(epochs)}
    c={e:epochs.count(e) for e in set(epochs)}
    return a,{'snapshot_checks_pass':ok,'preview':{'catalog_records':len(a),'epoch_counts':c}}
def build(a,r,**kw):return build_view(a,[(1,8),(4,11),(12,14)],6,r,**kw)
class Tests(unittest.TestCase):
    def test_bridge_visibility_and_conservation(self):
        a,r=fixture()
        x=build(a,r,local_interval_proof=True,official_timeline_digest='a'*64)
        self.assertEqual(x['views']['generation_1']['recording_references'],2)
        self.assertEqual(x['views']['generation_2']['recording_references'],2)
        self.assertEqual(x['views']['all_history']['recording_references'],3)
        self.assertEqual(x['views']['all_history']['known_union_us'],12)
        self.assertEqual(x['views']['generation_1']['known_union_us']+x['views']['generation_2']['known_union_us'],12)
    def test_unknown_duration_not_zero(self):
        a,r=fixture(ok=False)
        self.assertIsNone(build(a,r)['views']['generation_2']['known_union_us'])
    def test_uncertified_never_silent(self):
        a,r=fixture(('generation_1','uncertified'))
        x=build(a,r,local_interval_proof=True,official_timeline_digest='a'*64)
        self.assertEqual(x['views']['generation_2']['uncertified_recordings'],1)
        self.assertEqual(x['status'],'blocked_unverified_preview')
    def test_no_self_certification(self):
        a,r=fixture()
        x=build(a,r,official_timeline_digest='a'*64)
        self.assertIsNone(x['views']['all_history']['known_union_us'])
        self.assertEqual(x['effective_default'],'all_history')
        self.assertFalse(x['production_ready'])
    def test_bad_digest(self):
        a,r=fixture()
        self.assertIsNone(build(a,r,local_interval_proof=True,official_timeline_digest='z'*64)['views']['all_history']['known_union_us'])
    def test_wrong_receipt(self):
        a,r=fixture();r['preview']['catalog_records']=10
        with self.assertRaises(ValueError):build(a,r)
    def test_no_private_keys_in_return(self):
        a,r=fixture();self.assertNotIn('private-',json.dumps(build(a,r)))
    def test_unrecognized_scope(self):
        a,r=fixture(('unknown',))
        with self.assertRaises(ValueError):build(a,r)
if __name__=='__main__':unittest.main()
