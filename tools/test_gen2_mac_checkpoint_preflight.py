"""Integrated exact writer / checkpoint / private catalog, with OS witness mocked."""
import json
import unittest
from unittest.mock import patch
import test_gen2_recorder_prefix_catalog as fixture
import gen2_mac_checkpoint_preflight as p


class Preflight(unittest.TestCase):
    def setUp(self):
        self.f = fixture.PrefixCatalog()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.digest = self.f.anchor()
        self.identity = tuple(self.f.status[k] for k in p.IDENTITY_FIELDS)
        self.binding = (self.identity, ("process",), ("argv",), "device")

    def test_actual_writer_aggregate_only(self):
        result = p._verify(self.f.home, self.digest, lambda: self.binding)
        self.assertEqual(result["logs_matched"], 4)
        self.assertEqual(result["private_metadata_links"], 2)
        self.assertNotIn(self.digest, json.dumps(result))
        self.assertNotIn(self.f.run_id, json.dumps(result))
        self.assertFalse(result["production_ready"])
        self.assertFalse(result["loaded_source_verified"])

    def test_changed_process_before_or_after(self):
        for observations in ((("wrong",),), (self.binding, ("changed",))):
            with self.subTest(observations=observations), self.assertRaises(ValueError):
                iterator = iter(observations)
                p._verify(self.f.home, self.digest, lambda: next(iterator))

    def test_witness_error_blocks_catalog(self):
        with patch.object(p, "private_catalog") as catalog:
            def fail():
                raise ValueError("clock discontinuity")
            with self.assertRaises(ValueError):
                p._verify(self.f.home, self.digest, fail)
            catalog.assert_not_called()

    def test_changed_prefix_rejected(self):
        self.f.audit["duration_seconds"] = 9
        self.f.write()
        with self.assertRaises(ValueError):
            p._verify(self.f.home, self.digest, lambda: self.binding)
