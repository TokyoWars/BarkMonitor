"""Negative cases: stale claims must block the canonical continuity gate."""
import copy, json, pathlib, subprocess, unittest
import verify_continuity as v
class ContinuityTests(unittest.TestCase):
    def setUp(self):
        self.s=v.read_current_state();self.l=v.read_json("history/release-index.json")
        self.m=json.loads(v.git("show",v.REF+":"+v.MANIFEST))
        self.c=v.git("log","-1","--format=%H",v.REF,"--",v.MANIFEST)
        self.h=v.git("show","-s","--format=%B",v.REF)
        self.d=(v.ROOT/"DEVELOPMENT.md").read_text(encoding="utf8")
    def check(self):v.check(self.s,self.l,self.m,self.c,self.h,self.d)
    def test_valid_snapshot(self):self.check()
    def test_stale_current_page(self):
        self.d=self.d.replace(f"**Dashboard:** RC{self.s['production']['version']}","**Dashboard:** RC65 (unreleased)")
        with self.assertRaisesRegex(ValueError,"Stale handoff"):self.check()
    def test_stale_manifest(self):
        self.m["manifest"]["version"]="2.2.0-rc65"
        with self.assertRaisesRegex(ValueError,"manifest version mismatch"):self.check()
    def test_stale_runtime(self):
        self.s["runtime"]["verified"]=True
        self.s["runtime"]["sha256"]="0"*64
        with self.assertRaisesRegex(ValueError,"runtime mismatches"):self.check()
    def test_stale_replay_source(self):
        self.s["runtime"]["replay_dashboard_sha256"]="0"*64
        with self.assertRaisesRegex(ValueError,"Replay source mismatch"):self.check()
    def test_cannot_relabel_old_replay_as_fresh(self):
        self.s["runtime"]["fresh_replay_verified"]=True
        self.s["runtime"]["replay_dashboard_version"]=67
        self.s["runtime"]["replay_dashboard_sha256"]=self.l["versions"]["67"]["sha256"]
        with self.assertRaisesRegex(ValueError,"Fresh replay mismatches"):self.check()
    def test_wrong_release_trailer(self):
        self.h="Documentation change"
        with self.assertRaisesRegex(ValueError,"HEAD check trailer"):self.check()
    def test_invalid_learning_coverage(self):
        self.s["learning"]["eligible"]=self.s["learning"]["represented"]-1
        with self.assertRaisesRegex(ValueError,"Learning coverage invalid"):self.check()
    def test_unindexed_production(self):
        self.l["versions"][str(self.s["production"]["version"])]["production_commit"]=None
        with self.assertRaisesRegex(ValueError,"latest ledger-published"):self.check()
if __name__=="__main__":unittest.main()
