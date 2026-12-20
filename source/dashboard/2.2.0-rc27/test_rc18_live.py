import hashlib,io,json,pathlib,struct,tempfile,time,types,unittest,wave
from unittest.mock import patch
import numpy as np
import standalone_live as e
from test_rc16_suggested import namespace

class LiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.base=pathlib.Path(self.tmp.name);(self.base/'runs').mkdir()
        self.free=patch.object(e.shutil,'disk_usage',return_value=types.SimpleNamespace(free=40*1024**3));self.free.start()
        self.sha=hashlib.sha256(pathlib.Path(e.__file__).read_bytes()).hexdigest()
    def tearDown(self):self.free.stop();self.tmp.cleanup()
    def make_run(self):
        r=e.LiveRun(self.base,None,{'uid':'fixture'},self.sha);r.out.scorer=lambda *args:[(3*e.SR,.7)]
        r.stream.audit_every=10*e.SR;r.stream.next_audit=10*e.SR;return r
    def feed(self,r,seconds=12):
        t=time.time()-seconds
        for n in range(seconds*4):
            pcm=np.full(12000,n,dtype='<i2')
            packet=struct.pack('<Idd',len(pcm)*2,n*len(pcm),t+(n+1)*.25)+pcm.tobytes()
            decoder=e.PacketDecoder()
            for raw,pos,receipt in decoder.feed(packet):r.accept(raw,pos,receipt)
            if n%8==7:r.out.q.join();r.out.aq.join()
    def test_live_output_index_and_audit(self):
        r=self.make_run()
        try:
            self.feed(r)
            s,w=r.publish(force=True)
            self.assertEqual(s['capture_seconds'],12);self.assertEqual(w['scored_blocks'],5);self.assertEqual(w['errors'],0);self.assertEqual(w['dropped_blocks'],0);self.assertEqual(w['audit_files'],1)
            self.assertEqual(w['v05_strong_windows'],5);self.assertFalse(w['v04_evaluated']);self.assertNotIn('v05_only_strong_windows',w)
            self.assertTrue(r.close('stopped_by_user'))
            n=namespace();idx=n['ShadowIndex'](self.base)
            self.assertEqual(idx.errors,[]);self.assertIn(r.run.name,idx.standalone_runs);self.assertEqual(len(idx.audio_rows),5)
            row=next(iter(idx.audio_rows.values()));self.assertEqual(idx.disagreement(row),(0,0));self.assertFalse(idx.suggestion(row)['v04_evaluated'])
            raw=(self.base/'runs'/row['id']).read_bytes();self.assertEqual(hashlib.sha256(raw).hexdigest(),row['sha256'])
            with wave.open(io.BytesIO(raw),'rb') as f:self.assertEqual(len(f.readframes(f.getnframes())),384000)
            audit=json.loads((r.run/'audits.jsonl').read_text().splitlines()[0]);a=n['sr_epoch'](audit['utc_start_approx']);ar={'id':r.run.name+'/'+audit['audio'],'source':'audit','start':a,'end':a+10}
            # First 10s includes initial warm-up, correctly not counted as complete coverage.
            self.assertIsNone(idx.audit_flags(ar))
            timeline=idx.timeline(idx.audio_rows,0,time.time()+10);self.assertEqual(timeline['counts']['v05_standalone'],5);self.assertNotIn('v05_only',timeline['counts'])
        finally:r.out.close()
    def test_complete_later_independent_audit_has_no_v04_flag(self):
        r=self.make_run()
        try:
            self.feed(r,22);r.close('stopped_by_user')
            n=namespace();idx=n['ShadowIndex'](self.base);self.assertEqual(idx.errors,[])
            a=json.loads((r.run/'audits.jsonl').read_text().splitlines()[-1]);t=n['sr_epoch'](a['utc_start_approx'])
            row={'id':r.run.name+'/'+a['audio'],'source':'audit','start':t,'end':t+10}
            self.assertEqual(idx.audit_flags(row),(None,True))
        finally:r.out.close()
    def test_invalid_standalone_fingerprint_is_not_indexed(self):
        r=self.make_run()
        try:
            self.feed(r,4);r.close('stopped_by_user');p=r.run/'report.json';x=json.loads(p.read_text());x['script_sha256']='0'*64;p.write_text(json.dumps(x))
            idx=namespace()['ShadowIndex'](self.base);self.assertTrue(idx.errors);self.assertEqual(idx.audio_rows,{})
        finally:r.out.close()
    def test_scoring_failure_audit_still_written(self):
        r=self.make_run()
        def fail(*args):raise RuntimeError('test scorer failure')
        r.out.scorer=fail
        try:
            self.feed(r,12);_,w=r.publish(force=True);self.assertGreater(w['errors'],0);self.assertGreater(w['dropped_blocks'],0);self.assertEqual(w['audit_files'],1);self.assertEqual(w['audit_errors'],0)
        finally:r.close('failed')
    def test_rollover_preserves_context_and_capture(self):
        a=self.make_run()
        try:
            self.feed(a,4);old_capture=a.stream.count['capture_frames'];old_context=a.stream.history.copy()
            self.assertTrue(a.close('completed'))
            b=e.LiveRun(self.base,None,{'uid':'fixture'},self.sha,a.stream);b.out.scorer=lambda *args: []
            try:
                np.testing.assert_array_equal(b.stream.history,old_context)
                pcm=np.zeros(12000,dtype='<i2')
                for i in range(8):b.accept(pcm,old_capture+i*12000,a.stream.anchor+(old_capture+(i+1)*12000)/e.SR)
                b.out.q.join();s,w=b.publish(force=True);self.assertEqual(s['capture_seconds'],2);self.assertEqual(s['sample_discontinuities'],0);self.assertEqual(w['scored_blocks'],1)
            finally:b.close('completed')
        finally:a.out.close()
if __name__=='__main__':unittest.main()
