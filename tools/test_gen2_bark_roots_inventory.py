import tempfile,unittest
from pathlib import Path
from gen2_bark_roots_inventory import inventory

class RootInventoryTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.home=Path(self.tmp.name)
 def test_counts_roots_separately_without_reading_audio(self):
  a=self.home/'BarkPrint-Live';a.mkdir();(a/'sound.wav').write_bytes(b'not audio')
  (a/'sample-labels-v082.json').write_bytes(b'not json')
  b=self.home/'BarkMonitor-Backup';b.mkdir();(b/'same.wav').write_bytes(b'not audio')
  archive=self.home/'Documents'/'BarkMonitor-Archive';archive.mkdir(parents=True);(archive/'old.wav').write_bytes(b'x')
  (self.home/'Unrelated').mkdir();(self.home/'Unrelated'/'x.wav').write_bytes(b'x')
  r=inventory(self.home);roots={x['root']:x for x in r['roots']}
  self.assertEqual(roots['BarkPrint-Live']['wav_files'],1)
  self.assertEqual(roots['BarkMonitor-Backup']['wav_files'],1)
  self.assertEqual(roots['Documents/BarkMonitor-Archive']['wav_files'],1)
  self.assertEqual(roots['BarkPrint-Live']['config_file_counts']['sample-labels-v082.json'],1)
  self.assertNotIn('Unrelated',roots);self.assertFalse(r['audio_integrity_verified'])
 def test_skips_symlinks_and_bounds_traversal(self):
  a=self.home/'BarkPrint-Live';a.mkdir();outside=self.home/'private';outside.mkdir()
  (outside/'secret.wav').write_bytes(b'x');(a/'link').symlink_to(outside)
  (self.home/'BarkMonitor-link').symlink_to(outside)
  for i in range(5):(a/('f%d'%i)).write_text('')
  r=inventory(self.home);by={x['root']:x for x in r['roots']}
  self.assertEqual(by['BarkPrint-Live']['wav_files'],0)
  self.assertEqual(by['BarkMonitor-link']['state'],'symlink_skipped')
  self.assertTrue(inventory(self.home,limit=2)['truncated'])
 def test_rejects_invalid_limits(self):
  for n in (0,True,200001):
   with self.assertRaises(ValueError):inventory(self.home,limit=n)
 def test_active_live_root_precedes_large_backups(self):
  live=self.home/'BarkPrint-Live';live.mkdir();(live/'audio.wav').write_bytes(b'x')
  backup=self.home/'BarkMonitor-Backup';backup.mkdir()
  for i in range(5):(backup/str(i)).write_bytes(b'x')
  r=inventory(self.home,limit=2)
  self.assertEqual(r['roots'][0]['root'],'BarkPrint-Live')
  self.assertEqual(r['roots'][0]['wav_files'],1)
  self.assertTrue(r['truncated'])
 def test_direct_exposure_manifest_distinct_from_nested_or_backup(self):
  root=self.home/'BarkMonitor';root.mkdir();nested=root/'backup';nested.mkdir()
  (nested/'upgrade-v082.json').write_bytes(b'not read')
  other=self.home/'BarkMonitor-Backup';other.mkdir();(other/'upgrade-v082.json').write_bytes(b'not read')
  result=inventory(self.home);self.assertEqual(result['active_default_root']['direct_config']['upgrade-v082.json'],'missing')
  self.assertEqual(next(x for x in result['roots'] if x['root']=='BarkMonitor')['config_file_counts']['upgrade-v082.json'],1)
  (root/'upgrade-v082.json').write_bytes(b'not valid json; never opened')
  self.assertEqual(inventory(self.home)['active_default_root']['direct_config']['upgrade-v082.json'],'regular_file')
  self.assertFalse(result['training_eligibility_verified'])
 def test_active_direct_probe_survives_truncated_live_scan(self):
  root=self.home/'BarkMonitor';root.mkdir();(root/'upgrade-v082.json').write_bytes(b'x')
  live=self.home/'BarkPrint-Live';live.mkdir()
  for i in range(4):(live/str(i)).write_bytes(b'x')
  result=inventory(self.home,limit=1)
  self.assertTrue(result['truncated'])
  self.assertEqual(result['active_default_root']['direct_config']['upgrade-v082.json'],'regular_file')
 def test_probe_rejects_root_and_marker_symlinks(self):
  root=self.home/'BarkMonitor';root.mkdir();outside=self.home/'private';outside.mkdir()
  (outside/'exposure').write_bytes(b'x');(root/'upgrade-v082.json').symlink_to(outside/'exposure')
  self.assertEqual(inventory(self.home)['active_default_root']['direct_config']['upgrade-v082.json'],'unsafe_or_nonregular')
  (root/'upgrade-v082.json').unlink();root.rmdir();root.symlink_to(outside)
  self.assertEqual(inventory(self.home)['active_default_root']['state'],'unavailable_or_unsafe')
 def test_no_default_root_does_not_infer_archive_absence(self):
  archive=self.home/'BarkMonitor-Backup';archive.mkdir();(archive/'upgrade-v082.json').write_bytes(b'x')
  result=inventory(self.home)
  self.assertEqual(result['active_default_root']['state'],'missing')
  self.assertEqual(result['roots'][0]['config_file_counts']['upgrade-v082.json'],1)
if __name__=='__main__':unittest.main()
