import os,tempfile,time,unittest,wave
from pathlib import Path
from gen2_barkprint_wave_headers import observe

class HeaderTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.home=Path(self.tmp.name)
  self.run=self.home/'BarkPrint-Live'/'runs'/'run';self.run.mkdir(parents=True)
 def wav(self,name,rate=48000):
  p=self.run/name
  with wave.open(str(p),'wb') as w:w.setnchannels(1);w.setsampwidth(2);w.setframerate(rate);w.writeframes(b'\0\0'*48)
  os.utime(p,(100,100));return p
 def test_header_counts_without_audio_or_readiness_claims(self):
  self.wav('audit-a.wav');self.wav('shadow-b.wav');self.wav('candidate-c.wav',44100)
  (self.run/'other.wav').write_bytes(b'broken');os.utime(self.run/'other.wav',(100,100))
  r=observe(self.home,now=1000)
  self.assertEqual(r['expected_format'],2);self.assertEqual(r['reported_frames'],96)
  self.assertEqual(r['unexpected_format'],1);self.assertEqual(r['invalid_or_unreadable_header'],1)
  self.assertEqual(r['categories'],{'audit':1,'shadow':1});self.assertFalse(r['payload_integrity_verified'])
 def test_recent_and_symlink_not_followed(self):
  self.wav('recent.wav');os.utime(self.run/'recent.wav',(995,995))
  (self.run/'link.wav').symlink_to(self.run/'recent.wav')
  r=observe(self.home,now=1000);self.assertEqual(r['recent_or_future'],1);self.assertEqual(r['unsafe_or_unreadable'],1)
 def test_bound_and_no_false_complete(self):
  self.wav('a.wav');self.wav('b.wav');r=observe(self.home,now=1000,max_files=1)
  self.assertEqual(r['considered'],1);self.assertTrue(r['truncated']);self.assertFalse(r['inventory_stable'])
 def test_rejects_symlink_root(self):
  actual=self.home/'BarkPrint-Live';actual.rename(self.home/'other');actual.symlink_to(self.home/'other')
  with self.assertRaises(ValueError):observe(self.home,now=1000)
 def test_invalid_bounds_and_clock_rejected(self):
  for kwargs in ({'max_files':True},{'max_files':1001},{'now':float('nan')},{'min_age':float('nan')}):
   with self.assertRaises(ValueError):observe(self.home,**kwargs)
if __name__=='__main__':unittest.main()
