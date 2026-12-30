"""Synthetic adjacent boundary regression with exact recorder clip writer."""
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
import numpy as np

import gen2_recorder_closed_run as c
from gen2_rollover_boundary import observe_adjacent_boundary

OLD="20260101T000000Z-1234abcd"
NEW="20260102T000000Z-5678abcd"


def _jsonlines(items):
    return b"".join(json.dumps(x).encode()+b"\n" for x in items)


class Boundary(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source_path = Path(os.environ["BARKMONITOR_RECORDER_SOURCE"])
        cls.source = source_path.read_bytes()
        if hashlib.sha256(cls.source).hexdigest()!=c.RECORDER_SHA:
            raise ValueError("source fixture pin mismatch")
        spec=importlib.util.spec_from_file_location("synthetic_boundary_source", source_path)
        cls.recorder=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.recorder)
        cls.temp=tempfile.TemporaryDirectory()
        root=Path(cls.temp.name)
        # Single arbitrary synthetic waveform, six seconds. The old candidate
        # contains first four seconds, next candidate contains last four.
        rng=np.random.default_rng(714)
        pcm=rng.integers(-32768,32768,6*c.RATE,dtype=np.int16)
        cls.fixtures={}
        for run,p,end in ((OLD,pcm[:4*c.RATE],300*c.RATE),
                          (NEW,pcm[2*c.RATE:],302*c.RATE)):
            r=root/"runs"/run
            r.mkdir(parents=True)
            archive=cls.recorder.ShadowAudio(r,free=lambda:40*1024**3)
            row=cls.recorder.candidate_result(p,3,end,1767225600.,None,archive,
                                               scorer=lambda *a:[(80,.6)])
            cls.fixtures[run]=(row,(r/row["audio"]["path"]).read_bytes())
    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()
    def setUp(self):
        self.meta={}
        self.read_count={}
        for run in (OLD,NEW):
            row,data=copy.deepcopy(type(self).fixtures[run])
            r=dict(run_id=run,script_sha256=c.RECORDER_SHA,capture_sha256=c.HELPER_SHA,
                model_sha256=c.MODEL_SHA,mode=c.MODE,status="completed",pid=123,
                suppression=False,v04_evaluated=False,audit_audio_missing=0,
                audit_pending=0,audit_errors=0,candidate_audio_missing_windows=0,
                scored_blocks=1,audit_files=0,segment=3,capture_frames=300*c.RATE,
                pending_unscored_frames=1000,clock_discontinuities=0,
                sample_discontinuities=0,invalid_sample_timestamps=0,discarded_frames=0,
                candidate_audio_files=1,strong_windows=1)
            s=dict(run_id=run,model_sha256=c.MODEL_SHA,mode=c.MODE,state="completed",
                pid=123,suppression=False,v04_evaluated=False,dropped_blocks=0,
                errors=0,pending_blocks=0,audit_pending=0,audit_errors=0,
                audit_audio_missing=0,shadow_audio_missing=0,v05_candidate_audio_missing_windows=0,
                scored_blocks=1,audit_files=0,submitted_blocks=1,audit_submitted=0,
                shadow_audio_saved=1,v05_strong_windows=1)
            coverage=[dict(type="heartbeat",status="running",segment=3,capture_frames=0,
                       scored_blocks=0,dropped_blocks=0,audit_files=0,counts={}),
                       dict(type="rollover",segment=3,capture_frames=300*c.RATE,
                       carried_pending_frames=1000,context_preserved=True),
                       dict(type="heartbeat",status="completed",segment=3,
                       capture_frames=300*c.RATE,scored_blocks=1,audit_files=0,
                       dropped_blocks=0,counts={})]
            self.meta[run]=dict(report=r,shadow=s,rows=[row],coverage=coverage,
                                files={row["audio"]["path"]:data})
    def read(self,run,name,limit):
        self.read_count[(run,name)]=self.read_count.get((run,name),0)+1
        m=self.meta[run]
        tbl={"report.json":json.dumps(m["report"]).encode(),
             "v05-shadow-status.json":json.dumps(m["shadow"]).encode(),
             "coverage.jsonl":_jsonlines(m["coverage"]),
             "v05-standalone-blocks.jsonl":_jsonlines(m["rows"]),
             "audits.jsonl":b"","candidates.jsonl":b""}
        data=tbl[name] if name in tbl else m["files"][name]
        self.assertLessEqual(len(data),limit)
        return data
    def observe(self, following=None, previous=None, guard=lambda:None, source=None):
        return observe_adjacent_boundary(self.source if source is None else source,OLD,NEW,
            previous or (lambda n,l:self.read(OLD,n,l)),
            following or (lambda n,l:self.read(NEW,n,l)),guard)
    def fails(self,phase,**kw):
        r=self.observe(**kw)
        self.assertFalse(r["boundary_observation_pass"])
        self.assertEqual(r["blockers"],{phase:1})
        self.assertFalse(r["pending_pcm_content_verified"])
        self.assertFalse(r["production_ready"])
    def test_exact_source_adjacent_shared_pcm(self):
        r=self.observe()
        self.assertTrue(r["boundary_observation_pass"])
        self.assertEqual(r["counts"]["shared_pcm_frames_matched"],2*c.RATE)
        self.assertEqual(r["counts"]["previous_pending_frames_reported"],1000)
        self.assertFalse(r["independently_verified_run_adjacency"])
        self.assertFalse(r["pending_pcm_content_verified"])
        self.assertFalse(r["cross_run_open_span_verified"])
        self.assertFalse(r["clock_mapping_verified"])
        self.assertFalse(r["inventory_fence_verified"])
        self.assertFalse(r["production_ready"])
        self.assertFalse(r["training_membership_verified"])
        out=json.dumps(r)
        self.assertNotIn(OLD,out)
        self.assertNotIn(NEW,out)
        for run in self.meta:
            self.assertNotIn(self.meta[run]["rows"][0]["audio"]["path"],out)
            self.assertNotIn(self.meta[run]["rows"][0]["audio"]["sha256"],out)
        for run in self.meta:
            self.assertEqual(self.read_count[(run,next(iter(self.meta[run]["files"])))],2)
    def test_same_run_refused(self):
        got=observe_adjacent_boundary(self.source,OLD,OLD,None,None,lambda:None)
        self.assertEqual(got["blockers"],{"source_or_pair_unverified":1})
    def test_unpinned_source_refused(self):
        self.fails("closed_pair_metadata_unverified",source=self.source+b"\n")
    def test_pending_inconsistent_refused(self):
        self.meta[OLD]["coverage"][1]["carried_pending_frames"]=0
        self.fails("closed_pair_metadata_unverified")
    def test_active_following_refused(self):
        self.meta[NEW]["report"]["status"]="running"
        self.fails("closed_pair_metadata_unverified")
    def test_pid_difference_refused(self):
        self.meta[NEW]["report"]["pid"]=444
        self.fails("rollover_receipt_inconsistent")
    def test_following_start_not_zero_refused(self):
        self.meta[NEW]["coverage"][0]["capture_frames"]=2
        self.fails("rollover_receipt_inconsistent")
    def test_initial_segment_changed_refused(self):
        self.meta[NEW]["coverage"][0]["segment"]=2
        self.fails("rollover_receipt_inconsistent")
    def test_boundary_frame_gap_refused(self):
        row=self.meta[NEW]["rows"][0]
        row["block_end_frame"]+=c.BLOCK
        row["audio"]["path"]=row["audio"]["path"].replace(str(302*c.RATE),str(304*c.RATE))
        self.fails("boundary_segment_or_frame_gap")
    def test_boundary_segment_reset(self):
        row=self.meta[NEW]["rows"][0]
        row["segment"]=4
        row["audio"]["path"]=row["audio"]["path"].replace("shadow-3-","shadow-4-")
        self.fails("boundary_segment_or_frame_gap")
    def test_false_derived_clock_rejected(self):
        import datetime as dt
        row=self.meta[NEW]["rows"][0]
        val=dt.datetime.fromisoformat(row["block_end_utc"])+dt.timedelta(seconds=1)
        row["block_end_utc"]=val.isoformat()
        row["audio"]["start"]+=1
        row["audio"]["end"]+=1
        self.fails("derived_clock_receipt_inconsistent")
    def test_absent_boundary_audio_not_assumed(self):
        row=self.meta[NEW]["rows"][0]
        row.pop("audio")
        row["windows"]=[]
        row["v05_strong_windows"]=0
        self.meta[NEW]["report"].update(candidate_audio_files=0,strong_windows=0)
        self.meta[NEW]["shadow"].update(shadow_audio_saved=0,v05_strong_windows=0)
        self.fails("boundary_raw_link_missing")
    def test_raw_mismatch_refused(self):
        item=self.meta[NEW]
        path=next(iter(item["files"]))
        item["files"][path]+=(b"x")
        self.fails("boundary_raw_unverified")
    def test_exact_valid_but_mismatched_shared_pcm(self):
        m=self.meta[NEW]
        path=next(iter(m["files"]))
        raw=bytearray(m["files"][path]); raw[44]^=1
        m["files"][path]=bytes(raw)
        m["rows"][0]["audio"]["sha256"]=hashlib.sha256(raw).hexdigest()
        self.fails("shared_pcm_mismatch")
    def test_metadata_mutation_during_boundary_sweep(self):
        def read(name,limit):
            v=self.read(NEW,name,limit)
            return v+b" " if name=="report.json" and self.read_count[(NEW,name)]==2 else v
        self.fails("pair_metadata_changed_or_unreadable",following=read)
    def test_second_pcm_mutation(self):
        def read(name,limit):
            v=self.read(NEW,name,limit)
            return v+b" " if name in self.meta[NEW]["files"] and self.read_count[(NEW,name)]==2 else v
        self.fails("boundary_raw_changed_or_unverified",following=read)
    def test_guard_prevents_any_access(self):
        def guard():raise PermissionError("synthetic refused")
        self.fails("source_or_pair_unverified",guard=guard)
        self.assertFalse(self.read_count)


if __name__=="__main__":unittest.main()
