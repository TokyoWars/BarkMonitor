"""Regression tests based on actual RC16 source, synthetic audio and fake review store only."""
import ast,bisect,collections,datetime as dt,hashlib,io,json,math,os,pathlib,re,secrets,stat,tempfile,threading,time,unittest,wave
from pathlib import Path
HERE=Path(__file__).resolve().parent
def namespace():
    tree=ast.parse((HERE/'dashboard.py').read_text())
    names={'V_LABELS','VALIDATION_FILE','V_SHA','V_ORIG','V_LIVE','V_MAX_WAV','V_FRESH_START','V_SOUND_TAGS','V_SOUND_PREFIX','SR_RUN','SR_MODEL','SR_REF','SR_BASE','SR_CUTOFF','SR_LIMIT','SR_AUDIO_ID','SR_AUDIO_BYTES','UTC','SR_STANDALONE_SHA','SR_STANDALONE_MODE','SR_STANDALONE_VERSION','SR_CAPTURE','_sr_pair_legacy','_sr_health_legacy'}
    funcs={'atomic_json','iso','merge','v_safe','v_read','v_number','v_check_sound_events','v_key','v_labels','v_write','v_summary','sr_read','sr_json','sr_epoch','sr_num','sr_pair','sr_health','sr18_base','standalone_index','sr_reserved','sr_audio_link'}
    decl=[]
    for n in tree.body:
        if isinstance(n,ast.Assign) and any(isinstance(x,ast.Name) and x.id in names for x in n.targets):decl.append(n)
        elif isinstance(n,ast.FunctionDef) and n.name in funcs:decl.append(n)
        elif isinstance(n,ast.ClassDef) and n.name in ('ShadowIndex','DogValidation'):decl.append(n)
    ns=globals().copy();exec(compile(ast.Module(body=decl,type_ignores=[]),'dashboard.py','exec'),ns)
    return ns

class SuggestedTests(unittest.TestCase):
    def setUp(self):
        self.n=namespace();self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.live=self.root/'live';self.data=self.root/'data';self.data.mkdir();self.run='20261219T010000Z-11223344';self.path=self.live/'runs'/self.run;self.path.mkdir(parents=True)
        self.base=self.n['SR_CUTOFF']+100000
        self.blocks=[];self.rows={};self.originals={}
        self.make(1,.18);self.make(2,.42,both=True);self.make(3,.65);self.make(4,None)
        self.write_index()
        self.dv=self.n['DogValidation'](self.data,self.live);self.dv.inventory=lambda force=False:self.rows;self.dv.shadow_index=lambda:self.index;self.dv.health=lambda:{}
    def tearDown(self):self.tmp.cleanup()
    def write_index(self):
        n=self.n;self.path.joinpath('report.json').write_text(json.dumps({'run_id':self.run,'pid':33,'script_sha256':n['SR_BASE'],'reference_sha256':n['SR_REF']}))
        self.path.joinpath('v05-shadow-status.json').write_text(json.dumps({'run_id':self.run,'pid':33,'model_sha256':n['SR_MODEL'],'reference_sha256':n['SR_REF'],'mode':'audio_linked_live_shadow','suppression':False}))
        self.path.joinpath('v05-shadow-blocks.jsonl').write_text(''.join(json.dumps(b)+'\n' for b in sorted(self.blocks,key=lambda b:b['block_end_frame'])))
        self.index=n['ShadowIndex'](self.live)
        self.assertEqual(self.index.errors,[])
    def make(self,i,margin,both=False):
        # Real original PCM WAV; each example differs. Same-run valid saved link.
        end=self.base+i*300;frame=192000+i*96000;name=f'shadow-audio/2026-12-19/shadow-0-{frame}.wav';p=self.path/name;p.parent.mkdir(parents=True,exist_ok=True)
        pcm=i.to_bytes(2,'little')*192000
        with wave.open(str(p),'wb') as w:w.setnchannels(1);w.setsampwidth(2);w.setframerate(48000);w.writeframes(pcm)
        raw=p.read_bytes();h=hashlib.sha256(raw).hexdigest();cid=self.run+'/'+name;self.originals[cid]=raw
        q={'frame':frame-48000,'epoch_approx':end-1,'duration_seconds':.5,'v04_strong':both,'v05_strong':True}
        if margin is not None:q['v05_margin']=margin
        windows=[q]
        if both:windows.append(dict(q,frame=frame-72000,epoch_approx=end-1.5,v04_strong=False,v05_margin=.17))
        self.blocks.append({'block_end_utc':self.n['iso'](end),'block_end_frame':frame,'segment':0,'v05_only':1,'v04_only':0,'both':int(both),'windows':windows,
                            'shadow_audio':{'path':name,'sha256':h,'start':end-4,'end':end,'bytes':len(raw),'frames':192000}})
        self.rows[cid]={'id':cid,'sha256':h,'start':end-4,'end':end,'source':'shadow','category':'shadow','matches':[],'strong_windows':0,'disjoint_windows':0,'original_overlap':False,'live_overlap':False}
        return cid
    def queue(self,mode='suggested',limit=12):return self.dv.queue(self.base,self.base+3000,limit=limit,mode=mode)['items']
    def test_ranked_and_same_run(self):
        q=self.queue();self.assertEqual([r['suggestion']['margin'] for r in q],[.65,.42,.18])
        self.assertTrue(q[1]['suggestion']['both_strong'])
        self.assertTrue(all(r['excerpt'].startswith('/validation-excerpt/') for r in q))
        row=next(iter(self.rows.values()));self.assertIsNone(self.index.suggestion(dict(row,id='20261218T010000Z-11223344/'+row['id'].split('/',1)[1])))
        self.assertEqual(self.index.suggestion(row)['offset_seconds'],3)
    def test_excerpt_original_and_ticket(self):
        r=self.queue()[0];ticket=r['ticket'];raw=self.dv.audio(ticket);preview=self.dv.excerpt(ticket)
        self.assertEqual(raw,preview)
        with wave.open(io.BytesIO(preview),'rb') as w:self.assertEqual(w.getnframes(),192000)
        self.assertRaises(ValueError,self.dv.excerpt,'not-a-ticket')
        orig=self.dv.ticket(ticket)['id'];self.assertEqual((self.live/'runs'/orig).read_bytes(),self.originals[orig])
    def test_long_original_excerpt_is_bounded_and_original_preserved(self):
        old=next(iter(self.rows.values()));a=old['start']-5;b=old['end']+5
        path=self.path/'audio/2026-12-19/candidate-1.wav';path.parent.mkdir(parents=True,exist_ok=True)
        pcm=b'\x34\x12'*round((b-a)*48000)
        with wave.open(str(path),'wb') as w:w.setnchannels(1);w.setsampwidth(2);w.setframerate(48000);w.writeframes(pcm)
        raw=path.read_bytes();rid=self.run+'/audio/2026-12-19/candidate-1.wav'
        self.rows={rid:dict(old,id=rid,source='live',category='single',start=a,end=b,sha256=hashlib.sha256(raw).hexdigest())}
        r=self.queue()[0];self.assertEqual(r['seconds'],14)
        self.assertEqual(r['suggestion']['offset_seconds'],8)
        with wave.open(io.BytesIO(self.dv.excerpt(r['ticket'])),'rb') as w:self.assertEqual(w.getnframes(),192000)
        self.assertEqual(path.read_bytes(),raw)
    def test_yes_no_unsure_and_provenance(self):
        q=self.queue()
        for r,decision,reason in zip(q,['yes','no','unsure'],['','other_dog','']):
            payload={'ticket':r['ticket'],'decision':decision,'reason':reason};self.dv.save(payload);self.dv.save(payload)
        d=self.n['v_labels'](self.data)
        self.assertEqual(len(d['history']),3)
        p={v['provenance']['suggested_decision']:v for v in d['reviews'].values()}
        self.assertEqual(p['yes']['label'],'T');self.assertEqual(p['no']['label'],'U');self.assertEqual(p['unsure']['label'],'U')
        self.assertEqual(p['no']['provenance']['suggested_reason'],'other_dog')
        self.assertFalse(p['yes']['notes'].startswith(self.n['V_SOUND_PREFIX']))
        for k in ('yes','no','unsure'):self.assertEqual(p[k]['provenance']['queue_mode'],'suggested')
        self.assertEqual(self.n['v_summary'](d)['suggested_decisions'],{'yes':1,'no':1,'unsure':1})
        self.assertEqual(self.queue(),[])
        self.assertEqual(self.n['v_summary'](d)['cohorts']['dashboard'],{})
    def test_no_cannot_claim_clip_is_negative_and_retry_conflict(self):
        t=self.queue()[0]['ticket']
        with self.assertRaises(ValueError):self.dv.save({'ticket':t,'label':'N','notes':''})
        with self.assertRaises(ValueError):self.dv.save({'ticket':t,'decision':'yes','reason':'aircraft'})
        self.dv.save({'ticket':t,'decision':'no','reason':'aircraft'})
        with self.assertRaises(ValueError):self.dv.save({'ticket':t,'decision':'yes','reason':''})
    def test_hash_failure(self):
        t=self.queue()[0]['ticket'];rid=self.dv.ticket(t)['id'];p=self.live/'runs'/rid;raw=p.read_bytes();p.write_bytes(raw[:-1]+bytes([raw[-1]^1]))
        self.assertRaises(ValueError,self.dv.excerpt,t)
        self.assertRaises(ValueError,self.dv.save,{'ticket':t,'decision':'yes','reason':''})
        self.assertEqual(self.n['v_labels'](self.data)['reviews'],{})
    def test_existing_modes_preserved(self):
        self.assertEqual(self.queue('balanced'),[])
        self.assertEqual(self.queue('priority'),[])
        self.assertEqual(self.queue('audit'),[])
        self.assertEqual(self.queue('independent'),[])
        old=self.queue('disagreement');self.assertEqual(len(old),4)
        self.assertTrue(all('suggestion' not in r and 'excerpt' not in r for r in old))
        self.assertRaises(ValueError,self.dv.excerpt,old[0]['ticket'])
        self.dv.save({'ticket':old[0]['ticket'],'label':'N','notes':'verified no barking'})
        self.assertEqual(self.n['v_labels'](self.data)['reviews'][self.n['v_key'](self.dv.ticket(old[0]['ticket']))]['label'],'N')
    def test_reserved_nearby_excluded(self):
        top=max(self.rows.values(),key=lambda r:r['start'] if r['start']<self.base+1199 else -1); a=top['start']
        # Reserved audit group does not need a score and is excluded before ranking.
        for j in range(1,100):
            rid=f'{self.run}/audio/2026-12-19/audit-{j}.wav'
            audit=dict(top,id=rid,sha256='1'*64,start=a-3,end=a+7,source='audit',category='audit')
            if self.n['sr_reserved'](audit):break
        else:self.fail('no reserved audit fixture')
        self.rows[rid]=audit
        self.assertTrue(all(r['start']!=a for r in self.queue()))
    def test_frozen_replay_excludes_all_assisted_answers(self):
        tree=ast.parse((HERE/'dashboard.py').read_text());e=next(ast.literal_eval(n.value) for n in tree.body if isinstance(n,ast.Assign) and any(isinstance(x,ast.Name) and x.id=='AI_EVAL_CODE' for x in n.targets))
        ns={'dt':dt,'collections':collections};exec(e,ns)
        row={'id':'fixture','category':'original','start':ns['EVAL_CUTOFF']+200,'end':ns['EVAL_CUTOFF']+210,'sha256':'a'*64,'label':'T','provenance':{'queue_mode':'suggested'}}
        row2=dict(row,id='fixture2',sha256='b'*64,label='U')
        selected,excluded=ns['eval_select']({'reviews':{'a':row,'b':row2}},[])
        self.assertEqual(selected,[]);self.assertEqual(excluded,{'ai_suggested_development':2})
    def test_malformed_margin_not_used_but_disagreement_still_works(self):
        self.blocks[2]['windows'][0]['v05_margin']='not a number';self.write_index()
        self.assertEqual([r['suggestion']['margin'] for r in self.queue()],[.42,.18])
        self.assertEqual(len(self.queue('disagreement')),4)
if __name__=='__main__':unittest.main()
