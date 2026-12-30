import base64,gzip,hashlib,unittest,zlib
from recover_capture_source import contains_pin,bounded_inflate,SOURCE_RE,MAX
class RecoverTests(unittest.TestCase):
    def setUp(self):
        self.raw=b'print("fixture recorder")\n';self.sha=hashlib.sha256(self.raw).hexdigest()
    def test_exact_raw(self):self.assertEqual(contains_pin(self.raw,self.sha),'exact_raw')
    def test_exact_gzip_literal(self):
        b=base64.b64encode(gzip.compress(self.raw))
        self.assertEqual(contains_pin(b'x='+repr(b).encode(),self.sha),'exact_encoded_literal')
    def test_exact_literal(self):
        self.assertEqual(contains_pin(b'x='+repr(self.raw).encode(),self.sha),'exact_literal')
    def test_encoded_raw(self):
        self.assertEqual(contains_pin(base64.b64encode(self.raw),self.sha),'exact_encoded')
    def test_wrong_pin(self):self.assertIsNone(contains_pin(self.raw,b'a'*64))
    def test_bomb_is_rejected(self):self.assertIsNone(bounded_inflate(zlib.compress(b'x'*(MAX+1))))
    def test_trailing_bytes_rejected(self):self.assertIsNone(bounded_inflate(zlib.compress(self.raw)+b'garbage'))
    def test_exclude_data_files(self):
        for p in ('data/private.wav','labels/standalone_live.json','foo/standalone_live.py.backup'):
            self.assertIsNone(SOURCE_RE.search(p))
