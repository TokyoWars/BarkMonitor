"""Synthetic generation split/holdout reference tests, no live or private data."""
import unittest
import gen2_partition as g

U=1_000_000
def rec(k,a,b,h,closed=True):return {'id':k,'start_us':a*U,'end_us':b*U,'sha256':h*64,'closed':closed}

class GenerationTests(unittest.TestCase):
    def test_half_open_epoch_and_bridge(self):
        a,s=g.partition([rec('a',0,100,'a'),rec('bridge',99,101,'b'),rec('new',100,101,'c')],100*U)
        self.assertEqual(s['epoch_counts'],{'generation_1':1,'bridge':1,'generation_2':1})
        self.assertEqual(a['new']['prospective'],'historically_connected');self.assertFalse(s['independent_cohort_verified'])
    def test_alias_across_time_and_chain(self):
        a,s=g.partition([rec('old',0,1,'a'),rec('alias',1000,1001,'a'),rec('near',1110,1111,'b'),rec('near2',1220,1221,'c'),rec('fresh',1500,1501,'d')],500*U)
        self.assertEqual(a['alias']['prospective'],'historically_connected');self.assertEqual(a['near2']['prospective'],'historically_connected');self.assertEqual(a['fresh']['prospective'],'unassigned_requires_frozen_cohort')
        self.assertFalse(s['production_ready']);self.assertEqual(s['catalog_records'],5)
    def test_old_exposure_does_not_become_independent(self):
        a,_=g.partition([rec('new',500,501,'a')],100*U,previously_exposed_hashes={'a'*64})
        self.assertEqual(a['new']['prospective'],'historically_connected')
    def test_protection_transmits(self):
        a,_=g.partition([rec('first',500,501,'a'),rec('next',610,611,'b')],100*U,protected_ids={'first'})
        self.assertEqual(a['next']['prospective'],'protected_component')
    def test_unknown_blocks_candidate_not_capture(self):
        a,s=g.partition([rec('open',200,201,'a',False),rec('new',500,501,'b')],100*U)
        self.assertEqual(a['open']['epoch'],'uncertified');self.assertEqual(a['new']['epoch'],'generation_2');self.assertEqual(a['new']['prospective'],'blocked_uncertified_catalog');self.assertEqual(s['uncertified_records'],1)
    def test_duplicate_and_missing_protection_refuse(self):
        x=rec('same',500,501,'a')
        with self.assertRaises(ValueError):g.partition([x,x],100*U)
        with self.assertRaises(ValueError):g.partition([x],100*U,protected_ids={'missing'})
    def test_span_conservation_and_rolling_continuity(self):
        r=g.union_split([(0,120*U),(100*U,200*U),(200*U,250*U),(400*U,450*U)],150*U)
        self.assertEqual(r['unsplit'],[(0,250*U),(400*U,450*U)])
        self.assertEqual(r['generation_1'],[(0,150*U)]);self.assertEqual(r['generation_2'],[(150*U,250*U),(400*U,450*U)])
        self.assertEqual(r['total_us'],300*U);self.assertEqual(r['generation_1_us']+r['generation_2_us'],r['total_us'])
    def test_bad_span_refused(self):
        with self.assertRaises(ValueError):g.union_split([(1,1)],1)
        with self.assertRaises(ValueError):g.epoch(0,1,-1)

if __name__=='__main__':unittest.main()
