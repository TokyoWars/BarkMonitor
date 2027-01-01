import json,unittest
from gen2_ci_api import fetch_run,API,MAX_BYTES
class Response:
    def __init__(self,raw,status=200):self.raw=raw;self.status=status
    def __enter__(self):return self
    def __exit__(self,*args):pass
    def read(self,n):return self.raw[:n]
class Opener:
    def __init__(self,raw,status=200):self.raw=raw;self.status=status;self.request=None
    def open(self,req,timeout):self.request=req;return Response(self.raw,self.status)
class Tests(unittest.TestCase):
    def test_fixed_url_and_token_not_in_url(self):
        op=Opener(b'{"id":123}');self.assertEqual(fetch_run(123,'ghs_example',opener=op)['id'],123)
        self.assertEqual(op.request.full_url,API+'123');self.assertNotIn('ghs_example',op.request.full_url)
    def test_failed_and_oversized_response(self):
        for op in (Opener(b'{}',403),Opener(b'x'*(MAX_BYTES+1)),Opener(b'{"id":456}'),Opener(b'{"id":123,"id":123}')):
            with self.subTest(raw=op.raw[:20]),self.assertRaises(ValueError):fetch_run(123,'abc',opener=op)
    def test_bad_run_or_token(self):
        for run,token in ((True,'abc'),(-1,'abc'),(1,'a\nb'),(1,'')):
            with self.assertRaises(ValueError):fetch_run(run,token,opener=Opener(b'{}'))
if __name__=='__main__':unittest.main()
