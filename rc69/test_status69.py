import json
import unittest
from pathlib import Path
from status69 import *

HOME=Path('/fixture')
class StatusTests(unittest.TestCase):
    def setUp(self):
        self.r=dict(schema=1,state='observed_not_certified',records_first=10,records_second=10,matched=9,mismatch=0,unavailable=1,added=0,removed=0,changed=0,held_records=5,metadata_stable=True,current_clock_discontinuities=0,**{k:False for k in GATES})
        self.data={}
    def reader(self,root,name,limit):
        self.assertEqual(root,HOME/'BarkPrint-Development');self.assertEqual(limit,LIMIT)
        if name not in self.data: raise FileNotFoundError()
        v=self.data[name]
        if isinstance(v,Exception): raise v
        return json.dumps(v).encode()
    def get(self,now=100): return readback(HOME,self.reader,now)
    def test_no_audit_no_side_effects(self):
        self.assertEqual(self.get()['state'],'not_started');self.assertEqual(self.data,{})
    def test_legacy_running_and_interruption(self):
        self.data[STATUS]=dict(schema=1,state='running',updated_epoch=100)
        self.assertEqual(self.get()['state'],'running');self.assertEqual(self.get(2000)['state'],'interrupted')
    def test_missing_vs_corrupt_status(self):
        self.data[STATUS]={'garbage':'secret'};self.assertEqual(self.get()['state'],'unavailable')
    def test_legacy_failure_remotely_visible_without_report(self):
        self.data[STATUS]=dict(schema=1,state='failed',updated_epoch=100)
        self.assertEqual(self.get()['state'],'failed');self.assertIsNone(self.get()['failure_code'])
    def test_previous_report_is_not_current(self):
        self.data[STATUS]=status_record('running','integrity',100);self.data[REPORT]=self.r
        self.assertIsNone(self.get()['current_report']);self.assertEqual(self.get()['previous_report'],self.r)
    def test_completion_linked(self):
        self.data[STATUS]=status_record('completed','reload',100,digest=report_digest(self.r));self.data[REPORT]=self.r
        o=self.get();self.assertEqual(o['state'],'completed');self.assertEqual(o['current_report'],self.r);self.assertFalse(o['production_ready'])
    def test_completed_wrong_digest_fails_closed(self):
        self.data[STATUS]=status_record('completed','reload',100,digest='0'*64);self.data[REPORT]=self.r
        self.assertEqual(self.get()['state'],'unavailable');self.assertIsNone(self.get()['current_report'])
    def test_connector_failure_preserves_report(self):
        self.data[STATUS]=status_record('connector_failed','reload',100,'reload_unverified',report_digest(self.r));self.data[REPORT]=self.r
        o=self.get();self.assertEqual(o['failure_code'],'reload_unverified');self.assertEqual(o['current_report'],self.r)
    def test_no_exception_detail_export(self):
        self.data[STATUS]=status_record('failed','integrity',100,failure_code('integrity',ValueError('private-recording.wav')))
        self.assertNotIn('private-recording',json.dumps(self.get()));self.assertEqual(self.get()['failure_code'],'inventory_or_source')
    def test_report_rejects_unknown_field(self):
        self.data[REPORT]=dict(self.r,private='secret');self.assertIsNone(self.get()['previous_report'])
    def test_impossible_partition(self):
        with self.assertRaises(ValueError): valid_report(dict(self.r,removed=11,added=11,metadata_stable=False))
        with self.assertRaises(ValueError): valid_report(dict(self.r,removed=5,added=5,changed=6,metadata_stable=False))
    def test_schema_bool_rejected(self):
        with self.assertRaises(ValueError): valid_report(dict(self.r,schema=True))
    def test_legacy_completed_unlinked(self):
        self.data[STATUS]=dict(schema=1,state='completed',updated_epoch=100);self.data[REPORT]=self.r
        self.assertEqual(self.get()['state'],'completed_unlinked');self.assertIsNone(self.get()['current_report'])
    def test_failed_requires_allowlisted_code(self):
        with self.assertRaises(ValueError): status_record('failed','catalog_first',100,'private filename')
    def test_unreadable_status(self):
        self.data[STATUS]=PermissionError('private path');self.assertEqual(self.get()['state'],'unavailable');self.assertNotIn('private',json.dumps(self.get()))
    def test_timeout_classification(self):
        self.assertEqual(failure_code('integrity',TimeoutError('private')), 'deadline')
    def test_failed_cannot_claim_report(self):
        with self.assertRaises(ValueError): status_record('failed','integrity',100,'deadline','a'*64)

if __name__=='__main__': unittest.main()
