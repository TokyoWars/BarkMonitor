import hashlib,io,json,unittest,wave
import numpy as np
import dashboard as d
import historical_worker as h
from test_rc19_history import HistoricalTests

class ActiveTests(HistoricalTests):
    def test_active_queue_and_separate_labels(self):
        for j in range(24):
            b=io.BytesIO()
            with wave.open(b,'wb') as w:
                w.setnchannels(1);w.setsampwidth(2);w.setframerate(48000);w.writeframes((np.sin(np.arange(240000)*(.03+j*.0001))*2000).astype('<i2').tobytes())
            self.clip(1000+j*100,b.getvalue())
        self.prepare();self.assertEqual(self.replay()['state'],'completed')
        a=d.rc20_aggregate(self.home);self.assertEqual(a['historical']['completed'],24);self.assertEqual(a['errors'],[])
        dv=d.DogValidation(self.root,self.home/'BarkPrint-Live');q=dv.queue(0,5000,mode='active_historical')
        self.assertEqual(len(q['items']),20)
        ticket=q['items'][0]['ticket']
        with wave.open(io.BytesIO(dv.excerpt(ticket)),'rb') as w:self.assertEqual(w.getnframes(),144000)
        x=dv.save({'ticket':ticket,'active_label':'O'})
        self.assertEqual(x['active_learning']['counts']['O'],1)
        self.assertEqual(dv.save({'ticket':ticket,'active_label':'O'}),x)
        with self.assertRaises(ValueError):dv.save({'ticket':ticket,'active_label':'T'})
        self.assertFalse((self.root/d.VALIDATION_FILE).exists())
        a=d.rc20_aggregate(self.home);self.assertEqual(a['active_learning']['counts']['O'],1)
        self.assertEqual(a['errors'],[])
        self.assertNotIn('labels',a['active_learning'])
        q2=dv.queue(0,5000,mode='active_historical')
        self.assertNotIn(q['items'][0]['start'],[r['start'] for r in q2['items']])
        for p,raw in self.originals.items():self.assertEqual(p.read_bytes(),raw)
    def test_running_guard(self):
        self.prepare()
        dv=d.DogValidation(self.root,self.home/'BarkPrint-Live')
        with self.assertRaises(ValueError):dv.queue(0,5000,mode='active_historical')
    def test_malformed_aggregate_rejected(self):
        self.clip(1000);self.prepare();self.replay()
        r=json.loads((self.dev/h.REPORT_NAME).read_text())
        r['window_categories']['injected']=1
        d.atomic_json(self.dev/h.REPORT_NAME,r)
        self.assertEqual(d.rc20_aggregate(self.home)['historical']['state'],'unavailable')
if __name__=='__main__':unittest.main()
