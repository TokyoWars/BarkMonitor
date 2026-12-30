import unittest
from gen2_clock_anchor import *
class ClockAnchorTests(unittest.TestCase):
    def setUp(self):
        self.s=dict(run_id='fixture',start_frame=0,end_frame=1000,start_low_us=1_000_000,start_high_us=1_000_010,end_low_us=2_000_000,end_high_us=2_000_010,sample_rate=1000,rate_error_ppm=0,anchor_source_verified=True,continuity_verified=True,rate_bound_verified=True)
        self.r=dict(run_id='fixture',start_frame=100,end_frame=200,source_verified=True,identity_verified=True)
    def check(self,cut=1_500_000,segments=None):return classify_record(self.r,[self.s] if segments is None else segments,cut)
    def test_exact_envelope(self):
        b=recording_bounds(self.r,[self.s]);self.assertEqual((b['start_low_us'],b['start_high_us'],b['end_low_us'],b['end_high_us']),(1100000,1100010,1200000,1200010))
    def test_old(self):self.assertEqual(self.check(),'generation_1')
    def test_new(self):self.assertEqual(self.check(1_100_000),'generation_2')
    def test_bridge(self):self.assertEqual(self.check(1_150_000),'bridge')
    def test_ambiguous(self):self.assertEqual(self.check(1_100_005),'uncertified')
    def test_unverified_provenance(self):
        for k in ('anchor_source_verified','continuity_verified','rate_bound_verified'):
            self.s[k]=False;self.assertEqual(self.check(),'uncertified');self.s[k]=True
    def test_unverified_identity(self):
        self.r['identity_verified']=False;self.assertEqual(self.check(),'uncertified')
    def test_inconsistent_anchors(self):
        self.s['end_low_us']=3_000_000;self.s['end_high_us']=3_000_010;self.assertEqual(self.check(),'uncertified')
    def test_crossing_discontinuity(self):
        right=dict(self.s,start_frame=150,start_low_us=5_000_000,start_high_us=5_000_010)
        self.s['end_frame']=150
        self.assertEqual(self.check(1_150_000,[self.s,right]),'uncertified')
    def test_overlapping_segments(self):
        self.assertEqual(self.check(1_500_000,[self.s,dict(self.s,start_frame=150)]),'uncertified')
    def test_rate_uncertainty_widens(self):
        self.s['rate_error_ppm']=1000
        b=recording_bounds(self.r,[self.s]);self.assertLess(b['start_low_us'],1100000);self.assertGreater(b['start_high_us'],1100010)
    def test_wrong_run(self):
        self.r['run_id']='other';self.assertEqual(self.check(),'uncertified')
