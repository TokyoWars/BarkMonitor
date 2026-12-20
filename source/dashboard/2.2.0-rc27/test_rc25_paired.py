import datetime as dt,hashlib,io,json,types,unittest,wave
from unittest.mock import patch
import numpy as np
import dashboard as d
import prospective_worker as p
import compare_worker as c
import standalone_core_pinned as core
from test_rc19_history import HistoricalTests
import test_rc18_approval as approval
class NewTests(unittest.TestCase):
    def test_peak_rolling_not_calendar_days(self):
        r=d.peak_rolling_coverage([(86390,86410),(86400,86430),(172790,172800)])
        self.assertEqual(r['seconds'],40)
    def test_disagreement_nomination(self):
        self.assertIsNone(d.disagreement_window([0],[0],[0],48000))
        typ,_,w=d.disagreement_window([0,12000],[0],[12000],48000)
        self.assertEqual(typ,'candidate_only');self.assertEqual(w['offset_frames'],12000)
        with self.assertRaises(ValueError):d.disagreement_window([0],[],[12000],48000)
    def test_guard_pauses_and_recovers(self):
        root=home=d.Path('/tmp');fake=types.SimpleNamespace(SR_STANDALONE_MODE='standalone',management_web=types.SimpleNamespace(m=types.SimpleNamespace(check_protection=lambda root:None)))
        msgs=[]
        with patch.object(p,'healthy',side_effect=[False,True,False,True,True]),patch.object(p.time,'sleep') as sl,patch.object(p.shutil,'disk_usage',return_value=types.SimpleNamespace(free=100*1024**3)):
            p.guard(fake,home,root,True,msgs.append)
            self.assertEqual(sl.call_count,4);self.assertEqual(len(msgs),1)
        with patch.object(p,'healthy',return_value=False),patch.object(p.time,'sleep'),patch.object(p.shutil,'disk_usage',return_value=types.SimpleNamespace(free=100*1024**3)):
            with self.assertRaisesRegex(ValueError,'did not recover'):p.guard(fake,home,root)
    def test_same_feature_windows_and_baseline(self):
        import historical_worker as h
        from scipy import signal
        from scipy.spatial.distance import cdist
        rng=np.random.default_rng(5);pcm=rng.integers(-3000,3000,192000,dtype=np.int16)
        mu=np.zeros(64);sd=np.ones(64);banks={k:[rng.normal(size=(4,64)) for _ in range(3)] for k in ('T','N','O')};model=(mu,sd,banks)
        old=h.classify_pcm(pcm,model,core.extract,np,signal,cdist)
        pos,b=c.baseline_windows(old);pp,bb,cc=p.score(d,core,c,pcm,model,model)
        self.assertEqual(pos,pp);self.assertEqual(b,bb)
        self.assertTrue(set(bb)<=set(cc))
class PairedEndToEnd(HistoricalTests):
    def test_disagreement_queue_uses_exact_cache_and_balances_sources(self):
        import historical_worker as h
        self.clip(1000);self.clip(2000);self.prepare();self.replay()
        db=h.connect(self.dev,readonly=True);raw,qraw=db.execute('SELECT meta,result FROM recordings LIMIT 1').fetchone();db.close()
        meta=json.loads(raw);q=json.loads(qraw);pos,b=c.baseline_windows(q)
        # Change a single fully contained window to force a disagreement.
        cc=sorted(set(b)^set(pos[:1]));cache=c.cache(self.dev)
        cache.execute('INSERT INTO candidate VALUES (?,?,?,?,?,?)',(meta['sha256'],c.CANDIDATE_SHA,c.ALGORITHM,q['frames'],c.positions_hash(pos),json.dumps(cc)));cache.commit();cache.close()
        dv=d.DogValidation(self.root,self.home/'BarkPrint-Live')
        with patch.object(d,'rc24_compare',return_value={'state':'completed'}):
            result=dv.queue(0,5000,mode='active_historical')
        self.assertEqual(len(result['items']),1) # identical WAV SHA is deliberately not reviewed twice
        self.assertTrue(all(dv.issued[x['ticket']][1]['active_window']['offset_frames']==pos[0] for x in result['items']))
    def test_closed_pair_cache_and_no_evidence_writes(self):
        self.clip(1000);self.clip(2000);self.prepare()
        fake=types.SimpleNamespace(load_model=lambda *args:self.model,extract=core.extract)
        cm=d.rc24_module();cm.load_candidate=lambda *a:self.model
        with patch.object(d,'rc24_module',return_value=cm),patch.object(p,'cutoff',return_value=0),patch.object(p.shutil,'disk_usage',return_value=types.SimpleNamespace(free=100*1024**3)):
            r=p.run(d,fake,self.home,check_live=False)
            self.assertEqual(r['state'],'completed',(self.dev/'browser-training.json').read_text())
            self.assertEqual(r['paired'],2);self.assertEqual(r['newly_scored'],2)
            again=p.run(d,fake,self.home,check_live=False)
            self.assertEqual(again['cache_reused'],2);self.assertEqual(again['newly_scored'],0);self.assertEqual(again['comparison'],r['comparison'])
            self.assertEqual(d.rc25_paired(self.home)['state'],'completed')
        for path,raw in self.originals.items():self.assertEqual(path.read_bytes(),raw)
class Approval(approval.ApprovalTests):
    def test_one_fixed_local_action(self):
        req=self.req();req.server.store.ai_management.start_paired=lambda:self.calls.append('paired')
        self.ns['ai_post'](req,'/api/ai-management/rc25-paired');self.assertEqual(req.response[0],202);self.assertEqual(self.calls,['paired'])
        req=self.req(peer='192.168.40.12');self.ns['ai_post'](req,'/api/ai-management/rc25-paired');self.assertEqual(req.response[0],403)
if __name__=='__main__':unittest.main()
