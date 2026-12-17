import hashlib, json, tempfile, unittest, wave
from pathlib import Path
import shadow_review as s

class TestShadow(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.rid='20261217T045631Z-2c5bc68f';self.run=self.root/'runs'/self.rid;self.run.mkdir(parents=True)
        self.start=s.SR_CUTOFF+300
        def utc(x):return s.dt.datetime.fromtimestamp(x,s.dt.timezone.utc).isoformat()
        self.utc=utc;self.base={'run_id':self.rid,'pid':23,'script_sha256':s.SR_BASE,'reference_sha256':s.SR_REF,'status':'running','updated_utc':utc(self.start+10),'last_packet_utc':utc(self.start+10)}
        self.worker={'run_id':self.rid,'pid':23,'model_sha256':s.SR_MODEL,'reference_sha256':s.SR_REF,'mode':'metadata_only_live_shadow','state':'running','suppression':False,'updated_utc':utc(self.start+10),'last_scored_utc':utc(self.start+10),'scored_blocks':5,'errors':0,'dropped_blocks':0}
        self.write(self.root/'status.json',self.base);self.write(self.run/'report.json',self.base);self.write(self.run/'v05-shadow-status.json',self.worker)
        self.blocks=[]
        for i in range(1,6):
            end=self.start+2*i;frame=48000*(300+2*i);windows=[]
            if i in (1,2):windows=[dict(frame=frame-24000,epoch_approx=end-.5,duration_seconds=.5,v04_strong=i==2,v05_strong=i==1)]
            self.blocks.append(dict(segment=0,block_end_frame=frame,block_end_utc=utc(end),windows=windows,v05_only=int(i==1),v04_only=int(i==2),both=0))
        self.log();self.row={'id':self.rid+'/audio/2026-12-17/audit-00000-0000000001440000.wav','source':'audit','start':self.start,'end':self.start+10,'sha256':'a'*64}
        for i in range(100):
            self.row['id']=self.rid+f'/audio/2026-12-17/audit-00000-{i:016d}.wav'
            if s.sr_reserved(self.row):break
        assert s.sr_reserved(self.row)
    def tearDown(self):self.tmp.cleanup()
    def write(self,p,d):p.write_text(json.dumps(d))
    def log(self): (self.run/'v05-shadow-blocks.jsonl').write_text(''.join(json.dumps(x)+'\n' for x in self.blocks))
    def test_health_fresh(self):
        h=s.sr_health(self.root,self.start+11);self.assertTrue(h['fresh_running_report']);self.assertEqual(h['scored_blocks'],5);self.assertNotIn('recent_windows',h)
    def test_health_stale(self):self.assertFalse(s.sr_health(self.root,self.start+41)['fresh_running_report'])
    def test_health_pid_and_model(self):
        self.worker['pid']=25;self.write(self.run/'v05-shadow-status.json',self.worker);self.assertEqual(s.sr_health(self.root,self.start+11)['state'],'unavailable')
        self.worker['pid']=23;self.worker['model_sha256']='x';self.write(self.run/'v05-shadow-status.json',self.worker);self.assertEqual(s.sr_health(self.root,self.start+11)['state'],'unavailable')
    def test_good_index(self):
        i=s.ShadowIndex(self.root);self.assertEqual(i.errors,[]);self.assertEqual(i.disagreement(self.row),(1,1));self.assertEqual(i.audit_flags(self.row),(True,True))
    def test_gap_not_negative(self):
        self.blocks.pop(2);self.log();i=s.ShadowIndex(self.root);self.assertIsNone(i.audit_flags(self.row))
    def test_bad_timing_and_malformed(self):
        self.blocks[0]['windows'][0]['epoch_approx']+=5;self.log();i=s.ShadowIndex(self.root);self.assertTrue(i.errors);self.assertFalse(i.blocks)
    def test_partial_last_line(self):
        with (self.run/'v05-shadow-blocks.jsonl').open('a') as f:f.write('{')
        self.assertEqual(s.ShadowIndex(self.root).audit_flags(self.row),(True,True))
    def test_wrong_run_no_link(self):
        q=dict(self.row,id='20261217T050001Z-12345678/audit.wav');i=s.ShadowIndex(self.root);self.assertEqual(i.disagreement(q),(0,0));self.assertIsNone(i.audit_flags(q))
    def test_timeline_union_and_links(self):
        i=s.ShadowIndex(self.root);r=i.timeline({self.row['id']:self.row},self.start,self.start+10);self.assertEqual(r['counts'],{'v05_only':1,'v04_only':1});self.assertEqual(r['leads'][0]['window_union_seconds'],1);self.assertEqual(r['total_leads'],1)
        r=i.timeline({},self.start,self.start+10);self.assertEqual(r['counts']['v05_only_unlinked'],1);self.assertEqual(r['counts']['unlinked'],2)
    def test_audit_cohort(self):
        i=s.ShadowIndex(self.root);rows={self.row['id']:self.row};old=dict(self.row,label='T',provenance={'queue_mode':'independent'});r=i.audit_summary(rows,{'x':old},lambda r:None,self.start,self.start+10);self.assertEqual(r['counts']['T'],{'clips':1,'v04_strong':1,'v05_strong':1});self.assertFalse(r['production_ready']);old['provenance']['queue_mode']='disagreement';self.assertEqual(i.audit_summary(rows,{'x':old},lambda r:None,self.start,self.start+10)['counts']['T']['clips'],0)
    def test_audit_bad_hash(self):
        i=s.ShadowIndex(self.root);old=dict(self.row,label='N',provenance={'queue_mode':'independent'});old['sha256']='b'*64;r=i.audit_summary({self.row['id']:self.row},{'x':old},lambda r:None,self.start,self.start+10);self.assertEqual(r['excluded'],{'provenance':1})
    def test_symlink(self):
        (self.root/'status.json').unlink();(self.root/'status.json').symlink_to(self.run/'report.json');self.assertEqual(s.sr_health(self.root,self.start+11)['state'],'unavailable')

if __name__=='__main__':unittest.main(verbosity=2)
