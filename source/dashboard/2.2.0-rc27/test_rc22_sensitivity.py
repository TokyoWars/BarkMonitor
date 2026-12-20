import hashlib,io,json,types,unittest,wave
import numpy as np
from unittest.mock import patch
import dashboard as d
import standalone_core_pinned as core
import sensitivity_worker as c
from test_rc19_history import HistoricalTests

class SensitivityTests(HistoricalTests):
    def test_calibration_rule_never_adds_false_positives(self):
        rows=[('T',.1,.18,i%3) for i in range(9)]+[('N',.03,.12,i%4) for i in range(24)]
        result=c.choose(rows)
        self.assertEqual(result['detected'],9)
        self.assertEqual(result['false_positives'],0)
        self.assertEqual(result['model'],'baseline')
        self.assertEqual(result['threshold'],.1)
        self.assertEqual(c.choose(rows[:2])['reason'],'insufficient_calibration_support')
        self.assertEqual(len(c.curve(rows)),18)
    def test_excerpt_optimization_same_windows(self):
        pcm=(np.sin(np.arange(48000*12)*.04)*1000).astype(np.int16)
        a,b=190000,310000
        p,f,l=c.extract_windows(pcm,core.extract)
        q,g,m=c.extract_windows(pcm,core.extract,(a,b))
        ix=(p>=a)&(p+24000<=b)
        np.testing.assert_array_equal(q,p[ix]);np.testing.assert_allclose(g,f[ix]);np.testing.assert_allclose(m,l[ix])
    def test_end_to_end_separate_candidate_and_partitions(self):
        labels={}
        def clip(t,j,k):
            b=io.BytesIO()
            with wave.open(b,'wb') as w:
                w.setnchannels(1);w.setsampwidth(2);w.setframerate(48000);w.writeframes((np.sin(np.arange(240000)*(.02+j*.004))*2000).astype('<i2').tobytes())
            cid,raw=self.clip(t,b.getvalue());sha=hashlib.sha256(raw).hexdigest()
            labels[cid+'|'+sha]={'id':cid,'sha256':sha,'start':t,'end':t+5,'label':k,'notes':'[Sound events v1 (0.1s): 25=target]\n' if k=='T' else '', 'source':'original','category':'original','origin':'dashboard','saved_utc':d.iso(t+10)}
        for j in range(8):clip(1000+600*j,j,'T' if j%2 else 'N')
        t=(c.CUTOFF//1800+2)*1800+300
        while not c.held_group(t):t+=1800
        clip(t,8,'T');clip(t+350,9,'N')
        q=t+3600
        while not c.calibration_group(q):q+=1800
        clip(q,10,'T');clip(q+350,11,'N')
        self.prepare();d.v_write(self.root,{'schema':1,'reviews':labels,'history':[]});orig=(self.root/d.VALIDATION_FILE).read_bytes()
        fake=types.SimpleNamespace(load_model=lambda *args:self.model,extract=core.extract)
        with patch.object(c.shutil,'disk_usage',return_value=types.SimpleNamespace(free=100*1024**3)):
            r=c.run(d,fake,self.home,check_live=False)
        self.assertEqual(r['state'],'completed',json.loads((self.dev/'browser-training.json').read_text()))
        self.assertEqual(r['training_groups'],{'T':4,'N':4})
        self.assertEqual(r['calibration_curve'][0]['targets'],1);self.assertEqual(r['calibration_curve'][0]['noise'],1)
        self.assertEqual(r['recheck_baseline']['targets'],1);self.assertEqual(r['recheck_baseline']['noise'],1)
        self.assertEqual(r['selection']['reason'],'insufficient_calibration_support')
        self.assertTrue(r['prospective_validation_required'])
        self.assertEqual(d.rc22_sensitivity(self.home)['state'],'completed')
        self.assertEqual((self.root/d.VALIDATION_FILE).read_bytes(),orig)
        for p,raw in self.originals.items():self.assertEqual(p.read_bytes(),raw)
import test_rc18_approval as approval
class SensitivityApproval(approval.ApprovalTests):
    def test_fixed_sensitivity_approval(self):
        req=self.req();req.server.store.ai_management.start_sensitivity=lambda:self.calls.append('sensitivity')
        self.ns['ai_post'](req,'/api/ai-management/rc22-sensitivity');self.assertEqual(req.response[0],202);self.assertEqual(self.calls,['sensitivity'])
        req=self.req(peer='192.168.40.12');self.ns['ai_post'](req,'/api/ai-management/rc22-sensitivity');self.assertEqual(req.response[0],403)
if __name__=='__main__':unittest.main()
