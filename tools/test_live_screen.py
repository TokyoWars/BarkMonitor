"""Pure arithmetic, source contract and synthetic exact writer regression.
No real audio, private recording, microphone, API or Mac operations.
"""
import hashlib, importlib.util, json, os, tempfile, unittest
from pathlib import Path
import numpy as np
from live_screen import *

RUN1="20260101T000000Z-1234abcd"
RUN2="20260102T000000Z-1234abcd"
E=1767225600*RATE

def b(end_seconds, labels=None, *, epoch=RUN1, segment=0, anchor=E, u=0, env=None):
    end=end_seconds*RATE
    if labels is None:labels=["target_dog"]*8
    wins=tuple(Window(end-BLOCK-HOP+i*HOP,end-BLOCK-HOP+i*HOP+WINDOW,l,.8 if l!="unsure" else None)
               for i,l in enumerate(labels))
    return Block(epoch,segment,end,end+anchor,wins,True,True,u,env)

def stamp(frame):
    return dt.datetime.fromtimestamp(frame/RATE,dt.timezone.utc).isoformat()

class Core(unittest.TestCase):
    def test_window_union_overlap_and_hourly_sum(self):
        v=LiveAccumulator(target_mode=True)
        v.ingest(b(4));v.ingest(b(6))
        q=v.snapshot(E+6*RATE,source_fresh=True)
        self.assertEqual(q["target_positive_frames"],4*RATE+HOP)
        self.assertEqual(q["target_positive_frames"],sum(q["target_hourly_positive_frames"]))
        self.assertEqual(q["target_longest_candidate_span_frames"],q["target_positive_frames"])
        self.assertFalse(q["target_30min_candidate"]);self.assertFalse(q["target_60min_candidate"])
        self.assertEqual(len(q["target_hourly_positive_frames"]),24)
        self.assertFalse(q["legal_or_evidence_certified"])
    def test_no_count_quiet_environment_or_unsure(self):
        v=LiveAccumulator(target_mode=True)
        v.ingest(b(4,["quiet","other_dog","aircraft","rooster","wind","unsure","machinery","vehicles"]))
        q=v.snapshot(E+4*RATE,source_fresh=True)
        self.assertEqual(q["target_positive_frames"],0)
        self.assertEqual(q["latest_class"],"unsure")
        self.assertIsNone(q["confidence"])
    def test_class_timestamp_and_three_distinct_latency_measures(self):
        v=LiveAccumulator(target_mode=True)
        v.ingest(b(4,["birds"],env=(1000000000,1200000000,1250000000)))
        q=v.snapshot(E+5*RATE,source_fresh=True,now_monotonic_ns=1300000000)
        self.assertEqual(q["capture_to_classification_ms"],200)
        self.assertEqual(q["classification_to_observation_ms"],50)
        self.assertEqual(q["observation_to_snapshot_ms"],50)
        self.assertEqual(q["measured_timestamp_age_frames"],RATE)
        self.assertEqual(q["latest_class_end_frame"],E+4*RATE-BLOCK-HOP+WINDOW)
        self.assertEqual(q["latest_class"],"birds")
        self.assertEqual(q["confidence"],.8)
    def test_stale_status_no_zero_or_class(self):
        v=LiveAccumulator(target_mode=True);v.ingest(b(4))
        for now,fresh in ((E+15*RATE,True),(E+4*RATE,False)):
            q=v.snapshot(now,source_fresh=fresh)
            self.assertNotEqual(q["status"],"current")
            self.assertIsNone(q["target_positive_frames"])
            self.assertIsNone(q["latest_class_end_frame"])
            self.assertIsNone(q["latest_class"])
    def test_no_observation_is_unavailable(self):
        q=LiveAccumulator().snapshot(E,source_fresh=True)
        self.assertEqual(q["status"],"unavailable");self.assertIsNone(q["observed_any_bark_candidate_frames"])
    def test_duplicate_latest_is_idempotent(self):
        v=LiveAccumulator(target_mode=True);x=b(4)
        self.assertTrue(v.ingest(x));self.assertFalse(v.ingest(x))
        self.assertEqual(v.snapshot(E+4*RATE,source_fresh=True)["target_positive_frames"],BLOCK+HOP)
    def test_conflicting_duplicate_invalidates(self):
        v=LiveAccumulator(target_mode=True);v.ingest(b(4))
        with self.assertRaises(ValueError):v.ingest(b(4,["other_dog"]))
        self.assertEqual(v.snapshot(E+4*RATE,source_fresh=True)["status"],"unavailable")
    def test_late_row_invalidates(self):
        v=LiveAccumulator(target_mode=True);v.ingest(b(4));v.ingest(b(6))
        with self.assertRaises(ValueError):v.ingest(b(4))
        self.assertIsNone(v.snapshot(E+6*RATE,source_fresh=True)["target_positive_frames"])
    def test_unobserved_gap_does_not_bridge(self):
        v=LiveAccumulator(target_mode=True);v.ingest(b(4));v.ingest(b(8))
        q=v.snapshot(E+8*RATE,source_fresh=True)
        self.assertEqual(q["target_longest_candidate_span_frames"],BLOCK+HOP)
        self.assertEqual(q["missing_events"],1)
        self.assertTrue(q["unobserved_or_unverified_frames"]>DAY-5*RATE)
    def test_30_second_gap_inclusive_exclusive(self):
        a=[(0,RATE),(31*RATE,32*RATE)]
        self.assertEqual(longest_screen(a,[(0,32*RATE)]),32*RATE)
        self.assertEqual(longest_screen(a,[(0,RATE),(31*RATE,32*RATE)]),RATE)
        p=[(0,RATE),(31*RATE+1,32*RATE+1)]
        self.assertEqual(longest_screen(p,[(0,33*RATE)]),RATE)
    def test_30min_span_threshold_and_60min_not_span(self):
        v=LiveAccumulator(target_mode=True)
        for end in range(4,1804,2):v.ingest(b(end))
        q=v.snapshot(E+1802*RATE,source_fresh=True)
        self.assertTrue(q["target_30min_candidate"]);self.assertFalse(q["target_60min_candidate"])
        self.assertLessEqual(q["target_longest_candidate_span_frames"],1802*RATE)
    def test_60min_union_threshold(self):
        v=LiveAccumulator(target_mode=True)
        for end in range(4,3604,2):v.ingest(b(end))
        q=v.snapshot(E+3602*RATE,source_fresh=True)
        self.assertTrue(q["target_60min_candidate"])
        self.assertEqual(sum(q["target_hourly_positive_frames"]),q["target_positive_frames"])
        self.assertEqual(q["target_positive_frames"],3600*RATE+HOP)
    def test_rolling_cutoff_nominal_not_calendar_midnight(self):
        v=LiveAccumulator(target_mode=True)
        v.ingest(b(4));v.ingest(b(86402,["quiet"]))
        q=v.snapshot(E+86402*RATE,source_fresh=True)
        self.assertEqual(q["target_positive_frames"],2*RATE)
        self.assertEqual(q["target_hourly_positive_frames"][0],2*RATE)
        self.assertEqual(sum(q["target_hourly_positive_frames"][1:]),0)
    def test_utc_uncertainty_shrinks_boundary_lower_bound(self):
        v=LiveAccumulator(target_mode=True)
        v.ingest(b(4,u=RATE//2));v.ingest(b(86402,["quiet"],u=RATE//2))
        q=v.snapshot(E+86402*RATE,source_fresh=True)
        self.assertEqual(q["target_positive_frames"],2*RATE)
        self.assertEqual(q["target_positive_lower_bound_frames"],int(1.5*RATE))
    def test_unverified_clock_target_rejected(self):
        v=LiveAccumulator(target_mode=True);x=b(4)
        with self.assertRaises(ValueError):v.ingest(Block(x.source_epoch,x.segment,x.block_end,x.epoch_end,x.windows,True,False))
    def test_unverified_restart_reset_breaks_candidate_span(self):
        v=LiveAccumulator(target_mode=True);v.ingest(b(4))
        v.ingest(b(4,epoch=RUN2,anchor=E+3*RATE))
        q=v.snapshot(E+7*RATE,source_fresh=True)
        self.assertEqual(q["target_longest_candidate_span_frames"],BLOCK+HOP)
        self.assertEqual(q["target_positive_frames"],2*(BLOCK+HOP))
        self.assertEqual(q["missing_events"],1)
    def test_clock_discontinuity_overlap_invalidates(self):
        v=LiveAccumulator(target_mode=True);v.ingest(b(4))
        with self.assertRaises(ValueError):v.ingest(b(4,segment=1,anchor=E+RATE))
        self.assertEqual(v.snapshot(E+5*RATE,source_fresh=True)["status"],"unavailable")
    def test_same_segment_anchor_drift(self):
        v=LiveAccumulator(target_mode=True);v.ingest(b(4))
        with self.assertRaises(ValueError):v.ingest(b(6,anchor=E+2))
    def test_backward_display_clock_invalidates(self):
        v=LiveAccumulator(target_mode=True);v.ingest(b(4))
        v.snapshot(E+5*RATE,source_fresh=True)
        self.assertEqual(v.snapshot(E+4*RATE,source_fresh=True)["status"],"unavailable")
    def test_incomplete_class_schema_rejected(self):
        v=LiveAccumulator(target_mode=True)
        with self.assertRaises(ValueError):v.ingest(b(4,["bark"]))
    def test_nonfinite_confidence_rejected(self):
        v=LiveAccumulator(target_mode=True);x=b(4)
        with self.assertRaises(ValueError):v.ingest(Block(x.source_epoch,x.segment,x.block_end,x.epoch_end,
                     (Window(x.windows[0].start,x.windows[0].end,"target_dog",float("nan")),),True,True,0))

class Cursor(unittest.TestCase):
    def test_partial_lines_only_emitted_complete(self):
        c=AppendCursor(("dev",1))
        self.assertEqual(c.feed(("dev",1),0,5,b"abc"),[])
        self.assertEqual(c.feed(("dev",1),3,5,b"\nd"),[b"abc"])
        self.assertEqual(c.feed(("dev",1),5,6,b"\n"),[b"d"])
    def test_replacement_gap_truncation_or_overlong_fail_closed(self):
        for identity,offset,size,data in ((2,1,2,b"\n"),(1,2,2,b""),(1,1,0,b""),(1,1,MAX_LINE+2,b"a"*(MAX_LINE+1))):
            c=AppendCursor(1);c.feed(1,0,1,b"a")
            with self.assertRaises(ValueError):c.feed(identity,offset,size,data)
            with self.assertRaises(ValueError):c.feed(1,1,2,b"\n")

class ExactSource(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path=Path(os.environ["BARKMONITOR_RECORDER_SOURCE"])
        cls.source=path.read_bytes()
        if hashlib.sha256(cls.source).hexdigest()!=RECORDER_SHA:raise ValueError("exact source")
        spec=importlib.util.spec_from_file_location("source_fixture",path)
        cls.recorder=importlib.util.module_from_spec(spec);spec.loader.exec_module(cls.recorder)
        cls.tmp=tempfile.TemporaryDirectory()
        run=Path(cls.tmp.name)/"runs"/RUN1;run.mkdir(parents=True)
        archive=cls.recorder.ShadowAudio(run,free=lambda:40*1024**3)
        pcm=np.zeros(4*RATE,dtype=np.int16)
        cls.rows=[cls.recorder.candidate_result(pcm,0,4*RATE,E/RATE,None,archive,scorer=lambda *a:[(int(1.75*RATE),.4),(2*RATE,.5)]),
                  cls.recorder.candidate_result(pcm,0,6*RATE,E/RATE,None,archive,scorer=lambda *a:[])]
    @classmethod
    def tearDownClass(cls):cls.tmp.cleanup()
    def pair(self):
        base=dict(run_id=RUN1,pid=123,script_sha256=RECORDER_SHA,capture_sha256=HELPER_SHA,
                  version="0.5-dev1-independent",status="running",mic_rms_dbfs=-40,
                  updated_utc=stamp(E+6*RATE),last_packet_utc=stamp(E+6*RATE))
        worker=dict(run_id=RUN1,pid=123,state="running",errors=0,dropped_blocks=0,
                    updated_utc=stamp(E+6*RATE),last_scored_utc=stamp(E+6*RATE))
        for x in (base,worker):x.update(mode="v05_independent_live",model_sha256=MODEL_SHA,reference_sha256=REF_SHA,
                                       v04_evaluated=False,suppression=False,identity_validated=False)
        return base,worker
    def test_exact_current_writer_any_bark_only_and_no_confidence(self):
        a=V05Adapter(self.source,*self.pair());v=LiveAccumulator()
        c=AppendCursor(1)
        raw=b"".join(json.dumps(r).encode()+b"\n" for r in self.rows)
        for start,end in ((0,15),(15,len(raw))):
            for line in c.feed(1,start,len(raw),raw[start:end]):v.ingest(a.decode(line))
        q=v.snapshot(E+6*RATE,source_fresh=a.source_fresh(E+6*RATE))
        self.assertEqual(q["status"],"current")
        self.assertEqual(q["observed_any_bark_candidate_frames"],3*HOP)
        self.assertFalse(q["target_class_available"])
        self.assertIsNone(q["target_positive_frames"])
        self.assertIsNone(q["target_60min_candidate"])
        self.assertEqual(q["latest_class"],"unsure")
        self.assertEqual(q["latest_class_end_frame"],E+6*RATE)
        self.assertIsNone(q["capture_to_classification_ms"])
        self.assertIsNone(q["confidence"])
        self.assertEqual(q["score_support_frames"],3*HOP)
        self.assertNotIn(RUN1,json.dumps(q));self.assertNotIn("audio",json.dumps(q))
    def test_bad_source_or_provenance_rejected(self):
        with self.assertRaises(ValueError):V05Adapter(b"not exact",*self.pair())
        r,w=self.pair();w["model_sha256"]="a"*64
        with self.assertRaises(ValueError):V05Adapter(self.source,r,w)
    def test_malformed_row_rejected(self):
        a=V05Adapter(self.source,*self.pair())
        with self.assertRaises(ValueError):a.decode(b'{"schema":1,"schema":1}')
        x=json.loads(json.dumps(self.rows[0]));x["windows"][0]["epoch_approx"]+=2
        with self.assertRaises(ValueError):a.decode(json.dumps(x).encode())
    def test_mic_level_existing_status_not_waveform(self):
        a=V05Adapter(self.source,*self.pair())
        q=a.mic_level_snapshot(E+6*RATE,actual_local_attested=True)
        self.assertEqual(q["rms_dbfs"],-40);self.assertIsNone(q["waveform"]);self.assertFalse(q["live_listening_available"])
        self.assertIsNone(a.mic_level_snapshot(E+6*RATE)["rms_dbfs"])
        self.assertIsNone(a.mic_level_snapshot(E+20*RATE,actual_local_attested=True)["rms_dbfs"])
    def test_snapshot_health_does_not_claim_precise_time(self):
        a=V05Adapter(self.source,*self.pair())
        self.assertFalse(a.source_fresh(E+20*RATE));self.assertFalse(a.source_fresh(E+5*RATE))
        v=LiveAccumulator()
        v.ingest(a.decode(json.dumps(self.rows[0]).encode()))
        r=v.snapshot(E+5*RATE,source_fresh=True)
        self.assertEqual(r["timestamp_basis"],"receipt_derived_approximate")
        self.assertIsNone(r["clock_uncertainty_frames"])

if __name__=="__main__":unittest.main()
