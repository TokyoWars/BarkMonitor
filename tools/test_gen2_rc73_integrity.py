import hashlib,os,unittest
from pathlib import Path
import gen2_build_rc73_candidate as builder
from gen2_rc73_integrity import verify_candidate

HERE=Path(__file__).parent
BASE=Path(os.environ['GEN2_RC72_SOURCE']).read_bytes()
class VerificationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.code=builder.build(BASE,HERE);cls.digest=hashlib.sha256(cls.code).hexdigest()
    def verify(self,code,pin):return verify_candidate(code,authenticated_source_sha256=pin,rc72_source=BASE,source_dir=HERE)
    def test_valid(self):
        result=self.verify(self.code,self.digest)
        self.assertTrue(result['source_reproduced'])
        self.assertFalse(result['publisher_authenticated_by_this_function'])
    def test_alteration_rejected_even_if_pin_changed(self):
        changed=self.code+b' '
        with self.assertRaises(ValueError):self.verify(changed,self.digest)
        with self.assertRaises(ValueError):self.verify(changed,hashlib.sha256(changed).hexdigest())
if __name__=='__main__':unittest.main()
