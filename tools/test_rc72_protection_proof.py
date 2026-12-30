import os, unittest
from pathlib import Path
from rc72_protection_proof import proof, exact_sources
RAW=Path(os.environ.get('BARKMONITOR_RC72','dashboard72.py')).read_bytes()
class ExactProof(unittest.TestCase):
    def test_source_pin(self):
        self.assertEqual(len(exact_sources(RAW)),2)
    def test_wrong_pin_fails(self):
        with self.assertRaises(ValueError):exact_sources(RAW+b'\n')
    def test_exact_direct_mutable_span_vs_frozen_corpus(self):
        v=proof(RAW)
        self.assertTrue(v['direct_before']['near'])
        self.assertFalse(v['direct_after']['near'])
        self.assertTrue(v['corpus_frozen']['near'])
    def test_exact_alias_remains_held(self):
        v=proof(RAW)
        for name in v:self.assertTrue(v[name]['alias'])
    def test_bridge_not_held_by_corpus_but_by_corrected_closure(self):
        v=proof(RAW)
        self.assertFalse(v['corpus_frozen']['bridge'])
        self.assertTrue(v['component_closed']['bridge'])
        self.assertFalse(v['component_closed']['far'])
    def test_exact_m67_closure_is_superset(self):
        v=proof(RAW)
        self.assertTrue(all(not held or v['component_closed'][k] for k,held in v['direct_before'].items()))
if __name__=='__main__':unittest.main()
