import hashlib,io,json,types,unittest,wave
import numpy as np
from unittest.mock import patch
import dashboard as d
import standalone_core_pinned as core
import historical_worker as h
import candidate_worker as c
from test_rc19_history import HistoricalTests

class CandidateTests(HistoricalTests):
    def test_offline_candidate_verification_and_holdout(self):
        labels={}
        def clip(t,j,k):
            b=io.BytesIO()
            with wave.open(b,'wb') as w:
                w.setnchannels(1);w.setsampwidth(2);w.setframerate(48000);w.writeframes((np.sin(np.arange(240000)*(.02+j*.004))*2000).astype('<i2').tobytes())
            cid,raw=self.clip(t,b.getvalue())
            digest=hashlib.sha256(raw).hexdigest()
            labels[cid+'|'+digest]={'id':cid,'sha256':digest,'start':t,'end':t+5,'label':k,'notes':'[Sound events v1 (0.1s): 25=target]\n' if k=='T' else '', 'source':'original','category':'original','origin':'dashboard','saved_utc':d.iso(t+10)}
        for j in range(8):clip(1000+600*j,j,'T' if j%2 else 'N')
        t=c.CUTOFF+3600
        while not c.held_group(t):t+=1800
        clip(t,8,'T');clip(t+300,9,'N')
        self.prepare()
        doc={'schema':1,'reviews':labels,'history':[]}
        d.v_write(self.root,doc);prior=(self.root/d.VALIDATION_FILE).read_bytes()
        fake=types.SimpleNamespace(load_model=lambda *args:self.model,extract=core.extract)
        with patch.object(c.shutil,'disk_usage',return_value=types.SimpleNamespace(free=100*1024**3)):
            r=c.run(d,fake,self.home,check_live=False)
        self.assertEqual(r['state'],'completed',json.loads((self.dev/'browser-training.json').read_text()))
        self.assertEqual(r['training_groups'],{'T':4,'N':4});self.assertEqual(r['holdout']['T']['clips'],1);self.assertEqual(r['holdout']['N']['clips'],1)
        self.assertEqual(r['baseline_review_agreement']['whole_clip']['T']['clips'],5)
        self.assertEqual(d.rc21_candidate(self.home)['state'],'completed')
        self.assertNotIn('candidate_strong',r['baseline_review_agreement']['whole_clip']['T'])
        self.assertFalse(r['production_ready']);self.assertFalse(r['identity_validated'])
        self.assertEqual((self.root/d.VALIDATION_FILE).read_bytes(),prior)
        for p,raw in self.originals.items():self.assertEqual(p.read_bytes(),raw)
    def test_excerpt_scope(self):
        pos=np.arange(0,16)*12000;f=np.tile(np.arange(16)[:,None],(1,64))
        r={'excerpt_start_frame':48000,'excerpt_end_frame':96000}
        result=c.select_train(d,r,'N',pos,f,np.arange(16),np.arange(16),True)
        self.assertTrue(all(4<=x<=6 for x in result['N'][:,0]))
        self.assertFalse(c.select_train(d,r,'O',pos,f,np.arange(16),np.arange(16),True))

if __name__=='__main__':unittest.main()
