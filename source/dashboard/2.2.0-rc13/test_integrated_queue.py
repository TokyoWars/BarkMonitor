import hashlib,json,tempfile,unittest,wave,sys
from pathlib import Path
from unittest.mock import patch
from test_shadow_review import TestShadow
sys.path.insert(0,str(Path(__file__).parent/'dashboard'))
import dashboard_review_fixture as d

class TestQueue(TestShadow):
    def setUp(self):
        super().setUp();self.rows={};self.dv=d.DogValidation(self.root/'data',self.root);self.dv.root.mkdir();self.dv.inventory=lambda force=False:self.rows
        self.row.update(category='audit',matches=[],strong_windows=0,disjoint_windows=0,original_overlap=False,live_overlap=False)
        self.add(self.row)
        # An overlapping candidate must not enter development even though it disagrees.
        c=dict(self.row,id=self.rid+'/audio/2026-12-17/candidate-00000-000000000123.wav',source='live',category='possible');self.add(c)
    def add(self,r):
        p=self.root/'runs'/r['id'];p.parent.mkdir(parents=True,exist_ok=True)
        with wave.open(str(p),'wb') as w:w.setparams((1,2,48000,0,'NONE',''));w.writeframes((b'\x01\0' if r['source']=='audit' else b'\x02\0')*int((r['end']-r['start'])*48000))
        r['sha256']=hashlib.sha256(p.read_bytes()).hexdigest();self.rows[r['id']]=r
    def test_reservation_excludes_candidate_from_all_dev_modes(self):
        for m in ('priority','balanced','audit','disagreement'):
            q=self.dv.queue(self.start-1,self.start+11,mode=m);self.assertEqual(q['items'],[],m)
    def test_independent_queue_verified_and_saved(self):
        q=self.dv.queue(self.start-1,self.start+11,mode='independent');self.assertEqual(len(q['items']),1);ticket=q['items'][0]['ticket'];self.assertNotIn('scores',q['items'][0]);self.assertEqual(self.dv.audio(ticket),self.dv.verified(self.row));self.dv.save({'ticket':ticket,'label':'T','notes':''});self.assertEqual(d.v_labels(self.dv.root)['reviews'][d.v_key(self.row)]['provenance']['queue_mode'],'independent');self.assertEqual(self.dv.status()['summary']['cohorts']['independent']['audit']['T'],1)
        ev=self.dv.evidence(self.start-1,self.start+11);self.assertEqual(ev['independent_audit']['counts']['T']['clips'],1);self.assertEqual(ev['shadow_timeline']['total_leads'],1)
    def test_unreserved_disagreement_review(self):
        del self.rows[self.row['id']];q=self.dv.queue(self.start-1,self.start+11,mode='disagreement');self.assertEqual(len(q['items']),1);t=q['items'][0]['ticket'];self.dv.save({'ticket':t,'label':'N','notes':''});self.assertEqual(self.dv.status()['summary']['cohorts']['development']['possible']['N'],1)
    def test_mismatched_audio_not_issued(self):
        p=self.root/'runs'/self.row['id'];p.write_bytes(b'tampered');q=self.dv.queue(self.start-1,self.start+11,mode='independent');self.assertEqual(q['items'],[])

if __name__=='__main__':unittest.main(verbosity=2)
