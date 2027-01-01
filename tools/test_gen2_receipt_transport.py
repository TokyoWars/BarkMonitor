import subprocess,types,unittest
from pathlib import Path
from unittest.mock import patch
import gen2_receipt_transport as transport
import gen2_signed_fetch_stage as bridge

class TransportTests(unittest.TestCase):
    def setUp(self):self.calls=[];self.commit='a'*40;self.data=[b'{}',b'sig']
    def fake_run(self,cmd,**kw):
        self.calls.append((cmd,kw))
        if 'fetch' in cmd:raw=b''
        elif 'rev-parse' in cmd:raw=(self.commit+'\n').encode()
        elif 'cat-file' in cmd:
            i=0 if cmd[-1].endswith('.json') else 1;raw=(str(len(self.data[i]))+'\n').encode()
        elif 'show' in cmd:
            i=0 if cmd[-1].endswith('.json') else 1;raw=self.data[i]
        else:raise AssertionError(cmd)
        return types.SimpleNamespace(stdout=raw)
    def test_fetch_is_fixed_and_bounded(self):
        self.assertEqual(transport.fetch('/Users/test',runner=self.fake_run),(b'{}',b'sig'))
        commands=[x[0] for x in self.calls]
        self.assertIn(transport.URL,commands[0]);self.assertIn('+'+transport.BRANCH+':'+transport.REF,commands[0])
        for cmd,kw in self.calls:
            self.assertIn('core.hooksPath=/dev/null',cmd);self.assertEqual(kw['env']['GIT_TERMINAL_PROMPT'],'0')
        self.assertTrue(all(self.commit in cmd[-1] for cmd in commands[2:]))
    def test_invalid_commit_rejected(self):
        self.commit='branch'
        with self.assertRaises(ValueError):transport.fetch('/Users/test',runner=self.fake_run)
    def test_oversized_receipt_rejected(self):
        self.data[0]=b'x'*8193
        with self.assertRaises(ValueError):transport.fetch('/Users/test',runner=self.fake_run)
    def test_failed_fetch_does_not_stage(self):
        lock=types.SimpleNamespace(assert_held=lambda:None)
        with patch.object(bridge,'fetch',side_effect=ValueError('no receipt')),patch.object(bridge,'authenticated_stage') as stage:
            with self.assertRaises(ValueError):bridge.fetch_and_stage(home=Path('/x'),release=None,lock=lock,grant_root=None,now=1,commit='a'*40,package_raw=b'',expected_active='x',reconstruct=None,rc72_source=b'',source_dir=Path('/x'))
            stage.assert_not_called()
if __name__=='__main__':unittest.main()
