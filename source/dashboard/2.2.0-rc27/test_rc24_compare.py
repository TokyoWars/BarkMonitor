import hashlib,io,json,types,unittest,wave
import numpy as np
from unittest.mock import patch
import dashboard as d
import standalone_core_pinned as core
import historical_worker as h
import compare_worker as c
from test_rc19_history import HistoricalTests
import test_rc18_approval as approval

class ComparisonTests(unittest.TestCase):
    def test_interval_union_not_sum_windows(self):
        x=c.compare_intervals(h,[(0,1),(0.5,2)],[(1,3),(2,4)])
        self.assertEqual(x,{'baseline_seconds':2,'candidate_seconds':3,'common_seconds':1,'added_seconds':2,'removed_seconds':1})
        rows=[({'start':100.,'end':105.,'source':'original'},[96000,108000],[96000],[108000]),({'start':100.,'end':105.,'source':'original'},[96000,108000],[96000],[108000])]
        a=c.aggregate(h,rows)
        self.assertEqual(a['comparison']['baseline_seconds'],.5)
        self.assertEqual(a['comparison']['candidate_seconds'],.5)
        self.assertEqual(a['comparison']['common_seconds'],.25)
        self.assertEqual(a['comparison']['added_seconds'],.25)
        self.assertEqual(a['counts']['paired_recordings'],2)
    def test_preserve_original_rounded_boundary(self):
        pos,b=c.baseline_windows({'frames':240000,'windows':[[96000,.15,None,'uncertain'],[108000,.15,None,'bark_identity_uncertain']]})
        self.assertEqual(pos,[96000,108000]);self.assertEqual(b,[108000])

class CompareEndToEnd(HistoricalTests):
    def test_comparative_replay_cache_and_evidence_unchanged(self):
        self.clip(1000);self.clip(2000);self.prepare();prior=self.replay()
        self.assertEqual(prior['state'],'completed')
        report=self.dev/h.REPORT_NAME;before=report.read_bytes();base_db=(self.dev/h.DB_NAME).read_bytes()
        fake=types.SimpleNamespace(load_model=lambda *args:self.model,extract=core.extract)
        with patch.object(c,'BASE_REPORT_SHA',hashlib.sha256(before).hexdigest()),patch.object(c,'load_candidate',return_value=self.model),patch.object(c.shutil,'disk_usage',return_value=types.SimpleNamespace(free=100*1024**3)):
            r=c.run(d,fake,self.home,check_live=False)
            self.assertEqual(r['state'],'completed',json.loads((self.dev/'browser-training.json').read_text()))
            self.assertEqual(r['paired'],2);self.assertEqual(r['failed'],0);self.assertEqual(r['cache_reused'],1)
            again=c.run(d,fake,self.home,check_live=False)
            self.assertEqual(again['cache_reused'],2);self.assertEqual(again['comparison'],r['comparison'])
        self.assertEqual(report.read_bytes(),before);self.assertEqual((self.dev/h.DB_NAME).read_bytes(),base_db)
        # Test aggregate readback validation using the production provenance.
        again['baseline_report_sha256']=c.BASE_REPORT_SHA
        d.atomic_json(self.dev/c.REPORT,again)
        self.assertEqual(d.rc24_compare(self.home)['state'],'completed')
        for p,raw in self.originals.items():self.assertEqual(p.read_bytes(),raw)
    def test_bad_snapshot_fails_before_scoring(self):
        self.clip(1000);self.prepare();self.replay()
        fake=types.SimpleNamespace(load_model=lambda *args:self.model,extract=core.extract)
        with patch.object(c.shutil,'disk_usage',return_value=types.SimpleNamespace(free=100*1024**3)):
            r=c.run(d,fake,self.home,check_live=False)
        self.assertEqual(r['state'],'failed')
        self.assertFalse(list(self.dev.glob('rc24-candidate-*.sqlite3')))

class CompareApproval(approval.ApprovalTests):
    def test_fixed_compare_approval(self):
        req=self.req();req.server.store.ai_management.start_compare=lambda:self.calls.append('compare')
        self.ns['ai_post'](req,'/api/ai-management/rc24-compare');self.assertEqual(req.response[0],202);self.assertEqual(self.calls,['compare'])
        req=self.req(peer='192.168.40.12');self.ns['ai_post'](req,'/api/ai-management/rc24-compare');self.assertEqual(req.response[0],403)

if __name__=='__main__':unittest.main()
