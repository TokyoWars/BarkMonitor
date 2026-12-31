import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import gen2_fixed_shadow_preflight as job
import test_gen2_recorder_prefix_catalog as writer_fixture


class FixedShadowPreflightTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        (self.home / "BarkMonitor-Gen2-Checkpoints").mkdir(mode=0o700)
        base = self.home / "BarkPrint-Live"
        runid = "20261230T010203Z-1234abcd"
        self.run = base / "runs" / runid; self.run.mkdir(parents=True)
        (base / "status.json").write_text(json.dumps(dict(run_id=runid, status="running",
            pid=123, script_sha256="a"*64, capture_sha256="b"*64, model_sha256="c"*64)))
        for name in ("candidates.jsonl", "audits.jsonl", "coverage.jsonl", "v05-standalone-blocks.jsonl"):
            (self.run/name).write_text('{"event":"fixture"}\n')
        self.saved = self.home/"BarkMonitor-Gen2-Checkpoints"/"gen2-prefix-checkpoint-v2.json"
        self.binding = (("private-identity",), ("process",), ("argv",), "device")
        self.preflight = dict(checkpoint_schema=2, logs_matched=4, logs_grew=0,
            private_metadata_links=2, local_process_and_disk_observed=True,
            loaded_source_verified=False, externally_anchored=False,
            inventory_fence_verified=False, clock_mapping_verified=False,
            training_membership_verified=False, production_ready=False)

    def test_fixed_action_uses_bound_verifier_and_returns_no_private_values(self):
        with patch.object(job.Path, "home", return_value=self.home), \
             patch.object(job.prefix, "MAX_BYTES", 8*1024*1024), \
             patch.object(job.witness, "observe_binding", return_value=self.binding) as w, \
             patch.object(job.preflight, "_verify", return_value=self.preflight) as p:
            out = job.observe()
        self.assertEqual(w.call_count, 2)
        self.assertEqual(p.call_count, 1)
        self.assertEqual(out["logs_matched"], 4)
        self.assertEqual(out["private_metadata_links"], 2)
        self.assertNotIn("checkpoint_sha256", out)
        self.assertNotIn("private-identity", json.dumps(out))
        self.assertTrue(out["reported_identity_linked"])
        self.assertFalse(out["loaded_source_verified"])
        self.assertFalse(out["production_ready"])
        self.assertTrue(self.saved.is_file())

    def test_unbounded_reader_stops_before_witness_or_write(self):
        with patch.object(job.prefix, "MAX_BYTES", 128*1024*1024), \
             patch.object(job.witness, "observe_binding") as w:
            with self.assertRaises(ValueError): job.observe()
        w.assert_not_called()
        self.assertFalse(self.saved.exists())

    def test_failed_pre_witness_stops_before_checkpoint(self):
        with patch.object(job.prefix, "MAX_BYTES", 8*1024*1024), \
             patch.object(job.witness, "observe_binding", side_effect=ValueError("unavailable")):
            with self.assertRaises(ValueError): job.observe()
        self.assertFalse(self.saved.exists())

    def test_changed_binding_leaves_checkpoint_without_retry(self):
        with patch.object(job.Path, "home", return_value=self.home), \
             patch.object(job.prefix, "MAX_BYTES", 8*1024*1024), \
             patch.object(job.witness, "observe_binding", side_effect=[self.binding, ("different",)]), \
             patch.object(job.preflight, "_verify", return_value=self.preflight):
            with self.assertRaises(ValueError): job.observe()
        self.assertTrue(self.saved.is_file())

    def test_existing_checkpoint_is_not_overwritten(self):
        self.saved.write_text("existing")
        with patch.object(job.Path, "home", return_value=self.home), \
             patch.object(job.prefix, "MAX_BYTES", 8*1024*1024), \
             patch.object(job.witness, "observe_binding", return_value=self.binding):
            with self.assertRaises(FileExistsError): job.observe()
        self.assertEqual(self.saved.read_text(), "existing")

    def test_unexpected_certification_never_accepted(self):
        bad = dict(self.preflight, clock_mapping_verified=True)
        with patch.object(job.Path, "home", return_value=self.home), \
             patch.object(job.prefix, "MAX_BYTES", 8*1024*1024), \
             patch.object(job.witness, "observe_binding", return_value=self.binding), \
             patch.object(job.preflight, "_verify", return_value=bad):
            with self.assertRaises(ValueError): job.observe()


class ExactWriterCompositionTests(unittest.TestCase):
    def setUp(self):
        self.fixture = writer_fixture.PrefixCatalog()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        identity = tuple(self.fixture.status[k] for k in job.preflight.IDENTITY_FIELDS)
        self.binding = (identity, ("fixture-process",), ("fixture-argv",), "fixture-device")

    def test_fixed_action_connects_actual_writer_checkpoint_and_catalog(self):
        with patch.object(job.Path, "home", return_value=self.fixture.home), \
             patch.object(job.prefix, "MAX_BYTES", 8*1024*1024), \
             patch.object(job.witness, "observe_binding", return_value=self.binding):
            result = job.observe()
        self.assertEqual(result["logs_matched"], 4)
        self.assertEqual(result["private_metadata_links"], 2)
        self.assertNotIn(self.fixture.run_id, json.dumps(result))
        self.assertFalse(result["loaded_source_verified"])
        self.assertFalse(result["clock_mapping_verified"])
        self.assertFalse(result["production_ready"])

    def test_binding_mismatch_stops_before_catalog_acceptance(self):
        bad = (("wrong-identity",), ("fixture-process",), ("fixture-argv",), "fixture-device")
        with patch.object(job.Path, "home", return_value=self.fixture.home), \
             patch.object(job.prefix, "MAX_BYTES", 8*1024*1024), \
             patch.object(job.witness, "observe_binding", return_value=bad):
            with self.assertRaises(ValueError): job.observe()


if __name__ == "__main__":
    unittest.main()
