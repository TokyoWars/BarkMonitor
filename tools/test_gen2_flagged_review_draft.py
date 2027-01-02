import ast
import bisect
import os
from pathlib import Path
import secrets
import threading
import time
import unittest
import wave

import gen2_flagged_review_draft as draft

BASE=Path(os.environ['GEN2_RC72_SOURCE'])

class FlaggedReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.base=BASE.read_bytes();cls.candidate=draft.build(cls.base)
    def test_default_is_flagged_and_changes_are_exactly_reversible(self):
        self.assertIn(b'<option value="suggested" selected>AI-flagged sounds</option>',self.candidate)
        self.assertIn(b"let initial61='suggested';",self.candidate)
        recovered=self.candidate
        for old,new in reversed(draft.CHANGES):
            self.assertEqual(recovered.count(new),1);recovered=recovered.replace(new,old,1)
        self.assertEqual(recovered,self.base)
    def test_modified_base_is_rejected(self):
        with self.assertRaises(ValueError):draft.build(self.base+b' ')
    def test_suggested_queue_does_not_offer_unflagged_audit(self):
        tree=ast.parse(self.candidate)
        cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='DogValidation')
        fn=next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name=='queue')
        fake_suggestion={'margin':0.3,'both_strong':False}
        rows={
          'audit':{'id':'audit','sha256':'a'*64,'start':1010,'end':1020,'source':'audit'},
          'flagged':{'id':'flagged','sha256':'b'*64,'start':1100,'end':1110,'source':'shadow'},
        }
        class Shadow:
            errors=[]
            def suggestion(self,row):return fake_suggestion if row['id']=='flagged' else None
        class Store:
            lock=threading.RLock();root=Path('/tmp');errors=[];issued={}
            def inventory(self):return rows
            def shadow_index(self):return Shadow()
            def verified(self,row):return True
            def health(self):return {}
        ns={'v_number':float,'V_FRESH_START':0,'v_labels':lambda _: {'reviews':{}},
            'merge':lambda rows:sorted(rows),'sr_reserved':lambda r:False,
            'repeats53':lambda home:None,'v_key':lambda r:r['id'],
            'bisect':bisect,'time':time,'secrets':secrets,'wave':wave,'v_summary':lambda d:{}}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[fn],type_ignores=[])),'<queue>','exec'),ns)
        store=Store()
        out=ns['queue'](store,1000,1200,mode='suggested')
        self.assertEqual(len(out['items']),1)
        self.assertEqual(out['items'][0]['suggestion'],fake_suggestion)
        self.assertEqual(next(iter(store.issued.values()))[1]['id'],'flagged')

if __name__=='__main__':unittest.main()
