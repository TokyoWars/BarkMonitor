import datetime as dt
import hashlib
import tempfile
import unittest
import wave
from pathlib import Path
from shadow_audio import ShadowAudio,SA_FRAMES,SA_RESERVE

class AudioTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.run=Path(self.tmp.name)/'runs'/'20261217T050000Z-1234abcd';self.run.mkdir(parents=True)
        self.pcm=b'\x01\xff'*SA_FRAMES;self.clock=lambda:dt.datetime(2026,12,17,tzinfo=dt.timezone.utc)
    def writer(self,**kw):return ShadowAudio(self.run,clock=self.clock,free=lambda:SA_RESERVE+10**8,**kw)
    def test_exact_audio(self):
        w=self.writer();r=w.save(self.pcm,0,SA_FRAMES,100)
        p=self.run/r['path'];self.assertEqual(hashlib.sha256(p.read_bytes()).hexdigest(),r['sha256']);self.assertEqual((r['start'],r['end']),(100,104))
        with wave.open(str(p),'rb') as f:self.assertEqual((f.getnchannels(),f.getsampwidth(),f.getframerate(),f.readframes(SA_FRAMES)),(1,2,48000,self.pcm))
    def test_duplicate_preserved(self):
        w=self.writer();r=w.save(self.pcm,0,SA_FRAMES,100);self.assertIn('error',w.save(b'\0'*len(self.pcm),0,SA_FRAMES,100));self.assertEqual(hashlib.sha256((self.run/r['path']).read_bytes()).hexdigest(),r['sha256'])
    def test_budget_across_restart(self):
        w=self.writer(budget=400000);self.assertIn('path',w.save(self.pcm,0,SA_FRAMES,100));w=self.writer(budget=400000);self.assertIn('budget',w.save(self.pcm,0,SA_FRAMES+96000,100)['error'])
    def test_reserve(self):
        w=self.writer(reserve=SA_RESERVE+10**8);self.assertIn('reserve',w.save(self.pcm,0,SA_FRAMES,100)['error']);self.assertFalse((self.run/'shadow-audio').exists())
    def test_symlink(self):
        (self.run/'shadow-audio').symlink_to(Path(self.tmp.name),target_is_directory=True);self.assertIn('error',self.writer().save(self.pcm,0,SA_FRAMES,100))
    def test_invalid_pcm(self):
        self.assertIn('error',self.writer().save(b'bad',0,SA_FRAMES,100))
if __name__=='__main__':unittest.main()
