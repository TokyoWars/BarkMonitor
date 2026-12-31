import sqlite3
import unittest
import numpy as np
from gen2_prospective_ledger import Ledger,ZERO,digest
from gen2_research67_fit import fit_any_bark,sha,checked

def hx(n):return format(n,"064x")

class Fit(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:");self.addCleanup(self.db.close)
        self.ledger=Ledger(self.db)
        self.head=self.ledger.append("boundary",dict(cutoff_us=10000000,fence_sha=hx(1),clock_sha=hx(2),inventory_sha=hx(3),quarantine_sha=hx(4)),ZERO)
        self.data={}
        self.add(1,11,"B")
        self.add(2,12,"N")
        self.add(3,13,None)
        self.add(4,14,"aircraft")
        self.add(5,15,None,"protected")
        self.anchors=[]
    def add(self,i,g,cls,disposition="eligible"):
        n=48000; p=np.array([0,24000],dtype="<i8")
        f=np.random.default_rng(i).normal(size=(2,64)).astype("<f4")
        labels=[] if cls is None else [["fixture",str(i),"fixture",hx(i),hx(g),"whole",cls,0,n,"awaiting_verified_features"]]
        event=dict(sha=hx(i),group_sha=hx(g),feature_sha=digest([hx(99),hx(i),n,len(p),sha(p.tobytes()),sha(f.tobytes())]),label_sha=digest(labels) if labels else None,scope="historical",start_us=i*1000000,end_us=i*1000000+1000000,disposition=disposition)
        self.head=self.ledger.append("record",event,self.head)
        if disposition=="eligible":self.data[hx(i)]=dict(frame_count=n,positions=p,matrix=f,labels=labels,recipe_sha=hx(99))
    def anchor(self,h):
        self.anchors.append(h)
        return h
    def run_fit(self,items=None,anchor=None):
        return fit_any_bark(self.ledger,self.head,iter(self.data.items()) if items is None else items,lambda:None,anchor or self.anchor)
    def test_actual_canonical_weak_fit_commits_unlabelled_exposure(self):
        final,model,report=self.run_fit()
        self.assertEqual(len(self.anchors),2)
        a=self.ledger.aggregate(final)
        self.assertEqual((a["representation_exposure_records"],a["fit_records"]),(4,2))
        self.assertEqual(model["corpus_count"],4)
        self.assertEqual(model["member_sha256"],digest(sorted(self.data)))
        self.assertIn(["fixture","aircraft","retained_not_binary_truth",1],report["counts"])
        self.assertFalse(report["frozen"])
        self.assertFalse(report["production_ready"])
    def test_missing_record_fails_without_unexposing(self):
        with self.assertRaises(ValueError):self.run_fit(iter(list(self.data.items())[:-1]))
        a=self.ledger.aggregate(self.anchors[0])
        self.assertEqual(a["representation_exposure_records"],4)
        self.assertEqual(a["fit_records"],0)
        with self.assertRaises(ValueError):self.ledger.representation_plan(self.anchors[0])
    def test_corrupt_features_refused(self):
        self.data[hx(1)]["matrix"][0,0]+=1
        with self.assertRaisesRegex(ValueError,"commitment mismatch"):self.run_fit()
    def test_anchor_failure_does_not_read_model_features(self):
        def never():
            self.fail("read before exposure anchor")
            yield
        with self.assertRaisesRegex(ValueError,"anchor mismatch"):self.run_fit(never(),lambda h:"wrong")
    def test_prior_representation_group_excluded_from_fresh_test(self):
        final,_,_=self.run_fit()
        final=self.ledger.append("freeze",dict(artifact_sha=hx(20),recipe_sha=hx(21),membership_sha=self.ledger.membership_commitment(final),frozen_at_us=11000000),final)
        final=self.ledger.append("record",dict(sha=hx(9),group_sha=hx(13),feature_sha=None,label_sha=None,scope="fresh",start_us=12000000,end_us=13000000,disposition="eligible"),final)
        with self.assertRaises(ValueError):self.ledger.append("reserve",dict(sha=hx(9)),final)
    def test_late_hold_invalidates_unlabelled_exposure(self):
        final,_,_=self.run_fit()
        final=self.ledger.append("record",dict(sha=hx(9),group_sha=hx(13),feature_sha=None,label_sha=None,scope="historical",start_us=8000000,end_us=9000000,disposition="protected"),final)
        self.assertEqual(self.ledger.aggregate(final)["conflicting_groups"],1)
        with self.assertRaises(ValueError):self.ledger.append("freeze",dict(artifact_sha=hx(20),recipe_sha=hx(21),membership_sha=self.ledger.membership_commitment(final),frozen_at_us=11000000),final)
    def test_subset_cannot_reserve(self):
        with self.assertRaises(ValueError):self.ledger.reserve_representation(self.head,[hx(1)])
    def test_label_commitment_refused(self):
        self.data[hx(1)]["labels"][0][6]="N"
        with self.assertRaisesRegex(ValueError,"label commitment mismatch"):self.run_fit()
