import copy
import json
import unittest
from gen2_preflight import preview, REQUIRED_STORES


def snapshot():
    return dict(fence_verified=True, fence_sha256='a'*64, inventory_complete=True,
                clock_mapping_verified=True, protection_complete=True,
                stores={k: {'status':'verified', 'sha256':'b'*64} for k in REQUIRED_STORES},
                records=[dict(id='private-original', start_us=1, end_us=10,
                              sha256='c'*64, closed=True, raw_sha_verified=True,
                              clock_verified=True)], protected_ids=[], previously_exposed_hashes=[])


class TestPreview(unittest.TestCase):
    def test_matching_fenced_read_only_not_release(self):
        a=snapshot(); result=preview(a,copy.deepcopy(a),20)
        self.assertTrue(result['snapshot_checks_pass'])
        for key in ('cutover_authorized','production_ready','training_membership_verified','independent_cohort_verified'):
            self.assertFalse(result[key])
        self.assertNotIn('private-original',json.dumps(result))
        self.assertNotIn('c'*64,json.dumps(result))

    def test_missing_store_and_revision(self):
        a=snapshot(); b=copy.deepcopy(a); del b['stores']['windows']
        r=preview(a,b,20); self.assertFalse(r['snapshot_checks_pass'])
        self.assertIn('missing_or_unverified_windows',r['blockers'])
        self.assertIn('store_revision_changed',r['blockers'])

    def test_clock_and_hash_unverified(self):
        a=snapshot(); a['clock_mapping_verified']=False; a['records'][0]['raw_sha_verified']=False
        r=preview(a,a,20); self.assertFalse(r['snapshot_checks_pass'])
        self.assertEqual(r['preview']['uncertified_records'],1)
        self.assertIn('capture_clock_mapping_unverified',r['blockers'])

    def test_fence_protection_and_inventory_changed(self):
        a=snapshot(); b=copy.deepcopy(a); b['fence_sha256']='d'*64; b['protected_ids']=['private-original']; b['records'][0]['end_us']=11
        r=preview(a,b,20); self.assertFalse(r['snapshot_checks_pass'])
        for key in ('fence_missing_or_changed','inventory_changed','changed_or_missing_protected_ids'):
            self.assertIn(key,r['blockers'])

    def test_open_span_and_missing_hash(self):
        a=snapshot(); a['records'][0]['closed']=False
        r=preview(a,a,5); self.assertIn('uncertified_catalog_records',r['blockers'])

    def test_unknown_protection_inventory(self):
        a=snapshot(); a['protection_complete']=False
        self.assertIn('holdout_or_exposure_inventory_unverified',preview(a,a,20)['blockers'])

    def test_duplicate_fails_closed(self):
        a=snapshot(); a['records'].append(dict(a['records'][0]))
        with self.assertRaises(ValueError):preview(a,a,20)

    def test_no_inventory_not_a_pass(self):
        a=snapshot(); del a['records']
        self.assertIn('missing_or_empty_inventory',preview(a,a,20)['blockers'])


if __name__=='__main__':unittest.main()
