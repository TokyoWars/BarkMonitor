import json,os,pathlib,tempfile,unittest
from unittest.mock import patch
from health_snapshot import read_health,ATTEMPTS,MAX_STATUS_BYTES

class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=pathlib.Path(self.tmp.name);self.p=self.root/'status.json';self.p.write_bytes(b'{"test":"initial"}')
    def test_normal(self):self.assertEqual(read_health(self.root,'status.json',MAX_STATUS_BYTES),self.p.read_bytes())
    def test_atomic_replacement_reacquires_new_bytes(self):
        replacement=self.root/'next';replacement.write_bytes(b'{"test":"new"}');real=os.open;calls=[]
        def open_and_replace(path,*a,**kw):
            fd=real(path,*a,**kw)
            if pathlib.Path(path).name=='status.json' and not calls:
                os.replace(replacement,self.p);calls.append(os.fstat(fd).st_nlink)
            return fd
        with patch.object(os,'open',side_effect=open_and_replace):
            self.assertEqual(read_health(self.root,'status.json',MAX_STATUS_BYTES),b'{"test":"new"}')
        self.assertEqual(calls,[0])
    def test_repeated_atomic_replacement_fails_closed(self):
        real=os.open;calls=[]
        def open_and_replace(path,*a,**kw):
            fd=real(path,*a,**kw)
            if pathlib.Path(path).name=='status.json':
                replacement=self.root/'next';replacement.write_bytes(b'{"generation":'+str(len(calls)).encode()+b'}');os.replace(replacement,self.p);calls.append(1)
            return fd
        with patch.object(os,'open',side_effect=open_and_replace):
            with self.assertRaisesRegex(ValueError,'changed repeatedly'):read_health(self.root,'status.json',MAX_STATUS_BYTES)
        self.assertEqual(len(calls),ATTEMPTS)
    def test_reject_other_path(self):
        with self.assertRaises(ValueError):read_health(self.root,'other.json',MAX_STATUS_BYTES)
    def test_reject_link(self):
        os.link(self.p,self.root/'hardlink')
        with self.assertRaises(ValueError):read_health(self.root,'status.json',MAX_STATUS_BYTES)
    def test_reject_symlink(self):
        self.p.rename(self.root/'target');self.p.symlink_to(self.root/'target')
        with self.assertRaises(OSError):read_health(self.root,'status.json',MAX_STATUS_BYTES)
    def test_reject_oversize(self):
        self.p.write_bytes(b'x'*(MAX_STATUS_BYTES+1))
        with self.assertRaises(ValueError):read_health(self.root,'status.json',MAX_STATUS_BYTES)
    def test_reject_caller_bound(self):
        with self.assertRaises(ValueError):read_health(self.root,'status.json',1)
    def test_reject_in_place_mutation(self):
        real=os.fstat;called=[]
        def stat_after_change(fd):
            result=real(fd)
            if not called:
                self.p.write_bytes(b'{"changed":1}')
                called.append(True)
            return result
        with patch.object(os,'fstat',side_effect=stat_after_change):
            with self.assertRaises(ValueError):read_health(self.root,'status.json',MAX_STATUS_BYTES)
    def test_alternate_fixed_path(self):
        p=self.root/'runs'/'20261229T010000Z-1234abcd'/'v05-shadow-status.json';p.parent.mkdir(parents=True);p.write_bytes(b'{}')
        self.assertEqual(read_health(self.root,'runs/20261229T010000Z-1234abcd/v05-shadow-status.json',MAX_STATUS_BYTES),b'{}')
if __name__=='__main__':unittest.main()
