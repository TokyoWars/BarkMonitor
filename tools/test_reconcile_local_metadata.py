"""Synthetic local audit: no actual recording, private data or archive required."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import reconcile_local_metadata as a

def put(p,x):
    p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text(json.dumps(x),encoding='utf-8')

class AuditTests(unittest.TestCase):
    def test_collision(self):
        sha='a'*64
        rows={'a':{'sha256':sha,'label':'T','start':1,'end':4,'notes':a.PREFIX+'1=target]\n','provenance':{'queue_mode':'independent'}},
              'b':{'sha256':sha,'label':'T','start':2,'end':5,'notes':a.PREFIX+'1=target]\n','provenance':{'queue_mode':'independent'}}}
        report,_=a.markers(rows)
        self.assertEqual(report['raw']['independent/target'],2)
        self.assertEqual(report['source59_relative_dedup']['independent/target'],1)
        self.assertEqual(report['absolute_frame_dedup']['independent/target'],2)
        self.assertEqual(report['relative_key_different_absolute_groups']['independent/target'],1)
    def test_scope_import_and_immutable(self):
        with tempfile.TemporaryDirectory() as td:
            home=Path(td);root=home/'BarkMonitor';dev=home/'BarkPrint-Development';archive=home/'Documents'/'BarkMonitor-Archive'
            sha='a'*64
            row={'id':'example','sha256':sha,'label':'O','start':1,'end':4,'notes':a.PREFIX+'1=other_dog]\n'}
            put(root/'target-dog-validation-v1.json',{'schema':1,'reviews':{a.key(row):row},'history':[row]})
            put(dev/'historical-active-labels-v1.json',{'schema':1,'labels':{}})
            put(dev/'rc33-excerpt-reviews.json',{'schema':1,'labels':{'recheck37|x':{'label':'O','sha256':'b'*64},'weak51|y':{'label':'N','sha256':'c'*64}},'undo_history':[]})
            (root/'reviews-v02.jsonl').write_text('',encoding='utf-8')
            put(root/'sample-labels-v082.json',{})
            n=list(a.IMPORTS)[0]
            put(archive/n,{'schema':'barkprint-listening-validation-v1','reviews':[row]})
            original={str(p.relative_to(home)):p.read_bytes() for p in home.rglob('*') if p.is_file()}
            with patch.dict(a.IMPORTS,{n:a.digest((archive/n).read_bytes())}):
                r=a.audit(home)
            self.assertTrue(r['snapshot_stable'])
            self.assertEqual(r['short']['blind_withheld'],1)
            self.assertEqual(r['short']['counts'],{'N':1})
            self.assertEqual(r['distinct_other_dog_audio_nonblind_short_scope'],1)
            self.assertEqual(r['imports'][n]['counts']['same_current'],1)
            self.assertEqual(r['imports'][list(a.IMPORTS)[1]]['status'],'missing_at_expected_path')
            self.assertFalse(r['training_membership_verified'])
            self.assertEqual(original,{str(p.relative_to(home)):p.read_bytes() for p in home.rglob('*') if p.is_file()})
    def test_invalid_batch(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);n=list(a.IMPORTS)[0];put(root/n,{'bad':True})
            self.assertEqual(a.archive_imports(root,{},{} )[n]['status'],'hash_mismatch')

if __name__=='__main__':
    unittest.main()
