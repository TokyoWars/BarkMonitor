"""Exact RC17->RC18 connector upgrade with mocked historical and standalone status."""
import ast,collections,datetime as dt,hashlib,json,math,os,pathlib,re,stat,subprocess,sys,tempfile,time,unittest
from unittest.mock import patch
from test_rc16_suggested import namespace
HERE=pathlib.Path(__file__).resolve().parent
source=(HERE/'dashboard.py').read_text();tree=ast.parse(source)
names={'CONNECTOR_ANCHOR','CONNECTOR_NEW','CONNECTOR_BIND','CONNECTOR_MARKER','RC17_READBACK_NEW','RC18_HELPER_OLD','RC18_COMBINED','RC18_READBACK','SR_CONNECTOR_HELPER','RC20_READBACK_APPEND','RC20_HISTORY_FILE','RC20_ACTIVE_FILE','RC20_ALGORITHM','RC20_COUNTS','RC21_READBACK_APPEND','RC22_READBACK_APPEND','RC23_READBACK_APPEND','RC24_READBACK_APPEND','RC25_READBACK_APPEND'}
funcs={'connector_code','connector_probe','connector_verify_readback','connector_catalog_verified','connector_install','connector_status','rc20_aggregate','rc20_fields','rc21_candidate','rc22_sensitivity','rc23_crossval','rc24_compare','rc25_paired'}
nodes=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in funcs or isinstance(n,ast.Assign) and any(isinstance(x,ast.Name) and x.id in names for x in n.targets)]
ns=namespace();ns.update(ast=ast,sys=sys,subprocess=subprocess,tempfile=tempfile,stat=stat)
exec(compile(ast.Module(body=nodes,type_ignores=[]),'dashboard.py','exec'),ns)
def write(p,obj):p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(obj))
class ConnectorTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.home=pathlib.Path(self.tmp.name);self.env=patch.dict(os.environ,HOME=str(self.home));self.env.start()
        cid='20261219T120000Z-12345678/shadow-audio/2026-12-19/shadow-0-192000.wav';h='a'*64
        r=dict(id=cid,sha256=h,start=1797700000.,end=1797700004.,label='T',notes='',origin='dashboard',saved_utc='2026-12-19T21:00:00Z',source='shadow',category='shadow',strong_windows=0,disjoint_windows=0,original_overlap=False,live_overlap=False,provenance=dict(queue_mode='suggested',suggested_decision='yes',suggested_reason=''))
        write(self.home/'BarkMonitor'/'target-dog-validation-v1.json',{'schema':1,'reviews':{cid+'|'+h:r},'history':[]})
        self.base=self.home/'BarkPrint-Live';self.run='20261219T120000Z-12345678';self.stamp=dt.datetime.now(dt.timezone.utc).isoformat()
        self.status=dict(run_id=self.run,pid=123,script_sha256=ns['SR_BASE'],reference_sha256=ns['SR_REF'],capture_sha256=ns['SR_CAPTURE'],updated_utc=self.stamp,last_packet_utc=self.stamp,status='running')
        self.worker=dict(run_id=self.run,pid=123,model_sha256=ns['SR_MODEL'],reference_sha256=ns['SR_REF'],mode='audio_linked_live_shadow',suppression=False,identity_validated=False,state='running',updated_utc=self.stamp,last_scored_utc=self.stamp)
        self.write_health()
        (self.home/'BarkPrint-Development').mkdir()
        stub="""import json,re,sys
from pathlib import Path
EMPTY={'type':'object','properties':{},'additionalProperties':False}
def health():return {'recent_status':True,'latest_session':'apple-session'}
def _bp_health():return json.loads((Path.home()/'BarkPrint-Live'/'status.json').read_text())
def training():return {'old_report':True}
TOOLS={'get_training_progress':('Training',EMPTY,training),'get_system_health':('Health',EMPTY,health)}
"""
        stub+=ns['CONNECTOR_MARKER']+ns['RC18_HELPER_OLD']+'\n# END v0.5 aggregate diagnostic adapter (RC13)\n'+ns['CONNECTOR_NEW']+ns['CONNECTOR_BIND']+'\n'+ns['RC17_READBACK_NEW']+'\n'
        stub+="""
for line in sys.stdin:
    m=json.loads(line);params=m.get('params',{})
    if m['method']=='tools/list':r={'tools':[{'name':k,'description':v[0],'inputSchema':v[1]} for k,v in TOOLS.items()]}
    else:r={'content':[{'type':'text','text':json.dumps(TOOLS[params['name']][2](**params.get('arguments',{})))}],'isError':False}
    print(json.dumps({'jsonrpc':'2.0','id':m['id'],'result':r}))
"""
        self.server=self.home/'BarkMonitor-App'/'barkmonitor-plugin'/'server.py';self.server.parent.mkdir(parents=True);self.server.write_text(stub);self.before=self.server.read_bytes()
    def write_health(self):
        write(self.base/'status.json',self.status);write(self.base/'runs'/self.run/'report.json',self.status);write(self.base/'runs'/self.run/'v05-shadow-status.json',self.worker)
    def tearDown(self):self.env.stop();self.tmp.cleanup()
    def test_exact_upgrade_and_independent_health(self):
        t,h=ns['connector_probe'](self.server);self.assertTrue(h['barkprint']['v05_shadow']['fresh_running_report'])
        outcome=ns['connector_install'](self.home,ns['SR_CONNECTOR_HELPER']);self.assertEqual(outcome['state'],'complete')
        new,health=ns['connector_probe'](self.server);self.assertEqual(t,new);self.assertEqual(health['barkprint']['v05_shadow']['diagnostics_adapter'],'rc18')
        self.status.update(script_sha256=ns['SR_STANDALONE_SHA'],version=ns['SR_STANDALONE_VERSION'],mode=ns['SR_STANDALONE_MODE'],model_sha256=ns['SR_MODEL'],suppression=False,v04_evaluated=False)
        self.worker.update(mode=ns['SR_STANDALONE_MODE'],v04_evaluated=False,v05_strong_windows=10,scored_blocks=20)
        self.write_health();new,h=ns['connector_probe'](self.server);w=h['barkprint']['v05_shadow']
        self.assertTrue(w['fresh_running_report']);self.assertEqual(w['v05_strong_windows'],10);self.assertFalse(w['v04_evaluated']);self.assertNotIn('v05_only_strong_windows',w)
        self.assertEqual(h['rc17_readback_probe']['suggested_decisions'],{'yes':1,'no':0,'unsure':0})
    def test_unknown_prior_connector_refused(self):
        with self.assertRaises(ValueError):ns['connector_code'](self.before.replace(b'Invalid pagination',b'altered validation'),ns['SR_CONNECTOR_HELPER'])
    def test_post_install_probe_failure_restores_prior(self):
        calls=0
        def probe(p):
            nonlocal calls
            calls+=1;t,h=ns['connector_probe'](p)
            if calls==3:h['barkprint']['v05_shadow']['diagnostics_adapter']='wrong'
            return t,h
        with self.assertRaises(RuntimeError):ns['connector_install'](self.home,ns['SR_CONNECTOR_HELPER'],probe)
        self.assertEqual(self.server.read_bytes(),self.before)
if __name__=='__main__':unittest.main()
