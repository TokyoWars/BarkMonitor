import hashlib, importlib.util, json, tempfile, threading, time, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import numpy as np
import shadow_v05 as s

def loadbase():
    spec=importlib.util.spec_from_file_location('baseline',Path(__file__).with_name('barkprint-v04.py'));m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m

def wait(fn, seconds=5):
    t=time.monotonic()+seconds
    while time.monotonic()<t:
        if fn():return
        time.sleep(.01)
    raise AssertionError('timeout')

class Tests(unittest.TestCase):
    def test_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            h=Path(tmp);p=h/'BarkPrint-Development'/s.MODEL_ID;p.mkdir(parents=True);f=p/'prototype.npz';a=np.zeros((2,64))
            np.savez_compressed(f,mu=np.zeros(64),sd=np.ones(64),**{f'{k}_{i}':a for k in ('T','N') for i in range(3)})
            self.assertEqual(set(s.load_model(h,s.digest(f.read_bytes()))[2]),{'T','N'})
            with self.assertRaises(ValueError):s.load_model(h,'0'*64)
    def test_feature_parity(self):
        from scipy import signal
        b=loadbase();t=np.arange(4*s.SR)/s.SR;raw=(1500*np.sin(2*np.pi*520*t)).astype(np.int16)
        f,_,ts=b.extract(signal.resample_poly(raw.astype(np.float32)/32768,1,3));take=(ts+.5>2+1e-7)&(ts+.5<=4+1e-7);f=f[take]
        mu=np.zeros(64);sd=np.ones(64);bank={'T':[np.clip(f,-8,8)]*3,'N':[np.full((1,64),8.)]*3}
        ans=s.predict(raw,b.extract,(mu,sd,bank));self.assertEqual([x for x,_ in ans],[round(x*s.SR) for x in ts[take]])
        self.assertTrue(all(v>.15 for _,v in ans))
    def test_comparison_alignment(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);w=s.Shadow(p,None,None,scorer=lambda *a:[(84000,.2),(96000,.3)],disk_check=lambda:True)
            w.submit(np.zeros(30*s.SR,dtype=np.int16),[(27.75,.25),(28.5,.2)],0,30*s.SR,100,30*s.SR)
            wait(lambda:w.scored==1);w.close();r=json.loads((p/'v05-shadow-blocks.jsonl').read_text());self.assertEqual((r['both'],r['v05_only'],r['v04_only']),(1,1,1));self.assertEqual(r['windows'][0]['epoch_approx'],127.75)
    def test_nonblocking_queue(self):
        with tempfile.TemporaryDirectory() as tmp:
            enter=threading.Event();release=threading.Event()
            def slow(*a):enter.set();release.wait(5);return []
            w=s.Shadow(Path(tmp),None,None,scorer=slow,disk_check=lambda:True);a=np.zeros(2*s.BLOCK,dtype=np.int16)
            w.submit(a,[],0,2*s.BLOCK,0,len(a));self.assertTrue(enter.wait(1));t=time.monotonic()
            for _ in range(50):w.submit(a,[],0,2*s.BLOCK,0,len(a))
            self.assertLess(time.monotonic()-t,.5);self.assertEqual(w.dropped,48);release.set();w.close()
    def test_failure_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            w=s.Shadow(Path(tmp),None,None,scorer=lambda *a:[],disk_check=lambda:False);w.submit(np.zeros(2*s.BLOCK,dtype=np.int16),[],0,2*s.BLOCK,0,2*s.BLOCK);wait(w.disabled.is_set);w.close();self.assertEqual(w.errors,1);self.assertFalse((Path(tmp)/'v05-shadow-blocks.jsonl').exists())
    def test_original_audio_unchanged(self):
        b=loadbase();t=np.arange(b.RATE*4)/b.RATE;rows=[]
        for lab,hz in [('confirmed',520),('false_positive',240)]:
            x=.05*np.sin(2*np.pi*hz*t)*((t%1)<.5);f,l,st=b.extract(x)
            for _ in range(6):rows.append(dict(review=lab,features=f,levels=l,starts=st))
        m=b.fit(rows);t=np.arange(s.SR*12)/s.SR;raw=(1500*np.sin(2*np.pi*520*t)*((t%1)<.5)).astype(np.int16)
        keys=('capture_frames','warmup_frames','scored_blocks','strong_windows','possible_windows','candidate_audio_files','candidate_audio_missing_windows','audit_files','audit_audio_missing','sample_discontinuities','invalid_sample_timestamps','clock_discontinuities','max_callback_clock_delta_seconds','max_processing_seconds')
        def replay(root):
            run=root/'runs'/'test';run.mkdir(parents=True);report=dict.fromkeys(keys,0);store=b.Store(root,run,0,10**8);p=b.Pipeline(m,store,report,False)
            for i in range(0,len(raw),12000):p.accept(raw[i:i+12000],i,100+(i+12000)/s.SR)
            p.flush(True)
            if getattr(p,'parallel',None):p.parallel.close()
            return [(x['segment'],x['epoch_approx'],x['margin'],x['sha256']) for x in p.events],{k:v for k,v in report.items() if k in keys and k!='max_processing_seconds'}
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);a,ar=replay(root/'baseline');self.assertTrue(a)
            # Force worker disk failure. Recorder still emits identical events and audio hashes.
            with patch.object(s,'MIN_FREE',10**30):
                s.attach(b,None);c,cr=replay(root/'shadow')
            self.assertEqual(a,c);self.assertEqual(ar,cr)
if __name__=='__main__':unittest.main(verbosity=2)
