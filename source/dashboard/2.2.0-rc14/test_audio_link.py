import datetime as dt
import hashlib
import io
import tempfile
import unittest
import wave
from pathlib import Path
from audio_link import sr_audio_link,SR_AUDIO_BYTES
from shadow_audio import ShadowAudio

class LinkTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.run=Path(self.tmp.name)/'runs'/'20261217T120000Z-abcdef12';self.run.mkdir(parents=True)
        self.anchor=1797508800.;self.end=self.anchor+4
        self.pcm=b'\x01\x00'*192000
        self.writer=ShadowAudio(self.run,free=lambda:100*1024**3,clock=lambda:dt.datetime(2026,12,17,tzinfo=dt.timezone.utc))
        self.block={'segment':0,'block_end_frame':192000,'shadow_audio':self.writer.save(self.pcm,0,192000,self.anchor)}
        self.ws=[(self.anchor+2,False,True,0)]
    def test_writer_link_and_bytes(self):
        r=sr_audio_link(self.run.name,self.block,self.end,self.ws)
        raw=(self.run/self.block['shadow_audio']['path']).read_bytes();self.assertEqual(len(raw),SR_AUDIO_BYTES);self.assertEqual(r['sha256'],hashlib.sha256(raw).hexdigest())
        with wave.open(io.BytesIO(raw),'rb') as w:self.assertEqual(w.readframes(w.getnframes()),self.pcm)
        self.assertEqual(r['source'],'shadow');self.assertEqual(r['strong_windows'],0)
    def test_missing_and_explicit_error(self):
        self.assertIsNone(sr_audio_link(self.run.name,{},self.end,self.ws));self.assertIsNone(sr_audio_link(self.run.name,{'shadow_audio':{'error':'budget'}},self.end,self.ws))
    def test_wrong_segment_or_path(self):
        self.block['shadow_audio']['path']='shadow-audio/2026-12-17/shadow-1-192000.wav'
        with self.assertRaises(ValueError):sr_audio_link(self.run.name,self.block,self.end,self.ws)
        self.block['shadow_audio']['path']='../shadow-0-192000.wav'
        with self.assertRaises(ValueError):sr_audio_link(self.run.name,self.block,self.end,self.ws)
    def test_wrong_hash_or_size(self):
        self.block['shadow_audio']['sha256']='x'*64
        with self.assertRaises(ValueError):sr_audio_link(self.run.name,self.block,self.end,self.ws)
        self.block['shadow_audio']['sha256']='a'*64;self.block['shadow_audio']['bytes']=1
        with self.assertRaises(ValueError):sr_audio_link(self.run.name,self.block,self.end,self.ws)
    def test_wrong_time(self):
        self.block['shadow_audio']['start']-=1
        with self.assertRaises(ValueError):sr_audio_link(self.run.name,self.block,self.end,self.ws)
    def test_no_disagreement_or_outside(self):
        for ws in ([(self.anchor+2,True,True,0)],[(self.anchor-1,False,True,0)],[]):
            with self.assertRaises(ValueError):sr_audio_link(self.run.name,self.block,self.end,ws)

if __name__=='__main__':unittest.main()
