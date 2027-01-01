import hashlib,json,tempfile,unittest,os
from unittest.mock import patch
from pathlib import Path
from gen2_feedback_alternate_match import find, STORES
class AlternativeTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.home=Path(self.tmp.name)
  self.dev=self.home/'BarkPrint-Development';self.dev.mkdir()
  self.run='20270101T010203Z-12345678';self.folder=self.home/'BarkPrint-Live'/'runs'/self.run;self.folder.mkdir(parents=True)
  self.rel='audio/2027-01-01/audit-test.wav';self.audio=b'actual audio';self.sha=hashlib.sha256(self.audio).hexdigest()
  p=self.folder/self.rel;p.parent.mkdir(parents=True);p.write_bytes(self.audio)
  self.row={'id':'A'*36+'/original.wav','sha256':self.sha,'label':'T'}
  for name in STORES:(self.dev/name).write_text(json.dumps({'labels':{'x':self.row}}))
  (self.folder/'audits.jsonl').write_text(json.dumps({'audio':self.rel,'sha256':self.sha})+'\n')
 def test_alternate_match_requires_actual_audio_hash(self):
  r=find(self.home);self.assertTrue(r['label_stores_stable'])
  for c in r['stores'].values():self.assertEqual(c['verified_live_by_audio_hash'],1)
  self.assertFalse(r['training_membership_verified'])
 def test_log_reference_does_not_verify_altered_audio(self):
  (self.folder/self.rel).write_bytes(b'changed')
  r=find(self.home)
  for c in r['stores'].values():self.assertEqual(c['referenced_but_unverified'],1)
 def test_partial_tail_ignored_and_recorded(self):
  (self.folder/'audits.jsonl').write_text('{"unfinished"')
  r=find(self.home);self.assertEqual(r['log_scan']['partial_log_tails'],1)
  for c in r['stores'].values():self.assertEqual(c['no_indexed_live_reference'],1)
 def test_budget_exhaustion_is_not_a_missing_audio_claim(self):
  r=find(self.home,hash_limit=1)
  for c in r['stores'].values():self.assertEqual(c['hash_budget_exhausted'],1)
 def test_symlink_audio_is_not_followed(self):
  p=self.folder/self.rel;p.unlink();p.symlink_to('/dev/null')
  r=find(self.home)
  for c in r['stores'].values():self.assertEqual(c['referenced_but_unverified'],1)
 def test_distinct_hashes_separate_from_duplicate_feedback_entries(self):
  for name in STORES:(self.dev/name).write_text(json.dumps({'labels':{'x':self.row,'y':self.row}}))
  r=find(self.home)
  self.assertEqual(r['distinct_feedback_hashes_observed'],1)
  self.assertEqual(r['distinct_verified_live_hashes_total'],1)
  self.assertEqual(r['distinct_verified_live_hashes_by_store'],{name:1 for name in STORES})
  self.assertFalse(r['episode_groups_verified'])
  for c in r['stores'].values():self.assertEqual(c['verified_live_by_audio_hash'],2)
 def test_concurrent_audio_growth_cannot_exceed_read_budget(self):
  p=self.folder/self.rel;inode=p.stat().st_ino;read=os.read;grown=False
  def grow_then_read(fd,n):
   nonlocal grown
   if os.fstat(fd).st_ino==inode and not grown:
    grown=True
    with p.open('ab') as f:f.write(b'x'*4096)
   return read(fd,n)
  with patch('gen2_feedback_alternate_match.os.read',side_effect=grow_then_read):
   r=find(self.home,hash_limit=len(self.audio))
  self.assertTrue(grown)
  self.assertLessEqual(r['audio_bytes_read'],len(self.audio))
  self.assertEqual(r['distinct_verified_live_hashes_total'],0)
  for c in r['stores'].values():self.assertEqual(c['referenced_but_unverified'],1)
if __name__=='__main__':unittest.main()
