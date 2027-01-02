import hashlib
import json
import math
import struct
import tempfile
import unittest
import wave
from pathlib import Path
import prospective_eval as e

class ProspectiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.home=Path(self.tmp.name)
        d=self.home/'BarkPrint-Development'/e.MODEL_DIR;d.mkdir(parents=True)
        model={'recipe':'rc72-acoustic18-binary-forest-research-v1','threshold':0.5,'production_ready':False,
               'trees':[1.0],'train_members':[['20261230T000000Z-12345678/audio/a.wav','a'*64,0,24000,'T']],'holdout_members':[]}
        raw=json.dumps(model).encode();(d/'model.json').write_bytes(raw);self.sha=hashlib.sha256(raw).hexdigest()
        self.root=self.home/'BarkMonitor';self.root.mkdir()
        self.ident='20270102T000000Z-12345678/audio/2027-01-02/audit-1.wav'
        p=self.home/'BarkPrint-Live'/'runs'/self.ident;p.parent.mkdir(parents=True)
        with wave.open(str(p),'wb') as w:
            w.setparams((1,2,48000,0,'NONE','not compressed'))
            w.writeframes(b''.join(struct.pack('<h',int(5000*math.sin(i/30))) for i in range(24000)))
        self.row={'id':self.ident,'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'label':'T','source':'audit','start':e.CUTOFF+2,'end':e.CUTOFF+3,'saved_utc':'2027-01-02T00:00:01Z','provenance':{'queue_mode':'independent'}}
    def store(self,rows):
        (self.root/'target-dog-validation-v1.json').write_text(json.dumps({'schema':1,'reviews':rows,'history':[]}))
    def test_absent_reviews(self):
        self.assertEqual(e.evaluate(self.home,expected=self.sha)['state'],'no_reviews')
    def test_scores_whole_clip_for_post_cutoff_independent_review(self):
        self.store({'one':self.row});r=e.evaluate(self.home,expected=self.sha)
        self.assertEqual(r['clip_results_by_source']['audit']['T_total'],1);self.assertEqual(r['clip_results_by_source']['audit']['T_predicted_target'],1)
        self.assertFalse(r['independence_verified']);self.assertFalse(r['production_ready'])
    def test_old_and_nonindependent_reviews_excluded(self):
        old=dict(self.row,start=e.CUTOFF-1);other=dict(self.row,provenance={'queue_mode':'historical'})
        self.store({'old':old,'other':other});r=e.evaluate(self.home,expected=self.sha)
        self.assertEqual(r['counts']['before_cutoff'],1);self.assertEqual(r['counts']['other_queue'],1)
        self.assertEqual(r['state'],'no_eligible_reviews')
    def test_rejects_wrong_model_fingerprint(self):
        with self.assertRaises(ValueError):e.evaluate(self.home,expected='f'*64)
    def test_training_group_overlap_excluded(self):
        row=dict(self.row,id='20261230T000000Z-12345678/audio/new.wav')
        self.store({'overlap':row});r=e.evaluate(self.home,expected=self.sha)
        self.assertEqual(r['counts']['model_partition_overlap'],1)
    def test_shadow_source_must_match_path(self):
        self.store({'mismatched':dict(self.row,source='shadow')});r=e.evaluate(self.home,expected=self.sha)
        self.assertEqual(r['counts']['unsupported_source'],1)
    def test_audit_and_detector_selected_results_remain_separate(self):
        ident='20270103T000000Z-87654321/shadow-audio/2027-01-03/shadow-1.wav'
        p=self.home/'BarkPrint-Live'/'runs'/ident;p.parent.mkdir(parents=True)
        with wave.open(str(p),'wb') as w:
            w.setparams((1,2,48000,0,'NONE','not compressed'))
            w.writeframes(b''.join(struct.pack('<h',int(4000*math.sin(i/27))) for i in range(24000)))
        shadow=dict(self.row,id=ident,sha256=hashlib.sha256(p.read_bytes()).hexdigest(),source='shadow')
        self.store({'audit':self.row,'shadow':shadow});r=e.evaluate(self.home,expected=self.sha)
        self.assertEqual(r['clip_results_by_source']['audit']['T_total'],1)
        self.assertEqual(r['clip_results_by_source']['shadow']['T_total'],1)
    def test_no_barking_with_other_dog_marker_is_excluded(self):
        row=dict(self.row,label='N',notes='[Sound events v1 (0.1s): 3=other_dog]\n')
        self.store({'contradiction':row});r=e.evaluate(self.home,expected=self.sha)
        self.assertEqual(r['counts']['annotation_conflict'],1)
        self.assertEqual(r['state'],'no_eligible_reviews')
    def test_other_dog_with_target_marker_is_excluded(self):
        row=dict(self.row,label='O',notes='[Sound events v1 (0.1s): 3=target]\n')
        self.store({'contradiction':row});r=e.evaluate(self.home,expected=self.sha)
        self.assertEqual(r['counts']['annotation_conflict'],1)
    def test_malformed_marker_is_excluded(self):
        row=dict(self.row,notes='[Sound events v1 (0.1s): bogus]\n')
        self.store({'bad':row});r=e.evaluate(self.home,expected=self.sha)
        self.assertEqual(r['counts']['invalid_annotation'],1)
    def test_target_clip_can_contain_other_dog_as_well(self):
        row=dict(self.row,notes='[Sound events v1 (0.1s): 3=other_dog]\n')
        self.store({'mixed':row});r=e.evaluate(self.home,expected=self.sha)
        self.assertEqual(r['clip_results_by_source']['audit']['T_total'],1)

if __name__=='__main__':unittest.main()
