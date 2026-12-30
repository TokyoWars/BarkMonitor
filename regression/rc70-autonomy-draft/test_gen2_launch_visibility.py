"""Regression characterization on exact RC70 source, synthetic data only.
No local Mac connection, no audit authorization or evidence activity.
"""
import pathlib, sys, unittest, os
SOURCE=pathlib.Path(os.environ['BARKMONITOR_RC70_SOURCE']).resolve()
sys.path.insert(0,str(SOURCE))
from launch70 import CONSENT,read_consent
from status69 import STATUS,REPORT,readback
import test_launch70

class Visibility(test_launch70.T):
 def assert_legacy(self):
  state=readback(self.home,self.read,now=100)
  self.assertEqual((state['status_schema'],state['state'],state['report_state']),(1,'failed','missing'))
  self.assertEqual(self.calls,[])
 def test_preconsent_wrong_pin_keeps_old_report_status(self):
  with self.assertRaises(ValueError):self.go(connector_pin='0'*64)
  self.assert_legacy();self.assertFalse((self.root/CONSENT).exists())
 def test_preconsent_source_failure_keeps_old_report_status(self):
  def invalid():raise ValueError('fixture invalid source')
  with self.assertRaises(ValueError):self.go(verify_dashboard=invalid)
  self.assert_legacy();self.assertFalse((self.root/CONSENT).exists())
 def test_preconsent_busy_manager_keeps_old_report_status(self):
  def busy():raise BlockingIOError('synthetic busy lock')
  self.manager.lock=busy
  with self.assertRaises(BlockingIOError):self.go()
  self.assert_legacy();self.assertFalse((self.root/CONSENT).exists())
 def test_preconsent_bad_consent_keeps_old_report_status(self):
  p=self.root/CONSENT;p.write_text('invalid synthetic record');p.chmod(0o600)
  before=p.read_bytes()
  with self.assertRaises(ValueError):self.go()
  self.assert_legacy();self.assertEqual(p.read_bytes(),before)
 def test_spent_consent_with_status_storage_failure_can_also_look_legacy(self):
  def rejected_status(*args):raise OSError('synthetic status storage unavailable')
  with self.assertRaises(OSError):self.go(atomic_json=rejected_status)
  self.assert_legacy();self.assertEqual(read_consent(self.root)['remaining'],0)
  with self.assertRaises(ValueError):self.go()
  self.assertEqual(self.calls,[])

if __name__=='__main__':unittest.main()
