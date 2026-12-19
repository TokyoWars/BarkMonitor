import ast,base64,collections,datetime as dt,hashlib,io,json,math,os,pathlib,re,stat,subprocess,sys,tempfile,time,unittest,wave
from unittest.mock import patch

HERE=pathlib.Path(__file__).resolve().parent
s=(HERE/'dashboard.py').read_text()
tree=ast.parse(s)
names={'CONNECTOR_ANCHOR','CONNECTOR_NEW','CONNECTOR_BIND','CONNECTOR_MARKER','RC17_READBACK_OLD','RC17_READBACK_NEW','SR_CONNECTOR_HELPER','SR_MODEL','V_LABELS','V_SOUND_PREFIX','V_FRESH_START'}
fn={'connector_code','connector_catalog_verified','connector_verify_readback','connector_install','connector_probe','connector_status','v_summary','sr_read','sr_json','v_check_sound_events'}
nodes=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in fn or isinstance(n,ast.Assign) and any(isinstance(x,ast.Name) and x.id in names for x in n.targets)]
ns=dict(ast=ast,collections=collections,dt=dt,hashlib=hashlib,json=json,math=math,os=os,re=re,stat=stat,subprocess=subprocess,sys=sys,tempfile=tempfile,time=time,Path=pathlib.Path)
exec(compile(ast.Module(body=nodes,type_ignores=[]),'dashboard.py','exec'),ns)
H=ns['SR_CONNECTOR_HELPER'];V1=ns['RC17_READBACK_OLD'];V2=ns['RC17_READBACK_NEW']

def write(p,obj):p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(obj))
def row(source,category,label,mode='unspecified',decision=None,idx=1):
    root='20261219T120000Z-12345678'
    cid={'original':'01234567-0123-0123-0123-012345678901/bark-01234567-0123-0123-0123-'+str(idx).zfill(12)+'.wav','shadow':root+'/shadow-audio/2026-12-19/shadow-0-'+str(idx*96000)+'.wav','live':root+'/audio/2026-12-19/candidate-0-'+str(idx)+'.wav','audit':root+'/audio/2026-12-19/audit-0-'+str(idx)+'.wav'}[source]
    r=dict(id=cid,sha256=hashlib.sha256(cid.encode()).hexdigest(),start=1797700000.+idx*20,end=1797700004.+idx*20,label=label,notes='',origin='dashboard',saved_utc='2026-12-19T21:00:00Z',source=source,category=category,strong_windows=0,disjoint_windows=0,original_overlap=False,live_overlap=False,provenance={'queue_mode':mode})
    if decision:r['provenance'].update(suggested_decision=decision,suggested_reason='aircraft' if decision=='no' else '')
    return r['id']+'|'+r['sha256'],r

class DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.home=pathlib.Path(self.tmp.name);self.env=patch.dict(os.environ,HOME=str(self.home));self.env.start()
        self.store=self.home/'BarkMonitor'/'target-dog-validation-v1.json'
        self.data={'schema':1,'reviews':dict([row('original','original','T','balanced'),row('shadow','shadow','T','suggested','yes',2),row('shadow','shadow','U','suggested','no',3),row('shadow','shadow','U','suggested','unsure',4),row('audit','audit','N','independent',idx=5),row('live','single','T','disagreement',idx=6)]),'history':[]}
        k,r=next((k,r) for k,r in self.data['reviews'].items() if r['source']=='shadow' and r['label']=='T')
        bio=io.BytesIO()
        with wave.open(bio,'wb') as w:w.setnchannels(1);w.setsampwidth(2);w.setframerate(48000);w.writeframes(b'\0\0'*192000)
        self.audio=bio.getvalue();del self.data['reviews'][k];r['sha256']=hashlib.sha256(self.audio).hexdigest();self.data['reviews'][r['id']+'|'+r['sha256']]=r;self.audio_row=r
        ap=self.home/'BarkPrint-Live'/'runs'/r['id'];ap.parent.mkdir(parents=True);ap.write_bytes(self.audio)
        write(self.store,self.data);self.before=self.store.read_bytes()
        live=self.home/'BarkPrint-Live';run='20261219T120000Z-12345678';now=dt.datetime.now(dt.timezone.utc).isoformat()
        write(live/'status.json',dict(run_id=run,pid=999,script_sha256='610ee37caf53e665f7b2b10300b3fbc24a712c65535e40badc8eb8c38c4fc0bb',reference_sha256='a5e4c29be35beee08247ec051439f18cb03f9c0330a5f9a0d1fa893cd4c1dfdc',updated_utc=now,last_packet_utc=now,status='running'))
        write(live/'runs'/run/'report.json',json.loads((live/'status.json').read_text()))
        write(live/'runs'/run/'v05-shadow-status.json',dict(run_id=run,pid=999,model_sha256=ns['SR_MODEL'],reference_sha256='a5e4c29be35beee08247ec051439f18cb03f9c0330a5f9a0d1fa893cd4c1dfdc',mode='audio_linked_live_shadow',suppression=False,identity_validated=False,state='running',updated_utc=now,last_scored_utc=now))
        write(self.home/'BarkPrint-Development'/'evaluation-dev1-20261219T120000Z'/'report.json',dict(mode='frozen_post_training_replay',counts={'T':{'clips':29},'N':{'clips':119}},production_ready=False,selected_clips=148,individual_blind_predictions=['not exposed']))
        write(self.home/'BarkPrint-Development'/'standalone-v05-preflight.json',dict(state='passed',note='offline'))
        self.server=self.home/'BarkMonitor-App'/'barkmonitor-plugin'/'server.py';self.server.parent.mkdir(parents=True)
        stub="""import json,re,sys
from pathlib import Path
EMPTY={'type':'object','properties':{},'additionalProperties':False}
def health():return {}
def _bp_health():return json.loads((Path.home()/'BarkPrint-Live'/'status.json').read_text())
def training():return {'old_report':True}
def json_file(name):return json.loads((Path.home()/'BarkMonitor'/name).read_text())
def pick(row,keys):return {k:row[k] for k in keys}
TOOLS={'get_training_progress':('Training',EMPTY,training),'get_system_health':('Health',EMPTY,health)}
"""
        # Simulate exact RC13 and v1 insertion, using the real pinned fragments.
        stub+=ns['CONNECTOR_MARKER']+H+'\n# END v0.5 aggregate diagnostic adapter (RC13)\n'+ns['CONNECTOR_NEW']+ns['CONNECTOR_BIND']+'\n'+V1+'\n'
        stub+="""
for line in sys.stdin:
    m=json.loads(line);params=m.get('params',{})
    if m['method']=='tools/list':
        r={'tools':[{'name':k,'description':v[0],'inputSchema':v[1]} for k,v in TOOLS.items()]}
    else:
        val=TOOLS[params['name']][2](**params.get('arguments',{}))
        r={'content':[{'type':'text','text':json.dumps(val)}],'isError':False}
    print(json.dumps({'jsonrpc':'2.0','id':m['id'],'result':r}))
"""
        self.server.write_text(stub);self.old=self.server.read_bytes()
    def tearDown(self):
        self.env.stop();self.tmp.cleanup()
    def call(self,path,name,args={}):
        msg={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':name,'arguments':args}}
        r=subprocess.run([sys.executable,'-B',str(path)],input=json.dumps(msg).encode()+b'\n',capture_output=True,check=True,timeout=5)
        return json.loads(json.loads(r.stdout)['result']['content'][0]['text'])
    def test_old_failure_new_counts_and_catalog(self):
        old=self.call(self.server,'get_training_progress')
        self.assertEqual(old['target_dog_validation']['status'],'unavailable')
        code=ns['connector_code'](self.old,H)
        newpath=self.server.with_name('new.py');newpath.write_bytes(code)
        self.assertEqual(ns['connector_code'](code,H),code)
        t,h=ns['connector_probe'](newpath);t0,_=ns['connector_probe'](self.server)
        self.assertTrue(ns['connector_catalog_verified'](t0,t));ns['connector_verify_readback'](self.home,h)
        r=self.call(newpath,'get_training_progress');v=r['target_dog_validation'];self.assertTrue(v['complete'])
        self.assertEqual(v['suggested_decisions'],{'yes':1,'no':1,'unsure':1});self.assertEqual(v['counts'],{'T':3,'O':0,'N':1,'U':2})
        self.assertEqual(v['cohorts']['independent']['audit']['N'],1);self.assertEqual(v['suggested_rejection_reasons'],{'aircraft':1})
        self.assertEqual(r['barkprint_development']['evaluation']['selected_clips'],148)
        self.assertEqual(r['barkprint_capture_history']['total'],1)
        self.assertNotIn('individual_blind_predictions',r['barkprint_development']['evaluation'])
        p=self.call(newpath,'list_target_dog_reviews',{'offset':0,'limit':2});self.assertEqual(len(p['reviews']),2);self.assertEqual(p['next_offset'],2)
        self.assertEqual(self.store.read_bytes(),self.before)
    def test_transaction_and_rollback_on_probe_mismatch(self):
        counter=0
        def bad_probe(p):
            nonlocal counter
            counter+=1;t,h=ns['connector_probe'](p)
            if counter==3:h['rc17_readback_probe']['suggested_decisions']['yes']=999
            return t,h
        with self.assertRaises(ValueError):ns['connector_install'](self.home,H,bad_probe)
        self.assertEqual(self.server.read_bytes(),self.old)
        result=ns['connector_install'](self.home,H)
        self.assertEqual(result['state'],'complete');self.assertEqual(ns['connector_status'](self.home,H)['state'],'installed_on_disk')
        self.assertEqual(self.store.read_bytes(),self.before)
    def test_reviewed_audio_is_bounded_hash_checked(self):
        path=self.server.with_name('new.py');path.write_bytes(ns['connector_code'](self.old,H))
        a=self.audio_row
        out=self.call(path,'get_barkprint_reviewed_audio',{'id':a['id'],'sha256':a['sha256'],'offset':25,'size':1024})
        self.assertEqual(base64.b64decode(out['data']),self.audio[25:1049]);self.assertEqual(out['chunk_sha256'],hashlib.sha256(self.audio[25:1049]).hexdigest())
        with self.assertRaises(subprocess.CalledProcessError):self.call(path,'get_barkprint_reviewed_audio',{'id':'../secret','sha256':'0'*64})
        with self.assertRaises(subprocess.CalledProcessError):self.call(path,'get_barkprint_reviewed_audio',{'id':a['id'],'sha256':a['sha256'],'size':24577})
        actual=self.home/'BarkPrint-Live'/'runs'/a['id'];actual.write_bytes(self.audio[:-1]+b'x')
        with self.assertRaises(subprocess.CalledProcessError):self.call(path,'get_barkprint_reviewed_audio',{'id':a['id'],'sha256':a['sha256']})
    def test_unknown_source_rejected(self):
        altered=self.old.replace(b'Invalid pagination',b'Changed old pagination')
        with self.assertRaises(ValueError):ns['connector_code'](altered,H)
    def test_partial_is_explicit_and_install_refused(self):
        self.data['reviews']['invalid']={'oops':True};write(self.store,self.data)
        r=self.server.with_name('new.py');r.write_bytes(ns['connector_code'](self.old,H))
        out=self.call(r,'get_training_progress')['target_dog_validation'];self.assertEqual(out['status'],'partial');self.assertEqual(out['invalid_rows'],1)
        with self.assertRaises(ValueError):ns['connector_install'](self.home,H)
        self.assertEqual(self.server.read_bytes(),self.old)
    def test_snapshot_race_rejected(self):
        r=self.server.with_name('new.py');r.write_bytes(ns['connector_code'](self.old,H))
        _,h=ns['connector_probe'](r)
        self.data['history'].append({'test':True});write(self.store,self.data)
        with self.assertRaisesRegex(ValueError,'snapshot changed'):ns['connector_verify_readback'](self.home,h)

if __name__=='__main__':unittest.main()
