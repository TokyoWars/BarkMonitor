import csv,hashlib,io,json,os,pathlib,tempfile,types,unittest,uuid,wave
from unittest.mock import patch
import numpy as np
from scipy import signal
from scipy.spatial.distance import cdist
import dashboard as d
import historical_worker as h
import standalone_core_pinned as core
import test_rc18_approval as approval

class HistoricalTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.home=pathlib.Path(self.tmp.name);self.root=self.home/'BarkMonitor';self.root.mkdir();self.dev=self.home/'BarkPrint-Development';self.dev.mkdir()
        (self.home/'BarkPrint-Live'/'runs').mkdir(parents=True)
        self.sid=str(uuid.uuid4());self.session=self.root/self.sid;self.session.mkdir()
        self.rows=[];self.ids=[];self.originals={}
        self.model=(np.zeros(64),np.ones(64),{k:[np.full((2,64),v+i*.01) for i in range(3)] for k,v in [('T',0.),('N',2.),('O',1.)]})
    def tearDown(self):self.tmp.cleanup()
    def clip(self,start,raw=None,exposed=True,corrupt=False):
        name='bark-'+str(uuid.uuid4())+'.wav';cid=self.sid+'/'+name
        if raw is None:
            b=io.BytesIO()
            with wave.open(b,'wb') as w:w.setnchannels(1);w.setsampwidth(2);w.setframerate(48000);w.writeframes((np.sin(np.arange(240000)*.03)*2000).astype('<i2').tobytes())
            raw=b.getvalue()
        p=self.session/name;p.write_bytes(raw if not corrupt else raw[:-1]+bytes([raw[-1]^1]))
        self.originals[p]=p.read_bytes()
        self.rows.extend([[d.iso(start),'clip_start',name+'; start_utc_estimate='+d.iso(start)],[d.iso(start+5),'clip_closed',name+'; end_utc_estimate='+d.iso(start+5)+'; seconds=5; sha256='+hashlib.sha256(raw).hexdigest()]])
        if exposed:self.ids.append(cid)
        return cid,raw
    def prepare(self):
        with (self.session/'events.csv').open('w') as f:
            w=csv.writer(f);w.writerow(['utc','event','detail']);w.writerows(self.rows)
        (self.root/d.SAMPLE_MIGRATION).write_text(json.dumps({'exposed':self.ids}))
    def replay(self):
        fake=types.SimpleNamespace(load_model=lambda *args:self.model,extract=core.extract)
        with patch.object(h.shutil,'disk_usage',return_value=types.SimpleNamespace(free=100*1024**3)):
            h.run(d,fake,self.home,check_live=False)
        return json.loads((self.dev/h.REPORT_NAME).read_text())
    def test_real_inventory_cache_resume_invalid_hash_and_original_read_only(self):
        a,raw=self.clip(1000);b,_=self.clip(2000,raw);c,_=self.clip(3000,raw,corrupt=True)
        self.prepare();r=self.replay()
        self.assertEqual(r['state'],'completed',r);self.assertEqual(r['completed'],3);self.assertEqual(r['failed'],1);self.assertEqual(r['reused_scores'],1)
        self.assertEqual(r['counts']['processed'],2);self.assertEqual(r['sources'],{'original':3})
        self.assertFalse(r['identity_validated']);self.assertFalse(r['official_statistics_changed'])
        rr=self.replay();self.assertEqual(rr['reused_scores'],2);self.assertEqual(rr['failed'],1)
        for p,raw in self.originals.items():self.assertEqual(p.read_bytes(),raw)
        self.assertFalse((self.root/d.VALIDATION_FILE).exists())
        self.assertEqual(h.connect(self.dev,True).execute('SELECT count(*) FROM scores').fetchone()[0],1)
    def test_reserved_original_and_nearby_excluded(self):
        # Find a deterministic withheld name, preserving valid hash and original times.
        cid,raw=self.clip(1000,exposed=False)
        while int(hashlib.sha256(('v082-blind:'+cid).encode()).hexdigest(),16)%5:
            self.rows=[];self.originals={};cid,raw=self.clip(1000,exposed=False)
        self.clip(1050);self.clip(2000);self.prepare()
        r=self.replay();self.assertEqual(r['state'],'completed',r)
        self.assertEqual(r['withheld_originals'],1);self.assertEqual(r['reserved_overlap_excluded'],1);self.assertEqual(r['eligible'],1)
    def test_history_queue_human_review_and_provenance(self):
        cid,_=self.clip(1000);self.prepare();self.assertEqual(self.replay()['state'],'completed')
        dv=d.DogValidation(self.root,self.home/'BarkPrint-Live');q=dv.queue(0,5000,mode='historical')
        self.assertEqual(len(q['items']),1);ticket=q['items'][0]['ticket'];self.assertNotIn('suggestion',q['items'][0])
        self.assertEqual(dv.audio(ticket),(self.root/cid).read_bytes())
        dv.save({'ticket':ticket,'label':'O','notes':'human heard another dog'})
        label=next(iter(d.v_labels(self.root)['reviews'].values()))
        self.assertEqual(label['label'],'O');self.assertEqual(label['provenance']['historical_model'],h.MODEL_SHA)
        self.assertEqual(dv.queue(0,5000,mode='historical')['items'],[])
    def test_frozen_scorer_matches_live_and_no_identity_without_O(self):
        pcm=np.zeros(192000,dtype=np.int16)
        m=(self.model[0],self.model[1],{k:v for k,v in self.model[2].items() if k!='O'})
        r=h.classify_pcm(pcm,m,core.extract,np,signal,cdist)
        live=core.predict(pcm,core.extract,m)
        self.assertEqual([(x[0],x[1]) for x in r['windows']],[(i,round(v,5)) for i,v in live])
        self.assertFalse(r['other_reference_available'])
        self.assertFalse(any(x[3] in ('target_like','other_like') for x in r['windows']))
        self.assertEqual(h.classify_pcm(pcm[:48000],m,core.extract,np,signal,cdist)['windows'],[])
    def test_overlap_union_not_double_count(self):
        meta={'start':100.,'end':105.,'source':'original'};r={'windows':[[96000,.4,None,'bark_identity_uncertain'],[108000,.4,None,'bark_identity_uncertain']],'other_reference_available':False}
        x=h.summarize([(meta,r),(meta,r)])
        self.assertEqual(x['bark_like_union_seconds'],.75);self.assertEqual(x['available_audio_union_seconds'],5)
    def test_unsafe_database_rejected(self):
        (self.dev/h.DB_NAME).symlink_to(self.root/'ignored')
        with self.assertRaises(ValueError):h.connect(self.dev)

class HistoricalApproval(approval.ApprovalTests):
    def test_fixed_historical_approval(self):
        req=self.req();req.server.store.ai_management.start_historical=lambda:self.calls.append('historical')
        self.ns['ai_post'](req,'/api/ai-management/historical-replay');self.assertEqual(req.response[0],202);self.assertEqual(self.calls,['historical'])
        req=self.req(peer='192.168.40.12');self.ns['ai_post'](req,'/api/ai-management/historical-replay');self.assertEqual(req.response[0],403)
if __name__=='__main__':unittest.main()
