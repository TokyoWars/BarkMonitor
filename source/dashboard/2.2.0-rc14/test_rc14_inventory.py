import datetime as dt,hashlib,json,unittest,wave
from pathlib import Path
from test_shadow_review import TestShadow
from shadow_audio import ShadowAudio
import dashboard_review_fixture as d

class AudioInventory(TestShadow):
    def setUp(self):
        super().setUp();self.worker['mode']='audio_linked_live_shadow';self.write(self.run/'v05-shadow-status.json',self.worker)
        b=self.blocks[0];f=b['block_end_frame'];end=d.sr_epoch(b['block_end_utc']);self.pcm=b'\x13\x00'*192000
        writer=ShadowAudio(self.run,free=lambda:100*1024**3,clock=lambda:dt.datetime(2026,12,17,tzinfo=dt.timezone.utc));b['shadow_audio']=writer.save(self.pcm,b['segment'],f,end-f/48000);self.link=b['shadow_audio'];self.cid=self.rid+'/'+self.link['path'];self.wav=self.run/self.link['path'];self.log()
        self.dv=d.DogValidation(self.root/'data',self.root);self.dv.root.mkdir();(self.dv.root/d.SAMPLE_MIGRATION).write_text('{"exposed":[]}');(self.run/'candidates.jsonl').touch();(self.run/'audits.jsonl').touch()
    def test_real_inventory_queue_and_human_review(self):
        rows=self.dv.inventory();self.assertIn(self.cid,rows);r=rows[self.cid];self.assertEqual(r['source'],'shadow');self.assertEqual(self.dv.verified(r),self.wav.read_bytes());q=self.dv.queue(self.start-5,self.start+10,mode='disagreement');self.assertEqual(len(q['items']),1);t=q['items'][0]['ticket'];self.assertEqual(self.dv.audio(t),self.wav.read_bytes());self.dv.save({'ticket':t,'label':'T','notes':''});e=self.dv.evidence(self.start-5,self.start+10);self.assertEqual(e['items'][0]['id'],self.cid);self.assertEqual(e['independent_audit']['counts']['T']['clips'],0)
    def test_shadow_not_in_other_review_modes(self):
        for mode in ('priority','balanced','audit','independent'):
            self.assertEqual(self.dv.queue(self.start-5,self.start+10,mode=mode)['items'],[])
    def test_tampered_file_not_issued(self):
        raw=self.wav.read_bytes();self.wav.write_bytes(raw[:-1]+bytes([raw[-1]^1]));self.assertEqual(self.dv.queue(self.start-5,self.start+10,mode='disagreement')['items'],[])
    def test_bad_link_not_indexed_but_scoring_survives(self):
        self.blocks[0]['shadow_audio']['start']-=4;self.log();i=d.ShadowIndex(self.root);self.assertEqual(i.audio_rows,{});self.assertIn(self.rid,i.blocks);self.assertTrue(i.errors)
    def test_metadata_only_link_rejected(self):
        self.worker['mode']='metadata_only_live_shadow';self.write(self.run/'v05-shadow-status.json',self.worker);self.assertNotIn(self.cid,self.dv.inventory())
    def test_symlink_not_playable(self):
        dest=self.wav.with_suffix('.backup');self.wav.rename(dest);self.wav.symlink_to(dest);self.assertNotIn(self.cid,self.dv.inventory())
if __name__=='__main__':unittest.main()
