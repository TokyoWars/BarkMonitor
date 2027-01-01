import hashlib
import json
import math
import struct
import tempfile
import unittest
import wave
from pathlib import Path

import fresh_experiment as f

class FreshExperimentTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.home=Path(self.temp.name);self.dev=self.home/'BarkPrint-Development';self.dev.mkdir()

    def test_verified_excerpt_fit_is_research_only_and_group_separated(self):
        labels={}
        # Select run IDs that produce examples in both partitions and classes.
        selected=[]
        for i in range(1000):
            group='20270101T%06dZ-%08x'%(i,i)
            is_test=int(hashlib.sha256(('gen2-research-v1:'+group).encode()).hexdigest(),16)%5==0
            if sum(test==is_test for _,test in selected)<4:selected.append((group,is_test))
            if len(selected)==8:break
        for i,(group,is_test) in enumerate(selected):
            rel=group+'/audio/%d.wav'%i;path=self.home/'BarkPrint-Live'/'runs'/rel;path.parent.mkdir(parents=True,exist_ok=True)
            with wave.open(str(path),'wb') as w:
                w.setparams((1,2,48000,0,'NONE','not compressed'))
                w.writeframes(b''.join(struct.pack('<h',int(9000*math.sin((i+1)*j/30))) for j in range(24000)))
            labels[str(i)]={'id':rel,'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'label':'T' if i%2 else 'N','excerpt_start_frame':0,'excerpt_end_frame':24000}
        for name in f.STORES:(self.dev/name).write_text(json.dumps({'labels':labels}))
        report,model=f.run(self.home)
        self.assertEqual(report['state'],'research_fit_complete')
        self.assertFalse(report['holdout_is_independent']);self.assertFalse(model['production_ready'])
        train={x[0].split('/')[0] for x in model['train_members']}
        hold={x[0].split('/')[0] for x in model['holdout_members']}
        self.assertFalse(train & hold)

    def test_conflicting_exact_labels_are_not_used(self):
        sha='a'*64;common={'id':'20270101T000000Z-12345678/audio/a.wav','sha256':sha,'excerpt_start_frame':0,'excerpt_end_frame':24000}
        for name in f.STORES:(self.dev/name).write_text(json.dumps({'labels':{'1':dict(common,label='T'),'2':dict(common,label='N')}}))
        report,model=f.run(self.home)
        self.assertEqual(report['state'],'insufficient_data');self.assertEqual(report['counts'].get('verified_examples',0),0);self.assertIsNone(model)

    def test_mismatched_audio_hash_is_excluded(self):
        group='20270101T000000Z-12345678';rel=group+'/audio/a.wav'
        path=self.home/'BarkPrint-Live'/'runs'/rel;path.parent.mkdir(parents=True)
        path.write_bytes(b'not the claimed sound')
        row={'id':rel,'sha256':'a'*64,'label':'T','excerpt_start_frame':0,'excerpt_end_frame':24000}
        for name in f.STORES:(self.dev/name).write_text(json.dumps({'labels':{'1':row}}))
        report,model=f.run(self.home)
        self.assertEqual(report['counts']['unavailable_or_invalid_audio'],1);self.assertIsNone(model)

    def test_private_output_does_not_overwrite(self):
        p=f.save_private(self.home,{'state':'test'},{'production_ready':False})
        q=f.save_private(self.home,{'state':'test'},{'production_ready':False})
        self.assertNotEqual(p,q);self.assertEqual(p.stat().st_mode & 0o777,0o700)
        self.assertEqual((p/'model.json').stat().st_mode & 0o777,0o600)

    def test_recheck_and_same_audio_in_other_store_are_excluded(self):
        common={'id':'20270101T000000Z-12345678/audio/a.wav','sha256':'a'*64,'label':'T','excerpt_start_frame':0,'excerpt_end_frame':24000}
        (self.dev/f.STORES[0]).write_text(json.dumps({'labels':{'active':common}}))
        (self.dev/f.STORES[1]).write_text(json.dumps({'labels':{'recheck37|reserved':common}}))
        report,model=f.run(self.home)
        self.assertEqual(report['counts']['reserved_recheck_excluded'],2)
        self.assertEqual(report['counts'].get('verified_examples',0),0)
        self.assertIsNone(model)

    def test_verified_audio_can_be_reused_at_hash_budget_limit(self):
        group='20270101T000000Z-12345678';rel=group+'/audio/a.wav'
        path=self.home/'BarkPrint-Live'/'runs'/rel;path.parent.mkdir(parents=True)
        with wave.open(str(path),'wb') as w:
            w.setparams((1,2,48000,0,'NONE','not compressed'))
            w.writeframes(b''.join(struct.pack('<h',int(9000*math.sin(j/30))) for j in range(48000)))
        raw=path.read_bytes();sha=hashlib.sha256(raw).hexdigest()
        labels={str(i):{'id':rel,'sha256':sha,'label':'T','excerpt_start_frame':i*24000,'excerpt_end_frame':(i+1)*24000} for i in (0,1)}
        (self.dev/f.STORES[0]).write_text(json.dumps({'labels':labels}))
        (self.dev/f.STORES[1]).write_text(json.dumps({'labels':{}}))
        report,_=f.run(self.home,byte_limit=len(raw))
        self.assertEqual(report['counts']['verified_examples'],2)
        self.assertEqual(report['audio_bytes_read'],len(raw))

if __name__=='__main__':unittest.main()
