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
  dev=self.home/'BarkPrint-Development';dev.mkdir();(dev/'historical-active-labels-v1.json').write_bytes(b'private')
  archive=self.home/'Documents'/'BarkMonitor-Archive';archive.mkdir(parents=True);(archive/'old.wav').write_bytes(b'x')
  (self.home/'Unrelated').mkdir();(self.home/'Unrelated'/'x.wav').write_bytes(b'x')
  r=inventory(self.home);roots={x['root']:x for x in r['roots']}
  self.assertEqual(roots['BarkPrint-Live']['wav_files'],1)
  self.assertEqual(roots['BarkMonitor-Backup']['wav_files'],1)
  self.assertEqual(roots['BarkPrint-Development']['config_file_counts']['historical-active-labels-v1.json'],1)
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
if __name__=='__main__':unittest.main()
