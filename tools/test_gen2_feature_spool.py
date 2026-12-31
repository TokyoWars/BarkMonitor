import os
from pathlib import Path
import tempfile
import unittest
import numpy as np

from gen2_feature_spool import FeatureSpool, fit_staged, stage_batch, ROOT
import test_gen2_research67_fit as fitfixture
from test_gen2_research67_fit import hx
import test_gen2_rc72_feature_ingest as bridgefixture

class Spool(unittest.TestCase):
    def setUp(self):
        self.fixture=fitfixture.Fit();self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.spool=FeatureSpool(self.tmp.name,hx(77),create=True)
        self.addCleanup(self.spool.close)
        self.root=Path(self.tmp.name)/ROOT/hx(77)
        self.selected,_=self.fixture.ledger.representation_plan(self.fixture.head)
    def populate(self):
        for h,d in self.fixture.data.items():self.spool.put(self.selected[h],d)
    def run_fit(self):
        return fit_staged(self.fixture.ledger,self.fixture.head,self.spool,lambda:None,self.fixture.anchor)
    def test_stream_canonical_fit(self):
        self.populate()
        head,model,report=self.run_fit()
        self.assertEqual((report["represented"],report["supervised"]),(4,2))
        self.assertEqual(self.fixture.ledger.aggregate(head)["representation_exposure_records"],4)
        self.assertFalse(report["production_ready"])
    def test_exact_feature_roundtrip(self):
        self.populate()
        key=hx(1);a=self.fixture.data[key];b=self.spool.get(self.selected[key])
        np.testing.assert_array_equal(a["positions"],b["positions"])
        np.testing.assert_array_equal(a["matrix"],b["matrix"])
        self.assertEqual(a["labels"],b["labels"])
        self.assertFalse(b["matrix"].flags.writeable)
    def test_missing_before_reservation(self):
        with self.assertRaisesRegex(ValueError,"incomplete"):self.run_fit()
        self.assertEqual(self.fixture.anchors,[])
    def test_orphan_before_reservation(self):
        self.populate()
        (self.root/(hx(88)+".feature")).write_bytes(b"x")
        os.chmod(self.root/(hx(88)+".feature"),0o600)
        with self.assertRaisesRegex(ValueError,"orphaned"):self.run_fit()
        self.assertEqual(self.fixture.anchors,[])
    def test_tampered_content_consumes_exposure_but_no_fit(self):
        self.populate()
        p=self.root/(hx(1)+".feature")
        b=bytearray(p.read_bytes());b[-1]^=1;p.write_bytes(b)
        with self.assertRaises(ValueError):self.run_fit()
        self.assertEqual(len(self.fixture.anchors),1)
        self.assertEqual(self.fixture.ledger.aggregate(self.fixture.anchors[0])["fit_records"],0)
    def test_no_overwrite(self):
        self.populate()
        with self.assertRaises(FileExistsError):self.spool.put(self.selected[hx(1)],self.fixture.data[hx(1)])
        with self.assertRaises(FileExistsError):FeatureSpool(self.tmp.name,hx(77),create=True)
    def test_symlink_refused(self):
        self.populate()
        p=self.root/(hx(1)+".feature");p.unlink();p.symlink_to(self.root/(hx(2)+".feature"))
        with self.assertRaises(ValueError):self.run_fit()
    def test_mode_refused(self):
        self.populate();os.chmod(self.root/(hx(2)+".feature"),0o644)
        with self.assertRaises(ValueError):self.run_fit()
    def test_protected_refused(self):
        event=dict(self.selected[hx(1)],disposition="protected")
        with self.assertRaises(ValueError):self.spool.put(event,self.fixture.data[hx(1)])
    def test_late_hold_stops_spool_before_fit(self):
        self.populate()
        e=dict(self.selected[hx(1)],sha=hx(100),disposition="protected",feature_sha=None,label_sha=None)
        self.fixture.head=self.fixture.ledger.append("record",e,self.fixture.head)
        with self.assertRaises(ValueError):self.run_fit()
        self.assertEqual(self.fixture.anchors,[])

class Stage(unittest.TestCase):
    def test_exact_rc72_reader_and_batch_to_spool(self):
        import sqlite3
        from gen2_prospective_ledger import Ledger,ZERO
        bridgefixture.TestBridge.setUpClass()
        f=bridgefixture.TestBridge();f.setUp();self.addCleanup(f.doCleanups)
        with tempfile.TemporaryDirectory() as home, FeatureSpool(home,hx(77),create=True) as spool:
            db=sqlite3.connect(":memory:");self.addCleanup(db.close);l=Ledger(db)
            head=l.append("boundary",dict(cutoff_us=200000000,fence_sha=hx(1),clock_sha=hx(2),inventory_sha=hx(3),quarantine_sha=hx(4)),ZERO)
            anchors=[];before=head
            head=stage_batch(f.engine,f.ctx,[f.plan],lambda:None,f.reader,l,head,spool,lambda h:anchors.append(h) or h)
            self.assertEqual(anchors,[before,head])
            selected,_=l.representation_plan(head)
            self.assertEqual(set(selected),{f.h})
            self.assertEqual(spool.get(selected[f.h])["labels"][0][6],"B")
            self.assertEqual(l.aggregate(head)["representation_exposure_records"],0)

    def test_prior_orphan_blocks_next_stage_before_audio(self):
        import sqlite3
        from gen2_prospective_ledger import Ledger,ZERO
        bridgefixture.TestBridge.setUpClass()
        f=bridgefixture.TestBridge();f.setUp();self.addCleanup(f.doCleanups)
        with tempfile.TemporaryDirectory() as home, FeatureSpool(home,hx(77),create=True) as spool:
            db=sqlite3.connect(":memory:");self.addCleanup(db.close);l=Ledger(db)
            head=l.append("boundary",dict(cutoff_us=200000000,fence_sha=hx(1),clock_sha=hx(2),inventory_sha=hx(3),quarantine_sha=hx(4)),ZERO)
            e,data=bridgefixture.prepare_one(f.engine,f.ctx,f.plan,lambda:None,f.reader,committed=True)
            spool.put(e,data)
            with self.assertRaisesRegex(ValueError,"orphaned"):
                stage_batch(f.engine,f.ctx,[f.plan],lambda:None,lambda _:self.fail("unexpected read"),l,head,spool,lambda h:h)
            self.assertEqual(l.aggregate(head)["records"],0)

    def test_initial_anchor_failure_blocks_audio(self):
        import sqlite3
        from gen2_prospective_ledger import Ledger,ZERO
        with tempfile.TemporaryDirectory() as home, FeatureSpool(home,hx(77),create=True) as spool:
            db=sqlite3.connect(":memory:");self.addCleanup(db.close);l=Ledger(db)
            head=l.append("boundary",dict(cutoff_us=200000000,fence_sha=hx(1),clock_sha=hx(2),inventory_sha=hx(3),quarantine_sha=hx(4)),ZERO)
            with self.assertRaisesRegex(ValueError,"input anchor"):
                stage_batch(None,None,[{"sha":hx(9)}],lambda:None,lambda _:self.fail("unexpected read"),l,head,spool,lambda h:"wrong")
            self.assertEqual(spool.inventory()[0],set())

if __name__=="__main__":unittest.main()
