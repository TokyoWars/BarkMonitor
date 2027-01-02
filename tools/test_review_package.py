import base64
import hashlib
import json
import os
from pathlib import Path
import struct
import unittest
import zlib
from package_review_successor import package
import gen2_build_review_successor as builder


class ReviewPackageTests(unittest.TestCase):
    def test_exact_candidate_and_manifest(self):
        here = Path(__file__).parent
        base = Path(os.environ['GEN2_RC72_SOURCE']).read_bytes()
        saved = json.loads((here/'review-successor-rc73-candidate.json').read_text())
        old = dict(saved['manifest'], version='2.2.0-rc72', sha256=hashlib.sha256(base).hexdigest())
        rebuilt = package(base, here, old)
        self.assertEqual(set(saved), set(rebuilt))
        self.assertEqual(saved['format'], rebuilt['format'])
        self.assertEqual(saved['base_sha256'], rebuilt['base_sha256'])
        self.assertEqual(saved['manifest'], rebuilt['manifest'])
        self.assertEqual(saved['manifest']['sha256'], '2efaabc0d01309ec76e60fa01fc16874826fa68eb5a1f9a194e5a1b23ac6be75')
        delta = zlib.decompress(base64.b64decode(saved['delta'], validate=True))
        # zlib versions may encode the same source differently.
        self.assertTrue(delta == zlib.decompress(base64.b64decode(rebuilt['delta'], validate=True)),
                        'Decompressed package differs from reconstructed candidate')
        self.assertTrue(delta[5:] == builder.build(base, here), 'Candidate source differs')
        self.assertEqual(delta[:1], b'L')
        self.assertEqual(struct.unpack('>I', delta[1:5])[0], len(delta)-5)
        self.assertEqual(hashlib.sha256(delta[5:]).hexdigest(), saved['manifest']['sha256'])

    def test_wrong_baseline_rejected(self):
        with self.assertRaises(ValueError):
            package(b'wrong', Path(__file__).parent, {'version':'2.2.0-rc72','sha256':'0'*64})
