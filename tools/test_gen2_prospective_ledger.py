import sqlite3
import tempfile
import unittest
from pathlib import Path
from gen2_prospective_ledger import Ledger,ZERO

def h(x):return x*64

class Registry(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory()
        self.path=Path(self.t.name)/"private-ledger.db"
        self.c=sqlite3.connect(self.path)
        self.l=Ledger(self.c);self.head=ZERO
        self.add("boundary",dict(cutoff_us=100,fence_sha=h("a"),clock_sha=h("b"),
                                inventory_sha=h("c"),quarantine_sha=h("d")))
    def tearDown(self):
        self.c.close();self.t.cleanup()
    def add(self,k,p):
        self.head=self.l.append(k,p,self.head)
    def rec(self,sha="1",group="a",start=10,end=20,scope="historical",disposition="eligible"):
        self.add("record",dict(sha=h(sha),group_sha=h(group),feature_sha=h("e"),label_sha=h("f"),
                           start_us=start,end_us=end,scope=scope,disposition=disposition))
    def fit(self):
        self.rec();self.add("fit",dict(sha=h("1")))
    def freeze(self):
        self.add("freeze",dict(artifact_sha=h("0"),recipe_sha=h("a"),
                 membership_sha=self.l.membership_commitment(self.head),frozen_at_us=200))
    def ready(self):
        self.fit();self.freeze()
    def test_normal_transaction(self):
        self.ready()
        self.rec("2","b",201,202,"fresh")
        self.add("reserve",dict(sha=h("2")))
        self.add("evaluate",dict(sha=h("2"),artifact_sha=h("0"),assessment_sha=h("7")))
        a=self.l.aggregate(self.head)
        self.assertEqual((a["fit_records"],a["reserved_records"],a["evaluated_records"]),(1,1,1))
        self.assertEqual(a["conflicting_groups"],0)
        self.assertFalse(a["production_ready"])
        self.assertNotIn(h("2"),str(a))
    def test_stale_head_refuses(self):
        with self.assertRaises(ValueError):
            self.l.append("fit",dict(sha=h("1")),ZERO)
        self.assertEqual(self.l.aggregate(self.head)["events"],1)
    def test_freeze_membership_mismatch(self):
        self.fit()
        with self.assertRaises(ValueError):
            self.add("freeze",dict(artifact_sha=h("0"),recipe_sha=h("a"),membership_sha=h("9"),frozen_at_us=200))
        self.assertFalse(self.l.aggregate(self.head)["candidate_recorded"])
    def test_quarantine_excludes_group(self):
        self.rec()
        self.rec("2","a",30,40,disposition="quarantine")
        with self.assertRaises(ValueError):self.add("fit",dict(sha=h("1")))
    def test_protected_bridge_excludes(self):
        self.rec("1","a",99,101,"bridge","protected")
        with self.assertRaises(ValueError):self.add("fit",dict(sha=h("1")))
    def test_late_hold_invalidates_aggregate(self):
        self.ready()
        self.rec("2","a",30,40,disposition="protected")
        self.assertEqual(self.l.aggregate(self.head)["conflicting_groups"],1)
    def test_fit_frozen(self):
        self.ready()
        self.rec("2","b")
        with self.assertRaises(ValueError):self.add("fit",dict(sha=h("2")))
    def test_pre_freeze_capture_not_prospective(self):
        self.ready()
        self.rec("2","b",110,120,"fresh")
        with self.assertRaises(ValueError):self.add("reserve",dict(sha=h("2")))
    def test_prior_group_not_prospective(self):
        self.ready()
        self.rec("2","a",201,202,"fresh")
        with self.assertRaises(ValueError):self.add("reserve",dict(sha=h("2")))
    def test_duplicate_record_refused(self):
        self.rec()
        with self.assertRaises(ValueError):self.rec()
    def test_late_old_group_link_visible(self):
        self.ready()
        self.rec("2","b",201,202,"fresh");self.add("reserve",dict(sha=h("2")))
        self.rec("3","b",110,120,"fresh")
        self.assertEqual(self.l.aggregate(self.head)["conflicting_groups"],1)
        with self.assertRaises(ValueError):self.add("evaluate",dict(sha=h("2"),artifact_sha=h("0"),assessment_sha=h("7")))
    def test_unlabelled_prospective_can_reserve(self):
        self.ready()
        self.add("record",dict(sha=h("2"),group_sha=h("b"),feature_sha=None,label_sha=None,start_us=201,end_us=202,scope="fresh",disposition="eligible"))
        self.add("reserve",dict(sha=h("2")))
        self.add("evaluate",dict(sha=h("2"),artifact_sha=h("0"),assessment_sha=h("7")))
        self.assertEqual(self.l.aggregate(self.head)["evaluated_records"],1)
    def test_unlabelled_cannot_fit(self):
        self.add("record",dict(sha=h("2"),group_sha=h("b"),feature_sha=h("e"),label_sha=None,start_us=10,end_us=20,scope="historical",disposition="eligible"))
        with self.assertRaises(ValueError):self.add("fit",dict(sha=h("2")))
    def test_wrong_candidate_refused(self):
        self.ready()
        self.rec("2","b",201,202,"fresh");self.add("reserve",dict(sha=h("2")))
        with self.assertRaises(ValueError):self.add("evaluate",dict(sha=h("2"),artifact_sha=h("9"),assessment_sha=h("7")))
    def test_reopen_verified_head(self):
        self.ready()
        self.c.close();self.c=sqlite3.connect(self.path);self.l=Ledger(self.c)
        self.assertEqual(self.l.aggregate(self.head)["fit_records"],1)
    def test_changed_prior_payload_refused(self):
        self.ready()
        self.c.execute("UPDATE gen2_events SET payload='{}' WHERE seq=1");self.c.commit()
        with self.assertRaises(ValueError):self.l.aggregate(self.head)
    def batch_record(self,n,group=None,disposition="eligible",start=10,end=20,scope="historical"):
        return "record", dict(sha=format(n,"064x"),group_sha=format(group if group is not None else n,"064x"),
                              feature_sha=h("e"),label_sha=h("f"),start_us=start,end_us=end,
                              scope=scope,disposition=disposition)
    def test_batch_equivalent_to_single_append(self):
        events=[self.batch_record(1),self.batch_record(2),("fit",dict(sha=format(1,"064x")))]
        second=sqlite3.connect(":memory:")
        try:
            ledger=Ledger(second)
            head=ledger.append("boundary",dict(cutoff_us=100,fence_sha=h("a"),clock_sha=h("b"),
                         inventory_sha=h("c"),quarantine_sha=h("d")),ZERO)
            for k,p in events:head=ledger.append(k,p,head)
            self.head=self.l.append_batch(events,self.head)
            self.assertEqual(self.head,head)
            self.assertEqual(self.l.aggregate(head),ledger.aggregate(head))
        finally:second.close()
    def test_batch_duplicate_rolls_back_everything(self):
        with self.assertRaises(ValueError):
            self.l.append_batch([self.batch_record(1),self.batch_record(2),self.batch_record(1)],self.head)
        self.assertEqual(self.l.aggregate(self.head)["events"],1)
    def test_batch_stale_head_cannot_import(self):
        with self.assertRaises(ValueError):
            self.l.append_batch([self.batch_record(1)],ZERO)
        self.assertEqual(self.l.aggregate(self.head)["records"],0)
    def test_generator_failure_rolls_back(self):
        def events():
            yield self.batch_record(1)
            raise RuntimeError("source interrupted")
        with self.assertRaises(RuntimeError):self.l.append_batch(events(),self.head)
        self.assertEqual(self.l.aggregate(self.head)["records"],0)
    def test_batch_late_group_hold_blocks_fit_and_freeze(self):
        self.head=self.l.append_batch([self.batch_record(1,99),("fit",dict(sha=format(1,"064x"))),
                                       self.batch_record(2,99,"quarantine")],self.head)
        with self.assertRaises(ValueError):self.freeze()
        self.assertEqual(self.l.aggregate(self.head)["conflicting_groups"],1)
    def test_batch_empty_refused(self):
        with self.assertRaises(ValueError):self.l.append_batch([],self.head)
        self.assertEqual(self.l.aggregate(self.head)["events"],1)
    def test_large_import_at_current_inventory_scale(self):
        n=17535
        self.head=self.l.append_batch((self.batch_record(i) for i in range(1,n+1)),self.head)
        self.assertEqual(self.l.aggregate(self.head)["records"],n)
        self.head=self.l.append_batch((("fit",dict(sha=format(i,"064x"))) for i in range(1,1001)),self.head)
        self.freeze()
        self.assertEqual(self.l.aggregate(self.head)["fit_records"],1000)
        self.assertFalse(self.l.aggregate(self.head)["production_ready"])
    def test_wrong_scope_refused(self):
        with self.assertRaises(ValueError):self.rec("1","a",201,202,"historical")

if __name__=="__main__":unittest.main()
