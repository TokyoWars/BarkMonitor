import os,tempfile,unittest,wave
from pathlib import Path
import gen2_local_collector as collector
from gen2_collector_input_preview import preview

class InputPreviewTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.home=Path(self.tmp.name)
  self.run=self.home/'BarkPrint-Live'/'runs'/'run';self.run.mkdir(parents=True)
  p=self.run/'audit-a.wav'
  with wave.open(str(p),'wb') as w:w.setnchannels(1);w.setsampwidth(2);w.setframerate(48000);w.writeframes(b'\0\0'*48)
  os.utime(p,(100,100))
  dev=self.home/'BarkPrint-Development';dev.mkdir()
  (dev/'historical-active-labels-v1.json').write_text('private')
 def test_observations_are_not_certification(self):
  p=collector.observe_inputs(self.home)
  self.assertEqual(p['source_observations']['BarkPrint-Live']['wav_files_observed'],1)
  self.assertEqual(p['source_observations']['BarkPrint-Development']['label_files_present']['historical-active-labels-v1.json'],1)
  self.assertEqual(p['header_sample']['expected_format'],1)
  for name in ('labels_content_verified','file_inventory_verified','clock_mapping_verified','protection_and_exposure_verified','collector_enabled','production_ready'):
   self.assertFalse(p[name],name)
  with self.assertRaises(RuntimeError):collector.collect_batch()
 def test_metadata_is_observed_even_when_content_is_not_json(self):
  p=preview(self.home)
  self.assertEqual(p['root_observation'],'metadata_only')
  self.assertFalse(p['labels_content_verified'])
 def test_missing_runs_fails_closed(self):
  (self.home/'BarkPrint-Live'/'runs').rename(self.home/'BarkPrint-Live'/'other')
  with self.assertRaises(OSError):collector.observe_inputs(self.home)
if __name__=='__main__':unittest.main()
