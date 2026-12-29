import unittest
from status69 import GATES, report_digest
from worker69 import observe

class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.status=[];self.reports=[]
        self.r=dict(schema=1,state='observed_not_certified',records_first=4,records_second=4,matched=4,mismatch=0,unavailable=0,added=0,removed=0,changed=0,held_records=2,metadata_stable=True,current_clock_discontinuities=0,**{k:False for k in GATES})
    def run_worker(self,auth=lambda:True,audit=None,guard=lambda:None,write_report=None):
        if audit is None:
            def audit(progress,guard):
                progress('integrity');progress('catalog_second');return self.r
        return observe(authorized=auth,guard=guard,audit=audit,write_status=self.status.append,write_report=write_report or self.reports.append,now=lambda:100)
    def test_authorization_required_no_mutation(self):
        with self.assertRaises(PermissionError): self.run_worker(auth=lambda:False)
        self.assertEqual(self.status,[]);self.assertEqual(self.reports,[])
    def test_completion_binds_report_without_connector_mutation(self):
        self.assertTrue(self.run_worker());self.assertEqual(self.reports,[self.r]);self.assertEqual(self.status[-1]['state'],'completed');self.assertEqual(self.status[-1]['report_sha256'],report_digest(self.r))
        self.assertIn('integrity',[s['stage'] for s in self.status]);self.assertEqual(self.status[-1]['stage'],'persist_report')
    def test_timeout_during_integrity_visible(self):
        def audit(progress,guard):
            progress('integrity');raise TimeoutError('private path')
        self.assertFalse(self.run_worker(audit=audit));self.assertEqual(self.status[-1]['failure_code'],'deadline');self.assertEqual(self.status[-1]['stage'],'integrity');self.assertEqual(self.reports,[])
    def test_guard_failure_before_audit(self):
        def guard(): raise ValueError('private')
        self.assertFalse(self.run_worker(guard=guard));self.assertEqual(self.status[-1]['failure_code'],'protection_or_health');self.assertEqual(self.reports,[])
    def test_invalid_report_does_not_persist(self):
        def invalid(p,g):
            p('integrity');p('catalog_second');return dict(self.r,matched=3)
        self.assertFalse(self.run_worker(audit=invalid));self.assertEqual(self.status[-1]['failure_code'],'report_invalid');self.assertEqual(self.reports,[])
    def test_write_failure_cannot_claim_completion(self):
        def write(r): raise OSError('private destination')
        self.assertFalse(self.run_worker(write_report=write));self.assertEqual(self.status[-1]['failure_code'],'storage_io');self.assertIsNone(self.status[-1]['report_sha256'])
    def test_incomplete_stage_cannot_complete(self):
        self.assertFalse(self.run_worker(audit=lambda p,g:self.r));self.assertEqual(self.status[-1]['failure_code'],'report_invalid');self.assertEqual(self.reports,[])
    def test_health_guard_failure_during_integrity(self):
        def guard():
            if self.status and self.status[-1]['stage']=='catalog_first': raise ValueError('private')
        self.assertFalse(self.run_worker(guard=guard));self.assertEqual(self.status[-1]['failure_code'],'protection_or_health');self.assertEqual(self.status[-1]['stage'],'integrity')
if __name__=='__main__': unittest.main()
