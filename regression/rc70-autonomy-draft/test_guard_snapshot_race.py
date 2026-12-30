"""Demonstrate an exact RC70 transient status-file race with synthetic files.
No production access or audit retry. The failure code does not prove this was
what happened on the live host.
"""
import datetime, json, os, pathlib, sys, tempfile, time, types, unittest
from unittest.mock import patch
SOURCE = pathlib.Path(os.environ['BARKMONITOR_RC70_SOURCE']).resolve()
sys.path.insert(0,str(SOURCE))
import dashboard as d
try:
    from health_snapshot import read_health
except ImportError:
    sys.path.insert(0,str(pathlib.Path(__file__).resolve().parent.parent/'snapshot'))
    from health_snapshot import read_health

class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.home=pathlib.Path(self.tmp.name);self.live=self.home/'BarkPrint-Live';self.live.mkdir()
        self.original=self.home/'BarkMonitor';self.original.mkdir()
        (self.original/'retention-v05.json').write_text(json.dumps({'hold':True,'enabled':False}))
        run='20261229T010000Z-1234abcd';self.worker=self.live/'runs'/run/'v05-shadow-status.json';self.worker.parent.mkdir(parents=True)
        now=datetime.datetime.now(datetime.timezone.utc).isoformat()
        base=dict(run_id=run,pid=123,version=d.SR_STANDALONE_VERSION,mode=d.SR_STANDALONE_MODE,status='running',script_sha256=d.SR_STANDALONE_SHA,capture_sha256=d.SR_CAPTURE,model_sha256=d.SR_MODEL,reference_sha256=d.SR_REF,v04_evaluated=False,suppression=False,updated_utc=now,last_packet_utc=now)
        self.w=dict(run_id=run,pid=123,mode=d.SR_STANDALONE_MODE,state='running',model_sha256=d.SR_MODEL,reference_sha256=d.SR_REF,v04_evaluated=False,suppression=False,updated_utc=now,last_scored_utc=now,errors=0,dropped_blocks=0,audit_errors=0,audit_audio_missing=0)
        (self.live/'status.json').write_text(json.dumps(base));self.worker.write_text(json.dumps(self.w));self.manager=types.SimpleNamespace(home=self.home)
    def guard(self):return d.m67_guard(self.manager,time.monotonic()+30)
    def test_atomic_replacement_can_abort_exact_guard_even_with_healthy_files(self):
        self.guard();old=self.worker.read_bytes();new=self.worker.with_suffix('.tmp');new.write_bytes(old)
        original_open=os.open;occurred=[]
        def open_and_replace(path,*args,**kwargs):
            fd=original_open(path,*args,**kwargs)
            if pathlib.Path(path).name==self.worker.name and not occurred:
                os.replace(new,self.worker);occurred.append(os.fstat(fd).st_nlink)
            return fd
        with patch.object(os,'open',side_effect=open_and_replace):
            with self.assertRaisesRegex(ValueError,'Recorder health gate failed'):self.guard()
        self.assertEqual(occurred,[0]);self.assertEqual(self.worker.read_bytes(),old)
        self.guard() # same healthy logical state, new atomic file generation
    def test_candidate_reacquires_healthy_replaced_snapshot(self):
        self.guard();replacement=self.worker.with_suffix('.tmp');replacement.write_bytes(self.worker.read_bytes())
        original_open=os.open;occurred=[];original_read=d.sr_read
        def open_and_replace(path,*args,**kwargs):
            fd=original_open(path,*args,**kwargs)
            if pathlib.Path(path).name==self.worker.name and not occurred:
                os.replace(replacement,self.worker);occurred.append(os.fstat(fd).st_nlink)
            return fd
        def local_read(root,relative,limit):
            if pathlib.Path(root)==self.live:return read_health(root,relative,limit)
            return original_read(root,relative,limit)
        with patch.object(d,'sr_read',side_effect=local_read),patch.object(os,'open',side_effect=open_and_replace):self.guard()
        self.assertEqual(occurred,[0])
    def test_candidate_preserves_real_error_and_protection_gates(self):
        original_read=d.sr_read
        def local_read(root,relative,limit):
            if pathlib.Path(root)==self.live:return read_health(root,relative,limit)
            return original_read(root,relative,limit)
        with patch.object(d,'sr_read',side_effect=local_read):
            self.guard()
            self.w['errors']=1;self.worker.write_text(json.dumps(self.w))
            with self.assertRaisesRegex(ValueError,'Recorder health gate failed'):self.guard()
            self.w['errors']=0;self.worker.write_text(json.dumps(self.w))
            (self.original/'retention-v05.json').write_text(json.dumps({'hold':False,'enabled':False}))
            with self.assertRaises(ValueError):self.guard()
    def test_real_error_is_rejected(self):
        self.w['errors']=1;self.worker.write_text(json.dumps(self.w))
        with self.assertRaisesRegex(ValueError,'Recorder health gate failed'):self.guard()
    def test_real_protection_change_is_rejected(self):
        (self.original/'retention-v05.json').write_text(json.dumps({'hold':False,'enabled':False}))
        with self.assertRaises(ValueError):self.guard()
if __name__=='__main__':unittest.main()
