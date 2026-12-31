import ast
import hashlib
import io
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import types
import unittest
import wave
import numpy as np

from gen2_rc72_feature_ingest import FeatureEngine,prepare_one,context_commitment,digest,DASHBOARD_SHA
from gen2_prospective_ledger import Ledger, ZERO
from gen2_shadow_batch import prepare_batch
from gen2_context_plan import plan_for_hash
from gen2_local_collector import collect_batch, collect_anchored_batch
from gen2_candidate_bounds import candidate_from_anchor
from gen2_clock_triage import triage

SRC=Path(os.environ.get("GEN2_RC72_SOURCE","dashboard72.py")).read_bytes()

def fixture_reader(root):
    # Real RC72 file verifier and bounded reader, no dashboard initialization.
    tree=ast.parse(SRC)
    names={"v_safe","v_read"}
    funcs=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in names]
    cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=="DogValidation")
    verify=next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name=="verified")
    env=dict(Path=Path,re=re,hashlib=hashlib,io=io,wave=wave)
    keys={"V_ORIG","V_LIVE","V_MAX_WAV","SR_AUDIO_ID","SR_AUDIO_BYTES"}
    constants=[n for n in tree.body if isinstance(n,ast.Assign)
               and any(isinstance(t,ast.Name) and t.id in keys for t in n.targets)]
    exec(compile(ast.Module(body=constants+funcs+[verify],type_ignores=[]),"RC72 verifier","exec"),env)
    return lambda record: env["verified"](types.SimpleNamespace(root=root,live=root),record)

def pcm():
    # Deterministic noise fixture, not real bark or model validation.
    raw=io.BytesIO()
    with wave.open(raw,"wb") as w:
        w.setparams((1,2,48000,0,"NONE","not compressed"))
        w.writeframes(np.random.default_rng(5).integers(-2000,2000,192000,dtype=np.int16).astype("<i2").tobytes())
    return raw.getvalue()

class TestBridge(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine=FeatureEngine(SRC)

    def setUp(self):
        self.t=tempfile.TemporaryDirectory()
        self.addCleanup(self.t.cleanup)
        root=Path(self.t.name)
        self.raw=pcm(); self.h=hashlib.sha256(self.raw).hexdigest()
        self.g="a"*64
        self.ident="11111111-1111-1111-1111-111111111111/bark-22222222-2222-2222-2222-222222222222.wav"
        p=root/self.ident;p.parent.mkdir();p.write_bytes(self.raw)
        self.reader=fixture_reader(root)
        self.ctx=dict(catalog={self.ident:dict(id=self.ident,sha256=self.h,start=10,end=14,source="original")},
            groups={self.ident:self.g},protected=set(),direct={self.ident:[]},extra={},
            rows=[dict(source="legacy",key="fixture",id=self.ident,sha=self.h,group=self.g,
                scope="whole",label="B",a=None,b=None,disposition=None,record={})],
            snapshot={"fixture":1},pool={"fixture":2})
        tree=ast.parse(SRC)
        adapter=next(n.value.value for n in tree.body if isinstance(n,ast.Assign)
            and any(isinstance(t,ast.Name) and t.id=="M67_ADAPTER_SOURCE" for t in n.targets))
        fn=next(n for n in ast.parse(adapter).body if isinstance(n,ast.FunctionDef) and n.name=="resolve")
        env={"RATE":48000}
        exec(compile(ast.Module(body=[fn],type_ignores=[]),"RC72 adapter","exec"),env)
        env["resolve"](self.ctx["rows"],self.ctx["catalog"],self.ctx["groups"],self.ctx["protected"],200)
        self.assertEqual(self.ctx["rows"][0]["disposition"],"awaiting_verified_features")
        self.plan=dict(sha=self.h,group_sha=self.g,record_ids=[self.ident],start_us=10000000,
            end_us=14000000,cutoff_us=200000000,snapshot_sha=digest(self.ctx["snapshot"]),
            pool_sha=digest(self.ctx["pool"]),context_sha=context_commitment(self.ctx),disposition="eligible")
    def prepare(self,reader=None,guard=lambda:None):
        return prepare_one(self.engine,self.ctx,self.plan,guard,reader or self.reader)
    def test_real_source_wav_to_ledger(self):
        ev,(pos,x,labels)=self.prepare()
        self.assertGreater(len(pos),0);self.assertEqual(x.shape,(len(pos),64))
        self.assertFalse(x.flags.writeable);self.assertEqual(labels[0][6],"B")
        self.assertEqual(ev,self.prepare()[0])
        conn=sqlite3.connect(":memory:")
        l=Ledger(conn)
        head=l.append("boundary",dict(cutoff_us=200000000,fence_sha="b"*64,clock_sha="c"*64,
                         inventory_sha="d"*64,quarantine_sha="e"*64),ZERO)
        head=l.append("record",ev,head)
        self.assertEqual(l.aggregate(head)["fit_records"],0)
        conn.close()
    def test_source_tamper(self):
        with self.assertRaises(ValueError):FeatureEngine(SRC+b"\n")
    def test_protected_never_reads(self):
        self.ctx["protected"].add(self.g);self.plan["context_sha"]=context_commitment(self.ctx)
        with self.assertRaises(ValueError):self.prepare(lambda _:self.fail("held read"))
    def test_changed_alias_inventory(self):
        self.plan["record_ids"].append("unknown")
        with self.assertRaises(ValueError):self.prepare(lambda _:self.fail("unverified alias read"))
    def test_changed_raw(self):
        with self.assertRaises(ValueError):self.prepare(lambda _:self.raw+b"x")
    def test_label_outside_pcm(self):
        self.ctx["rows"][0]["b"]+=1;self.plan["context_sha"]=context_commitment(self.ctx)
        with self.assertRaises(ValueError):self.prepare()
    def test_uncertain_boundary(self):
        self.plan["cutoff_us"]=12000000
        with self.assertRaises(ValueError):self.prepare(lambda _:self.fail("crossing span read"))
    def test_unlabelled_no_fit_commitment(self):
        self.ctx["rows"].clear();self.plan["context_sha"]=context_commitment(self.ctx)
        self.assertIsNone(self.prepare()[0]["label_sha"])
    def test_drift(self):
        self.ctx["snapshot"]["fixture"]=3
        with self.assertRaises(ValueError):self.prepare(lambda _:self.fail("changed revision read"))

    def test_batch_commits_record_without_claiming_training(self):
        db=sqlite3.connect(":memory:"); self.addCleanup(db.close)
        ledger=Ledger(db)
        head=ledger.append("boundary",dict(cutoff_us=200000000,fence_sha="b"*64,
            clock_sha="c"*64,inventory_sha="d"*64,quarantine_sha="e"*64),ZERO)
        head,features=prepare_batch(self.engine,self.ctx,[self.plan],lambda:None,
                                    self.reader,ledger,head)
        self.assertEqual(len(features),1)
        self.assertEqual(ledger.aggregate(head)["records"],1)
        self.assertEqual(ledger.aggregate(head)["fit_records"],0)

    def test_batch_duplicate_rolls_back_all_records(self):
        db=sqlite3.connect(":memory:"); self.addCleanup(db.close)
        ledger=Ledger(db)
        head=ledger.append("boundary",dict(cutoff_us=200000000,fence_sha="b"*64,
            clock_sha="c"*64,inventory_sha="d"*64,quarantine_sha="e"*64),ZERO)
        with self.assertRaises(ValueError):
            prepare_batch(self.engine,self.ctx,[self.plan,self.plan],lambda:None,
                          self.reader,ledger,head)
        self.assertEqual(ledger.aggregate(head)["records"],0)

    def test_reconciled_context_produces_bridge_plan(self):
        plan=plan_for_hash(self.ctx,self.h,start_us=10000000,end_us=14000000,
                           cutoff_us=200000000)
        self.assertEqual(plan,self.plan)
        ev,_=prepare_one(self.engine,self.ctx,plan,lambda:None,self.reader)
        self.assertEqual(ev["sha"],self.h)

    def test_context_plan_rejects_holds_and_cutoff_crossing(self):
        self.ctx["protected"].add(self.g)
        with self.assertRaises(ValueError):
            plan_for_hash(self.ctx,self.h,start_us=10000000,end_us=14000000,
                          cutoff_us=200000000)
        self.ctx["protected"].clear()
        with self.assertRaises(ValueError):
            plan_for_hash(self.ctx,self.h,start_us=10000000,end_us=14000000,
                          cutoff_us=12000000)

    def test_collector_wires_catalog_audio_and_ledger(self):
        db=sqlite3.connect(":memory:");self.addCleanup(db.close)
        ledger=Ledger(db)
        boundary=dict(cutoff_us=200000000,fence_sha="b"*64,clock_sha="c"*64,
                      inventory_sha="d"*64,quarantine_sha="e"*64)
        head=ledger.append("boundary",boundary,ZERO)
        head,features=collect_batch(context=self.ctx,
            candidates=[dict(sha=self.h,start_us=10000000,end_us=14000000)],
            boundary=boundary,ledger=ledger,expected_head=head,engine=self.engine,
            guard=lambda:None,read_verified=self.reader)
        self.assertEqual(len(features),1)
        self.assertEqual(ledger.aggregate(head)["records"],1)
        self.assertFalse(ledger.aggregate(head)["production_ready"])

    def test_collector_rejects_wrong_boundary_before_reading_audio(self):
        db=sqlite3.connect(":memory:");self.addCleanup(db.close)
        ledger=Ledger(db)
        boundary=dict(cutoff_us=200000000,fence_sha="b"*64,clock_sha="c"*64,
                      inventory_sha="d"*64,quarantine_sha="e"*64)
        head=ledger.append("boundary",boundary,ZERO)
        with self.assertRaises(ValueError):
            collect_batch(context=self.ctx,
                candidates=[dict(sha=self.h,start_us=10000000,end_us=14000000)],
                boundary={**boundary,"cutoff_us":300000000},ledger=ledger,
                expected_head=head,engine=self.engine,guard=lambda:None,
                read_verified=lambda _:self.fail("audio read on boundary mismatch"))
        self.assertEqual(ledger.aggregate(head)["records"],0)

    def test_verified_anchor_feeds_collector_candidate(self):
        record=dict(sha=self.h,source_verified=True,identity_verified=True,
                    run_id="fixture",start_frame=0,end_frame=192000)
        anchor=dict(run_id="fixture",start_frame=0,end_frame=192000,
                    start_low_us=10000000,start_high_us=10000000,
                    end_low_us=14000000,end_high_us=14000000,sample_rate=48000,
                    rate_error_ppm=0,anchor_source_verified=True,
                    continuity_verified=True,rate_bound_verified=True)
        candidate=candidate_from_anchor(record,[anchor],200000000)
        self.assertEqual(candidate,dict(sha=self.h,start_us=10000000,end_us=14000000))
        anchor["continuity_verified"]=False
        with self.assertRaises(ValueError):
            candidate_from_anchor(record,[anchor],200000000)

    def test_triage_excludes_unverified_recordings(self):
        record=dict(sha=self.h,source_verified=True,identity_verified=True,
                    run_id="fixture",start_frame=0,end_frame=192000)
        unknown={**record,"sha":"f"*64,"run_id":"no-anchor"}
        anchor=dict(run_id="fixture",start_frame=0,end_frame=192000,
                    start_low_us=10000000,start_high_us=10000000,
                    end_low_us=14000000,end_high_us=14000000,sample_rate=48000,
                    rate_error_ppm=0,anchor_source_verified=True,
                    continuity_verified=True,rate_bound_verified=True)
        candidates,quarantine,summary=triage([record,unknown],[anchor],200000000)
        self.assertEqual([x["sha"] for x in candidates],[self.h])
        self.assertEqual(quarantine,["f"*64])
        self.assertEqual(summary["clock_unverified_or_crossing"],1)
        self.assertFalse(summary["clock_mapping_verified"])

    def test_anchored_collector_fails_before_read_on_uncertain_record(self):
        db=sqlite3.connect(":memory:");self.addCleanup(db.close)
        ledger=Ledger(db)
        boundary=dict(cutoff_us=200000000,fence_sha="b"*64,clock_sha="c"*64,
                      inventory_sha="d"*64,quarantine_sha="e"*64)
        head=ledger.append("boundary",boundary,ZERO)
        record=dict(sha=self.h,source_verified=True,identity_verified=True,
                    run_id="unknown",start_frame=0,end_frame=192000)
        with self.assertRaises(ValueError):
            collect_anchored_batch(context=self.ctx,records=[record],segments=[],
                boundary=boundary,ledger=ledger,expected_head=head,engine=self.engine,
                guard=lambda:None,read_verified=lambda _:self.fail("unexpected audio read"))
        self.assertEqual(ledger.aggregate(head)["records"],0)

    def test_anchored_collector_accepts_fixture_and_keeps_uncertified(self):
        db=sqlite3.connect(":memory:");self.addCleanup(db.close)
        ledger=Ledger(db)
        boundary=dict(cutoff_us=200000000,fence_sha="b"*64,clock_sha="c"*64,
                      inventory_sha="d"*64,quarantine_sha="e"*64)
        head=ledger.append("boundary",boundary,ZERO)
        record=dict(sha=self.h,source_verified=True,identity_verified=True,
                    run_id="fixture",start_frame=0,end_frame=192000)
        anchor=dict(run_id="fixture",start_frame=0,end_frame=192000,
                    start_low_us=10000000,start_high_us=10000000,
                    end_low_us=14000000,end_high_us=14000000,sample_rate=48000,
                    rate_error_ppm=0,anchor_source_verified=True,
                    continuity_verified=True,rate_bound_verified=True)
        head,features,summary=collect_anchored_batch(context=self.ctx,
            records=[record],segments=[anchor],boundary=boundary,ledger=ledger,
            expected_head=head,engine=self.engine,guard=lambda:None,read_verified=self.reader)
        self.assertEqual(ledger.aggregate(head)["records"],1)
        self.assertEqual(len(features),1)
        self.assertFalse(summary["production_ready"])

if __name__=="__main__":unittest.main()
