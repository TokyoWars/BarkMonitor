import unittest,json
from gen2_clock_bounds import classify,aggregate
def envelope(sl,sh,el,eh,**kw):
    return dict(start_low_us=sl,start_high_us=sh,end_low_us=el,end_high_us=eh,
                source_verified=True,identity_verified=True,**kw)
class TestClock(unittest.TestCase):
    def test_certified_broad_historical_bound(self):
        self.assertEqual(classify(envelope(0,100,150,200),200),'generation_1')
    def test_new_at_boundary(self):
        self.assertEqual(classify(envelope(200,210,220,230),200),'generation_2')
    def test_definite_bridge(self):
        self.assertEqual(classify(envelope(190,199,201,220),200),'bridge')
    def test_uncertain_clock_at_boundary(self):
        self.assertEqual(classify(envelope(190,210,220,230),200),'uncertified')
        self.assertEqual(classify(envelope(100,110,190,210),200),'uncertified')
    def test_bad_or_unverified_inputs(self):
        for r in (None,envelope(20,10,30,40),envelope(0,10,20,15),envelope(0,10,0,10),envelope(0,10,20,30)):
            if isinstance(r,dict) and r.get('end_high_us')==30:r['source_verified']=False
            self.assertEqual(classify(r,25),'uncertified')
    def test_no_private_fields_or_certification(self):
        r=aggregate([envelope(1,2,3,4,private_id='secret')],5)
        self.assertEqual(r['epoch_counts']['generation_1'],1)
        self.assertFalse(r['cutover_authorized']);self.assertNotIn('secret',json.dumps(r))
    def test_bad_cutoff(self):
        with self.assertRaises(ValueError):aggregate([],False)
if __name__=='__main__':unittest.main()
