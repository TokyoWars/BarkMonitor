"""RC15 frozen-replay regression tests; synthetic inputs only, no production files."""
import ast
import collections
import datetime as dt
import hashlib
import io
import json
import pathlib
import tempfile
import unittest
import wave
import numpy as np

HERE=pathlib.Path(__file__).resolve().parent
def extract(path,name):
    tree=ast.parse(path.read_text())
    return next(ast.literal_eval(n.value) for n in tree.body if isinstance(n,ast.Assign) and any(isinstance(x,ast.Name) and x.id==name for x in n.targets))

class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.source=extract(HERE/'dashboard.py','AI_EVAL_CODE')
        self.ns={'dt':dt,'collections':collections,'np':np,'io':io}
        exec(compile(self.source,'evaluate-dev1.py','exec'),self.ns)
        self.cutoff=self.ns['EVAL_CUTOFF']
    def row(self,i,**kwargs):
        start=self.cutoff+200+200*i
        return {'id':f'fixture-{i}','sha256':hashlib.sha256(str(i).encode()).hexdigest(),'label':'T' if i%5==0 else 'N','start':start,'end':start+10,'category':'audit',**kwargs}
    def select(self,rows,manifest=()):
        return self.ns['eval_select']({'reviews':{str(i):r for i,r in enumerate(rows)}},manifest)
    def test_all_149_are_selected_in_original_order(self):
        rows=[self.row(i) for i in range(149)]
        selected,excluded=self.select(list(reversed(rows)))
        self.assertEqual(selected,rows)
        self.assertEqual(excluded,{})
    def test_larger_dataset_no_cap(self):
        rows=[self.row(i) for i in range(400)]
        self.assertEqual(len(self.select(rows)[0]),400)
    def test_legacy_prefix_equivalence(self):
        baseline=HERE/'rc14.py'
        if not baseline.exists():baseline=HERE.parent/'2.2.0-rc14'/'dashboard.py'
        ns={'dt':dt,'collections':collections,'np':np,'io':io}
        exec(extract(baseline,'AI_EVAL_CODE'),ns)
        rows=[self.row(i) for i in range(149)]
        old,ex=ns['eval_select']({'reviews':{str(i):r for i,r in enumerate(rows)}},[])
        self.assertEqual(ex,{'batch_limit':29})
        self.assertEqual(self.select(rows)[0][:120],old)
    def test_exclusions_and_no_shadow_overlap_pollution(self):
        first=self.row(0);second=self.row(1)
        manifest=[self.row(-3,end=self.cutoff-1)]
        rows=[first,second,self.row(2,label='U'),self.row(3,start=self.cutoff-1,end=self.cutoff+1),
              self.row(4,sha256=manifest[0]['sha256']),self.row(5,sha256=first['sha256']),
              self.row(6,start=first['start']+1,end=first['end']+1),
              self.row(7,category='shadow',start=second['start']-1,end=second['end']+1),
              self.row(8,id='run/shadow-audio/year/shadow.wav',start=second['start']-1,end=second['end']+1)]
        actual,excluded=self.select(rows,manifest)
        self.assertEqual(actual,[first,second])
        self.assertEqual(excluded,{'unsure':1,'pre_freeze_or_training':3,'overlap':1,'shadow_selected_by_candidate':2})
    def test_thresholds_unchanged(self):
        ns=self.ns
        class Base:
            def classify_block(self,x,ref,new_seconds):return [(0,ref)]
        ns.update(features=lambda x,b:(np.ones((1,64)),None,None),scores=lambda f,m:{'bark_like_margin':np.array([m])},MARGIN=.15)
        x=np.zeros(96000,dtype=np.int16)
        c=ns['eval_compare'](x,Base(),.075,.149)
        self.assertEqual(c,{'v05_strong':False,'v04_strong':False,'v04_possible_or_strong':True})
        c=ns['eval_compare'](x,Base(),.15,.15)
        self.assertEqual(c,{'v05_strong':True,'v04_strong':True,'v04_possible_or_strong':True})
    def replay(self,fail=False,inventory_error=False):
        ns=self.ns
        rows=[self.row(i) for i in range(149)]
        # Simulate the real evaluator's read-only contract and verified audio interface.
        buf=io.BytesIO()
        with wave.open(buf,'wb') as w:
            w.setnchannels(1);w.setsampwidth(2);w.setframerate(48000);w.writeframes(b'\x00\x00'*48000)
        raw=buf.getvalue()
        training=[self.row(-i-3,end=self.cutoff-10) for i in range(84)]
        doc={'reviews':{r['id']:r for r in rows}}
        model_raw=b'synthetic-only-model'
        model_hash=hashlib.sha256(model_raw).hexdigest()
        class Inv:
            def __init__(self,*args):self.errors=['synthetic error'] if inventory_error else []
            def inventory(self,force=False):return {r['id']:r for r in rows}
            def verified(self,r):
                if fail and r['id']=='fixture-148':raise ValueError('Checksum mismatch')
                return raw
        class Dash:
            VALIDATION_FILE='validation.json'
            DogValidation=Inv
            @staticmethod
            def v_read(root,name,limit):
                if name.endswith('/prototype.npz'):return model_raw
                if name.endswith('/report.json'):return json.dumps({'model_sha256':model_hash,'review_total':84}).encode()
                if name.endswith('/dataset-manifest.json'):return json.dumps(training).encode()
                if name=='validation.json':return json.dumps(doc).encode()
                raise AssertionError(name)
        class Base:
            def load_reference(self,path):return None
        import os,sys,contextlib
        with tempfile.TemporaryDirectory() as tmp:
            root=pathlib.Path(tmp);(root/'BarkPrint-Development').mkdir()
            group=lambda r:[x.update(group=i) for i,x in enumerate(r)]
            ns.update(H=root,APP=root,LIVE=root,ROOT=root,DEPS={},BASE_HASH='synthetic',DASH_RELEASE='synthetic',DASH_HASH='synthetic',
                      EVAL_MODEL=model_hash,digest=lambda x:hashlib.sha256(x).hexdigest(),checked=lambda *a:None,
                      load=lambda p,n,h:Base() if n=='bp04' else Dash(),eval_bank=lambda raw:None,
                      eval_compare=lambda *a:{'v05_strong':True,'v04_strong':False,'v04_possible_or_strong':True},
                      group=group,os=os,sys=sys,wave=wave,json=json)
            oldmask=os.umask(0o077);original_path=list(sys.path)
            try:
                with contextlib.redirect_stdout(io.StringIO()):ns['evaluate_frozen']()
            finally:
                os.umask(oldmask);sys.path[:]=original_path
            dirs=list((root/'BarkPrint-Development').glob('evaluation-dev1-*'))
            self.assertEqual(len(dirs),1)
            report=json.loads((dirs[0]/'report.json').read_text())
            details=json.loads((dirs[0]/'details.json').read_text())
            self.assertEqual(report['reviewed_snapshot_total'],149)
            self.assertEqual(report['selected_clips'],149)
            self.assertEqual(report['evaluated_clips'],149-int(fail))
            self.assertEqual(report['complete_for_selection'],not fail and not inventory_error)
            self.assertEqual(report['failed_clips'],int(fail))
            self.assertEqual(report['inventory_errors'],int(inventory_error))
            self.assertFalse(report['production_ready'])
            self.assertEqual(sum(c['clips'] for c in report['counts'].values()),len(details['results']))
            self.assertEqual(len(details['errors']),int(fail))
            self.assertEqual(report['excluded'],{})
    def test_complete_report(self):self.replay()
    def test_failed_clip_report_not_complete(self):self.replay(fail=True)
    def test_inventory_error_report_not_complete(self):self.replay(inventory_error=True)

if __name__=='__main__':unittest.main()
