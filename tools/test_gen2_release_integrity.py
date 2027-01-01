import hashlib
import os
from pathlib import Path
import tempfile
import unittest

import gen2_build_dashboard_preflight_draft as builder
from gen2_release_integrity import verify_candidate

HERE = Path(__file__).parent
BASE = Path(os.environ['GEN2_RC72_SOURCE']).read_bytes()

class ReleaseIntegrityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.candidate = builder.build(BASE, HERE)
        cls.digest = hashlib.sha256(cls.candidate).hexdigest()

    def verify(self, candidate=None, pin=None, base=BASE, directory=HERE):
        return verify_candidate(self.candidate if candidate is None else candidate,
            trusted_candidate_sha256=self.digest if pin is None else pin,
            rc72_source=base, source_dir=directory)

    def test_exact_pinned_candidate_reproduces(self):
        result = self.verify()
        self.assertTrue(result['source_reproduced'])
        for key in ('manifest_authentication_verified','runtime_integrity_updated','production_ready'):
            self.assertIs(result[key], False)

    def test_rejects_changed_candidate_and_untrusted_or_malformed_pin(self):
        for candidate, pin in ((self.candidate+b' ',self.digest),
                               (self.candidate,'0'*64),(self.candidate,'no-pin')):
            with self.subTest(pin=pin), self.assertRaises(ValueError): self.verify(candidate,pin)

    def test_attacker_selected_pin_does_not_bypass_reproduction(self):
        modified = self.candidate+b' '
        with self.assertRaises(ValueError): self.verify(modified,hashlib.sha256(modified).hexdigest())

    def test_rejects_changed_baseline_and_dependencies(self):
        with self.assertRaises(ValueError): self.verify(base=BASE+b' ')
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)
            for name in builder.PINS: (path/name).write_bytes((HERE/name).read_bytes())
            dependency=path/'gen2_fixed_shadow_preflight.py'
            dependency.write_bytes(dependency.read_bytes()+b' ')
            with self.assertRaises(ValueError): self.verify(directory=path)

    def test_rejects_invalid_source_type_or_size(self):
        for candidate in ('text',b'',b'x'*(2*1024*1024+1)):
            with self.subTest(size=len(candidate)), self.assertRaises(ValueError): self.verify(candidate)

if __name__ == '__main__': unittest.main()
