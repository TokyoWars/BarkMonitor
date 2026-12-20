import hashlib,io,json,types,unittest,wave
import numpy as np
from unittest.mock import patch
import dashboard as d
import standalone_core_pinned as core
import crossval_worker as c
from test_rc19_history import HistoricalTests
import test_rc18_approval as approval

class GroupTests(unittest.TestCase):
    def test_components_and_assignment_no_leakage(self):
        rows=[{'start':p,'end':p+20,'sha256':h,'eval':True,'label':k} for p,h,k in [(1780,'a','T'),(1850,'b','N'),(3400,'c','T'),(7200,'a','T'),(10000,'d','N'),(12000,'e','T'),(20000,'f','N')]]
        groups=c.components(rows);folds=c.assign_folds(rows,groups)
        self.assertEqual(folds[0],folds[1]);self.assertEqual(folds[1],folds[2]);self.assertEqual(folds[0],folds[3])
        self.assertEqual(len(folds),len(rows))
        for g in groups:self.assertEqual(len({folds[i] for i in g}),1)
    def test_no_scope_regression(self):
        rows=[('T',.1,.18,i%5,'whole_clip') for i in range(12)]+[('T',.2,.2,i%5,'excerpt') for i in range(12)]+[('N',.03,.17,i%6,'whole_clip') for i in range(30)]+[('N',.02,.03,i%6,'excerpt') for i in range(20)]
        s=c.select_cv(c.scope_curves(rows),rows)
        self.assertEqual(s['model'],'baseline');self.assertEqual(s['threshold'],.1);self.assertEqual(s['false_positives'],0);self.assertEqual(s['detected'],24)
    def test_scope_regression_rejected(self):
        rows=[('T',.2,.01,i%5,'whole_clip') for i in range(12)]+[('T',.01,.2,i%5,'excerpt') for i in range(12)]+[('N',.12,.12,i%6,'whole_clip') for i in range(30)]
        s=c.select_cv(c.scope_curves(rows),rows)
        self.assertEqual(s['model'],'baseline');self.assertEqual(s['threshold'],.15)

class EndToEnd(HistoricalTests):
    def test_cv_keeps_recheck_and_originals_separate(self):
        labels={}
        def clip(t,j,k):
            b=io.BytesIO()
            with wave.open(b,'wb') as w:
                w.setnchannels(1);w.setsampwidth(2);w.setframerate(48000);w.writeframes((np.sin(np.arange(240000)*(.02+j*.004))*2000).astype('<i2').tobytes())
            cid,raw=self.clip(t,b.getvalue());sha=hashlib.sha256(raw).hexdigest()
            labels[cid+'|'+sha]={'id':cid,'sha256':sha,'start':t,'end':t+5,'label':k,'notes':'[Sound events v1 (0.1s): 25=target]\n' if k=='T' else '', 'source':'original','category':'original','origin':'dashboard','saved_utc':d.iso(t+10)}
        for j in range(20):clip(1000+2000*j,j,'T' if j%2 else 'N')
        t=(c.CUTOFF//1800+2)*1800+300
        while not c.held_group(t):t+=1800
        clip(t,20,'T');clip(t+350,21,'N')
        self.prepare();d.v_write(self.root,{'schema':1,'reviews':labels,'history':[]});orig=(self.root/d.VALIDATION_FILE).read_bytes()
        fake=types.SimpleNamespace(load_model=lambda *args:self.model,extract=core.extract)
        with patch.object(c.shutil,'disk_usage',return_value=types.SimpleNamespace(free=100*1024**3)):
            r=c.run(d,fake,self.home,check_live=False)
        self.assertEqual(r['state'],'completed',json.loads((self.dev/'browser-training.json').read_text()))
        self.assertEqual(r['development_entries'],20);self.assertEqual(r['recheck_entries'],2)
        self.assertEqual(r['folds_completed'],5);self.assertEqual(r['curves']['combined'][0]['targets'],10)
        self.assertEqual(r['recheck_baseline']['targets'],1);self.assertEqual(r['recheck_baseline']['noise'],1)
        self.assertTrue(r['prospective_validation_required']);self.assertEqual(d.rc23_crossval(self.home)['state'],'completed')
        self.assertEqual((self.root/d.VALIDATION_FILE).read_bytes(),orig)
        for p,raw in self.originals.items():self.assertEqual(p.read_bytes(),raw)

class CVApproval(approval.ApprovalTests):
    def test_fixed_cv_approval(self):
        req=self.req();req.server.store.ai_management.start_crossval=lambda:self.calls.append('crossval')
        self.ns['ai_post'](req,'/api/ai-management/rc23-crossval');self.assertEqual(req.response[0],202);self.assertEqual(self.calls,['crossval'])
        req=self.req(peer='192.168.40.12');self.ns['ai_post'](req,'/api/ai-management/rc23-crossval');self.assertEqual(req.response[0],403)
if __name__=='__main__':unittest.main()
