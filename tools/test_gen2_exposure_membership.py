"""Synthetic source fixtures from exact RC72 worker; no actual user material."""
import ast
from collections import Counter,defaultdict
import copy
import hashlib
import json
import os
from pathlib import Path
import unittest

import numpy as np
import gen2_exposure_membership as g


def H(s):return hashlib.sha256(s.encode()).hexdigest()


def raw(x):return json.dumps(x,sort_keys=True,separators=(",",":"),allow_nan=False).encode()


def fixture_catalog():
    # seed links transitively to bridge and aliases. Far is a separate group.
    return {k:dict(id=k,start=a,end=b,sha256=H(h),source="original")
            for k,a,b,h in (("seed",0,10,"seed"),("near",100,110,"near"),
                           ("bridge",200,210,"bridge"),("alias",2000,2010,"seed"),
                           ("far",5000,5010,"far"),("other",6000,6010,"other"))}


class MemberWitness(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dashboard=Path(os.environ["BARKMONITOR_RC72_SOURCE"]).read_bytes()
        worker,_=g._sources(cls.dashboard)
        nodes=[g._one(n for n in worker.body if getattr(n,"name",None)==name)
               for name in ("CorpusLearning","fit_reference_groups","reference_fingerprint")]
        scope=dict(hashlib=hashlib,json=json,Counter=Counter,defaultdict=defaultdict)
        exec(compile(ast.Module(body=nodes,type_ignores=[]),"<exact pure worker fixture>","exec"),scope)
        cls.scope=scope

    def setUp(self):
        self.catalog=fixture_catalog()
        self.direct={k:[] for k in self.catalog}
        self.direct["seed"]=["independent"]
        # Simulate existing historical fit that included bridge despite newer
        # hold closure; exact worker never obtains real corpus data here.
        old={k:v for k,v in self.catalog.items() if k in ("bridge","far","other")}
        moments=self.scope["CorpusLearning"](old,lambda _:False,lambda _:False)
        for x in old.values():
            moments.record(x,np.ones((3,64),dtype=float))
        coverage,artifact=moments.finish(3,H("review"),H("pool"),True)
        self.corpus=artifact
        coverage["artifact_sha256"]=g._sha(raw(artifact))
        # Insufficient reference groups still exposed actual feature examples.
        groups=[[(old["bridge"],"T",[0.1,0.2])],[(old["other"],"O",[0.4])]]
        _,target=self.scope["fit_reference_groups"](groups,lambda *_:np.ones((1,64)),
                                                   self.scope["reference_fingerprint"],H("review"),1234)
        self.report=dict(state="completed",algorithm=H("replay"),production_ready=False,
                         stats=dict(corpus65=coverage,target65=target,inventory=3,scored=3,failed=0,warnings=0,short=0))
        self.corpus_preimage=[x["sha256"] for x in old.values()]
        self.reference_preimage=[["T",[[old["bridge"]["sha256"],[0.1,0.2]]]],["O",[[old["other"]["sha256"],[0.4]]]]]
    def observe(self, **overrides):
        args=dict(dashboard_bytes=self.dashboard,report_bytes=raw(self.report),corpus_bytes=raw(self.corpus),
            catalog=self.catalog,direct_hold_reasons=self.direct,
            corpus_witness=self.corpus_preimage,reference_witness=self.reference_preimage,guard=lambda:None)
        args.update(overrides)
        return g.observe(**args)
    def no_cert(self,r):
        for k in ("complete_exposure_registry_verified","training_membership_verified",
                  "independent_cohort_verified","inventory_fence_verified","clock_mapping_verified",
                  "cutover_authorized","production_ready"):
            self.assertFalse(r[k])
    def test_exact_real_writer_membership_and_component_conflict(self):
        r=self.observe()
        self.no_cert(r)
        self.assertEqual(r["counts"]["commitment_witnesses_matched"],2)
        self.assertEqual(r["counts"]["known_cross_commitment_hashes"],2)
        self.assertEqual(r["counts"]["distinct_known_exposed_hashes"],3)
        self.assertEqual(r["counts"]["known_exposed_held_hashes"],1)
        self.assertEqual(r["counts"]["known_exposed_episode_groups"],3)
        self.assertEqual(r["counts"]["protected_component_records"],4)
        self.assertEqual(r["blockers"],{"previously_exposed_now_component_held":1})
        text=json.dumps(r)
        for x in self.catalog.values():
            self.assertNotIn(x["sha256"],text)
        for group in self.reference_preimage:
            self.assertNotIn(str(group),text)
    def test_no_preimages_not_reconstructed(self):
        r=self.observe(corpus_witness=None,reference_witness=None)
        self.no_cert(r)
        self.assertEqual(r["counts"]["commitment_witnesses_matched"],0)
        self.assertEqual(r["blockers"],{"corpus65_retained_preimage_missing":1,"target65_retained_preimage_missing":1})
        self.assertGreater(len(r["unresolved_required_exposure_scopes"]),0)
    def test_corpus_preimage_order_independent(self):
        r=self.observe(corpus_witness=list(reversed(self.corpus_preimage)))
        self.assertEqual(r["counts"]["commitment_witnesses_matched"],2)
    def test_reference_preimage_order_bound(self):
        r=self.observe(reference_witness=list(reversed(self.reference_preimage)))
        self.assertEqual(r["counts"]["commitment_witnesses_matched"],1)
        self.assertIn("target65_commitment_or_witness_unverified",r["blockers"])
    def test_reference_marks_mutation(self):
        self.reference_preimage[0][1][0][1][0]=0.3
        self.assertIn("target65_commitment_or_witness_unverified",self.observe()["blockers"])
    def test_wrong_member_not_accepted(self):
        self.corpus_preimage[0]=H("invented")
        r=self.observe()
        self.assertIn("corpus65_commitment_or_witness_unverified",r["blockers"])
        self.assertEqual(r["counts"]["commitment_witnesses_matched"],1)
    def test_duplicate_member_not_counted(self):
        self.corpus_preimage.append(self.corpus_preimage[0])
        self.assertIn("corpus65_commitment_or_witness_unverified",self.observe()["blockers"])
    def test_artifact_mismatch(self):
        self.corpus["feature_windows"]+=1
        self.assertIn("corpus65_commitment_or_witness_unverified",self.observe()["blockers"])
    def test_matched_file_hash_but_invalid_model_fingerprint(self):
        self.corpus["feature_windows"]+=1
        self.report["stats"]["corpus65"]["artifact_sha256"]=g._sha(raw(self.corpus))
        self.assertIn("corpus65_commitment_or_witness_unverified",self.observe()["blockers"])
    def test_different_snapshot(self):
        self.report["stats"]["corpus65"]["pool_snapshot_sha256"]=H("updated pool")
        self.assertIn("corpus65_commitment_or_witness_unverified",self.observe()["blockers"])
    def test_report_replay_not_completed(self):
        self.report["state"]="running"
        self.assertEqual(self.observe()["blockers"],{"replay_commitment_unverified":1})
    def test_bad_replay_coverage(self):
        self.report["stats"]["inventory"]+=1
        self.assertIn("corpus65_commitment_or_witness_unverified",self.observe()["blockers"])
    def test_missing_catalog_record_observed(self):
        self.catalog.pop("far"); self.direct.pop("far")
        r=self.observe()
        self.assertEqual(r["counts"]["known_exposed_hashes_missing_catalog"],1)
        self.assertIn("known_exposure_missing_catalog",r["blockers"])
    def test_alias_not_independent_group(self):
        self.catalog["duplicate"]=dict(self.catalog["bridge"],id="duplicate",start=7100,end=7110)
        self.direct["duplicate"]=[]
        r=self.observe()
        self.assertEqual(r["counts"]["known_exposed_held_alias_records"],2)
        self.assertEqual(r["counts"]["known_exposed_held_hashes"],1)
    def test_missing_direct_coverage(self):
        self.direct.pop("other")
        self.assertEqual(self.observe()["blockers"],{"catalog_or_hold_metadata_unverified":1})
    def test_unpinned_source(self):
        self.assertEqual(self.observe(dashboard_bytes=self.dashboard+b"\n")["blockers"],{"source_or_guard_unverified":1})
    def test_invalid_local_guard(self):
        self.assertEqual(self.observe(guard=None)["blockers"],{"source_or_guard_unverified":1})
    def test_changed_local_guard_at_end_never_certifies(self):
        n=0
        def guard():
            nonlocal n
            n+=1
            if n>=4:raise PermissionError("synthetic private error")
        r=self.observe(guard=guard)
        self.no_cert(r)
        self.assertIn("guard_failed",r["blockers"])
        self.assertNotIn("synthetic private error",json.dumps(r))
    def test_malformed_json_refused(self):
        self.assertEqual(self.observe(report_bytes=b'{"state":"completed","state":"completed"}')["blockers"],{"replay_commitment_unverified":1})


if __name__ == "__main__":
    unittest.main()
