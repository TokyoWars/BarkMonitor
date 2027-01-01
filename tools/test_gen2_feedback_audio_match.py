import hashlib,json,os,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import gen2_feedback_audio_match as m

class MatchTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.home=Path(self.tmp.name)
  self.dev=self.home/'BarkPrint-Development';self.dev.mkdir()
  self.run='20270101T010203Z-12345678';self.rel=self.run+'/audio/2027-01-01/audit-00001-0000000000000001.wav'
  p=self.home/'BarkPrint-Live'/'runs'/self.rel;p.parent.mkdir(parents=True);self.audio=b'known audio';p.write_bytes(self.audio);self.hash=hashlib.sha256(self.audio).hexdigest()
  self.labels={'a':{'id':self.rel,'sha256':self.hash,'label':'T'},'b':{'id':self.rel,'sha256':self.hash,'label':'N'}}
  for name in m.STORES:(self.dev/name).write_text(json.dumps({'schema':1,'labels':self.labels}))
  modeldir=self.dev/m.MODEL;modeldir.mkdir();self.model=b'model';self.modelsha=hashlib.sha256(self.model).hexdigest()
  self.manifest=json.dumps([{'sha256':self.hash}]).encode();self.manifestsha=hashlib.sha256(self.manifest).hexdigest()
  (modeldir/'report.json').write_text(json.dumps({'model_sha256':self.modelsha}))
  (modeldir/'prototype.npz').write_bytes(self.model);(modeldir/'dataset-manifest.json').write_bytes(self.manifest)
  self.p1=patch.object(m,'MODEL_SHA',self.modelsha);self.p2=patch.object(m,'MANIFEST_SHA',self.manifestsha);self.p1.start();self.p2.start();self.addCleanup(self.p1.stop);self.addCleanup(self.p2.stop)
 def test_links_exact_bytes_and_manifest_overlap_without_label_claim(self):
  r=m.reconcile(self.home);self.assertTrue(r['model_file_matches_known_fingerprint']);self.assertTrue(r['manifest_matches_saved_evaluation_fingerprint'])
  for c in r['stores'].values():self.assertEqual(c['matched_live'],2);self.assertEqual(c['audio_hash_in_model_manifest'],2)
  self.assertEqual(r['audio_bytes_read'],len(self.audio));self.assertTrue(r['label_stores_stable']);self.assertFalse(r['model_influence_verified'])
 def test_missing_mismatch_and_traversal_not_claimed_matched(self):
  self.labels['a']['sha256']='a'*64;self.labels['b']['id']='../outside.wav'
  (self.dev/m.STORES[0]).write_text(json.dumps({'labels':self.labels}))
  r=m.reconcile(self.home);c=r['stores'][m.STORES[0]]
  self.assertEqual(c['hash_mismatch'],1);self.assertEqual(c['unsupported_identifier'],1)
 def test_wrong_manifest_fingerprint_does_not_assert_membership(self):
  (self.dev/m.MODEL/'dataset-manifest.json').write_text('[]')
  r=m.reconcile(self.home);self.assertFalse(r['manifest_matches_saved_evaluation_fingerprint'])
  for c in r['stores'].values():self.assertNotIn('audio_hash_not_in_model_manifest',c)
 def test_byte_bound_is_not_missing(self):
  r=m.reconcile(self.home,byte_limit=1)
  for c in r['stores'].values():self.assertEqual(c['budget_exhausted'],2)
 def test_symlink_audio_not_followed(self):
  p=self.home/'BarkPrint-Live'/'runs'/self.rel;p.unlink();p.symlink_to('/dev/null')
  r=m.reconcile(self.home)
  for c in r['stores'].values():self.assertEqual(c['unavailable'],2)
if __name__=='__main__':unittest.main()
