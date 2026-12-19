import importlib.util, pathlib, tempfile, unittest, struct, io, wave, hashlib, math
from unittest.mock import patch
import numpy as np
import standalone_v05 as e

class OfflineCoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.base=pathlib.Path(self.tmp.name);self.run=self.base/'runs'/'20261219T120000Z-12345678';self.run.mkdir(parents=True)
        self.free=lambda:40*1024**3
    def tearDown(self):self.tmp.cleanup()
    def test_packets_partial_and_invalid(self):
        a=np.arange(80,dtype='<i2');p=struct.pack('<Idd',len(a)*2,100.,1000.)+a.tobytes();decoder=e.PacketDecoder()
        self.assertEqual(decoder.feed(p[:7]),[]);self.assertEqual(decoder.feed(p[7:25]),[])
        rows=decoder.feed(p[25:]+p);self.assertEqual(len(rows),2);np.testing.assert_equal(rows[0][0],a);decoder.finish()
        with self.assertRaises(ValueError):decoder.feed(struct.pack('<Idd',24001,0.,1.))
    def test_incomplete_packet(self):
        d=e.PacketDecoder();d.feed(b'abc')
        with self.assertRaises(ValueError):d.finish()
    def push(self,s,seconds=6,pos=0,t=1000.):
        for i in range(seconds*4):
            n=12000;s.accept(np.full(n,i,dtype='<i2'),pos+i*n,t+(i+1)*n/e.SR)
    def test_warmup_audit_and_drops(self):
        submissions=[];audits=[]
        s=e.Stream(lambda *x:submissions.append(x) or False,lambda *x:audits.append(x) or True,audit_every=2*e.SR)
        self.push(s)
        self.assertEqual(s.count['capture_frames'],6*e.SR);self.assertEqual(s.count['warmup_frames'],2*e.SR)
        self.assertEqual(s.count['scoring_submissions'],2);self.assertEqual(s.count['scoring_dropped'],2);self.assertEqual(len(audits),3)
        self.assertEqual(len(submissions[0][0]),4*e.SR)
    def test_scoring_exception_does_not_skip_audit(self):
        def fail(*args):raise RuntimeError('score worker offline')
        audits=[];s=e.Stream(fail,lambda *args:audits.append(args) or True,audit_every=2*e.SR)
        self.push(s,4)
        self.assertEqual(s.count['scoring_errors'],1);self.assertEqual(s.count['scoring_dropped'],1);self.assertEqual(len(audits),2)
    def test_gap_resets_context(self):
        scored=[];s=e.Stream(lambda *x:scored.append(x) or True,lambda *x:True)
        self.push(s,4);self.push(s,2,pos=500000,t=1004.)
        self.assertEqual(s.count['sample_discontinuities'],1);self.assertEqual(len(scored),1);self.assertEqual(s.segment,1)
        self.push(s,2,pos=500000+2*e.SR,t=1010.)
        self.assertEqual(s.count['clock_discontinuities'],1);self.assertEqual(len(scored),1)
    def test_invalid_timestamp(self):
        s=e.Stream(lambda *x:True,lambda *x:True)
        s.accept(np.zeros(10,dtype='<i2'),0,1000);s.accept(np.zeros(12,dtype='<i2'),float('nan'),1001)
        self.assertEqual(s.count['invalid_sample_timestamps'],1);self.assertEqual(s.count['discarded_frames'],22)
    def test_candidate_hash_and_no_v04_claim(self):
        a=np.arange(4*e.SR,dtype='<i2');arch=e.ShadowAudio(self.run,free=self.free)
        row=e.candidate_result(a,0,4*e.SR,1000.,None,arch,scorer=lambda *args:[(3*e.SR,.5)])
        self.assertFalse(row['v04_evaluated']);self.assertNotIn('v05_only',row)
        b=(self.run/row['audio']['path']).read_bytes();self.assertEqual(hashlib.sha256(b).hexdigest(),row['audio']['sha256'])
        with wave.open(io.BytesIO(b),'rb') as w:self.assertEqual(w.readframes(w.getnframes()),a.tobytes())
        row2=e.candidate_result(a,0,4*e.SR,1000.,None,arch,scorer=lambda *args:[(3*e.SR,.5)])
        self.assertIn('error',row2['audio']);self.assertEqual((self.run/row['audio']['path']).read_bytes(),b)
    def test_audio_budget_and_reserve(self):
        a=np.zeros(4*e.SR,dtype='<i2')
        for arch in [e.ShadowAudio(self.run,budget=1,free=self.free),e.ShadowAudio(self.run,free=lambda:1)]:
            self.assertIn('error',e.candidate_result(a,0,4*e.SR,1000.,None,arch,scorer=lambda *args:[(3*e.SR,.5)])['audio'])
    def test_independent_audit_bytes_hash_and_guard(self):
        a=np.arange(4*e.SR,dtype='<i2')
        out=e.audit_save(self.base,self.run,a,0,4*e.SR,1000.,free=self.free)
        self.assertIsNotNone(out['audio']);data=(self.run/out['audio']).read_bytes()
        self.assertEqual(hashlib.sha256(data).hexdigest(),out['sha256'])
        with wave.open(io.BytesIO(data),'rb') as w:self.assertEqual(w.readframes(w.getnframes()),a.tobytes())
        self.assertIsNone(e.audit_save(self.base,self.run,a,0,4*e.SR,1000.,free=self.free)['audio'])
        self.assertIsNone(e.audit_save(self.base,self.run,a,1,4*e.SR,1000.,free=lambda:1)['audio'])
        self.assertIsNone(e.audit_save(self.base,self.run,a,1,4*e.SR,1000.,free=self.free,budget=1)['audio'])
    def test_preflight_simulated_model_and_helper(self):
        # Use a synthetic model; only real MacBook preflight verifies actual artifact hashes.
        model=(np.zeros(64),np.ones(64),{'T':[np.zeros((1,64))]*3,'N':[np.ones((1,64))]*3})
        fake=b'helper fixture';digest=e.digest
        with patch.object(e,'load_model',return_value=model),patch.object(e,'read_safe',return_value=fake),patch.object(e,'digest',side_effect=lambda raw:'fe4394fd4c499716e80ff07743a4cb96a088d22fe869fb4810dd9988e18dc988' if raw==fake else digest(raw)):
            r=e.preflight(self.base)
        self.assertEqual(r['state'],'passed');self.assertTrue(r['checks']['original_pcm_sha256_verified']);self.assertTrue(r['checks']['no_live_capture'])
    def test_extractor_and_predict_equal_frozen_math(self):
        # Use the exact retrieved baseline feature functions (not live inference).
        p=pathlib.Path(__file__).with_name('v04.py')
        if not p.exists():p=pathlib.Path(__file__).resolve().parent.parents[1]/'barkprint'/'0.4'/'barkprint-v04.py'
        if not p.exists():self.skipTest('Pinned baseline is not bundled; set up exact source from repo for comparison')
        s=p.read_text();self.assertEqual(hashlib.sha256(p.read_bytes()).hexdigest(),e.BASE_SHA)
        ns={'np':np,'signal':e.signal,'RATE':16000,'WINDOW':.5,'HOP':.25,'DIM':64}
        exec(s[s.index('def extract('):s.index('def templates(')],ns)
        a=np.random.default_rng(17).integers(-1000,1000,4*e.SR,dtype=np.int16)
        x=e.signal.resample_poly(a.astype(np.float32)/32768,1,3)
        for u,v in zip(e.extract(x),ns['extract'](x)):np.testing.assert_array_equal(u,v)
        model=(np.zeros(64),np.ones(64),{'T':[np.zeros((1,64))]*3,'N':[np.ones((1,64))]*3})
        self.assertEqual(e.predict(a,e.extract,model),e.predict(a,ns['extract'],model))

if __name__=='__main__':unittest.main()
