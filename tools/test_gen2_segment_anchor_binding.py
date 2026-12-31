"""Conservative source-only anchor binding for reset-relative frame coordinates."""
import unittest
from gen2_clock_anchor import recording_bounds
from gen2_candidate_bounds import candidate_from_anchor
from gen2_clock_triage import triage
SHA="a"*64
def record(**kwargs):
    return dict(dict(sha=SHA,source_verified=True,identity_verified=True,run_id="run",
                     segment=1,start_frame=0,end_frame=48000),**kwargs)
def anchor(segment=1,utc=10_000_000,**kwargs):
    return dict(dict(run_id="run",segment=segment,start_frame=0,end_frame=48000,
                start_low_us=utc,start_high_us=utc,end_low_us=utc+1_000_000,
                end_high_us=utc+1_000_000,sample_rate=48000,rate_error_ppm=0,
                anchor_source_verified=True,continuity_verified=True,rate_bound_verified=True),**kwargs)
class Binding(unittest.TestCase):
    def test_same_run_different_reset_cannot_match(self):
        self.assertFalse(recording_bounds(record(),[anchor(0)])["source_verified"])
    def test_two_segments_use_only_correct_anchor(self):
        got=recording_bounds(record(),[anchor(0,1_000_000),anchor(1,10_000_000)])
        self.assertEqual((got["start_low_us"],got["end_high_us"]),(10_000_000,11_000_000))
    def test_missing_record_segment_rejected(self):
        x=record();del x["segment"]
        self.assertFalse(recording_bounds(x,[anchor()])["source_verified"])
    def test_missing_anchor_segment_rejected_even_with_match(self):
        x=anchor(0);del x["segment"]
        self.assertFalse(recording_bounds(record(),[x,anchor()])["source_verified"])
    def test_wrong_or_boolean_segment_rejected(self):
        for i in (-1,True,1.0,2):
            self.assertFalse(recording_bounds(record(segment=i),[anchor()])["source_verified"])
    def test_overlap_same_segment_still_rejected(self):
        self.assertFalse(recording_bounds(record(),[anchor(),anchor(1,10_000_000)])["source_verified"])
    def test_crossing_segment_interval_not_invented(self):
        self.assertFalse(recording_bounds(record(end_frame=96000),[anchor(1),anchor(2,11_000_000)])["source_verified"])
    def test_triage_quarantines_wrong_segment(self):
        c,q,s=triage([record()],[anchor(0)],20_000_000)
        self.assertEqual(c,[]);self.assertEqual(q,[SHA]);self.assertFalse(s["clock_mapping_verified"])
    def test_candidate_correct_bound_still_uncertified_input(self):
        c=candidate_from_anchor(record(),[anchor(0),anchor(1)],20_000_000)
        self.assertEqual(c,dict(sha=SHA,start_us=10_000_000,end_us=11_000_000))
if __name__=="__main__":unittest.main()
