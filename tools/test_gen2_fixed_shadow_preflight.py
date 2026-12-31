import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import gen2_fixed_shadow_preflight as job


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
        self.good = dict(local_process_and_disk_observed=True, loaded_source_verified=False,
                         clock_mapping_verified=False, inventory_fence_verified=False,
                         production_ready=False)
        self.saved = self.home/"BarkMonitor-Gen2-Checkpoints"/"gen2-prefix-checkpoint-v2.json"

    def test_fixed_action_returns_aggregate_without_digest(self):
        with patch.object(job.Path, "home", return_value=self.home), \
             patch.object(job.prefix, "MAX_BYTES", 8*1024*1024), \
             patch.object(job.witness, "observe", return_value=self.good) as w:
            out = job.observe()
        self.assertEqual(w.call_count, 2)
        self.assertEqual(out["logs_matched"], 4)
        self.assertNotIn("checkpoint_sha256", out)
        self.assertFalse(out["witness_checkpoint_identity_linked"])
        self.assertFalse(out["production_ready"])
        self.assertTrue(self.saved.is_file())

    def test_unbounded_reader_stops_before_witness_or_write(self):
        with patch.object(job.prefix, "MAX_BYTES", 128*1024*1024), \
             patch.object(job.witness, "observe") as w:
            with self.assertRaises(ValueError): job.observe()
        w.assert_not_called()
        self.assertFalse(self.saved.exists())

    def test_failed_pre_witness_stops_before_checkpoint(self):
        with patch.object(job.prefix, "MAX_BYTES", 8*1024*1024), \
             patch.object(job.witness, "observe", side_effect=ValueError("unavailable")):
            with self.assertRaises(ValueError): job.observe()
        self.assertFalse(self.saved.exists())

    def test_post_witness_failure_keeps_checkpoint_without_retry(self):
        with patch.object(job.Path, "home", return_value=self.home), \
             patch.object(job.prefix, "MAX_BYTES", 8*1024*1024), \
             patch.object(job.witness, "observe", side_effect=[self.good, ValueError("unavailable")]):
            with self.assertRaises(ValueError): job.observe()
        self.assertTrue(self.saved.is_file())

    def test_existing_checkpoint_is_not_overwritten(self):
        self.saved.write_text("existing")
        with patch.object(job.Path, "home", return_value=self.home), \
             patch.object(job.prefix, "MAX_BYTES", 8*1024*1024), \
             patch.object(job.witness, "observe", return_value=self.good):
            with self.assertRaises(FileExistsError): job.observe()
        self.assertEqual(self.saved.read_text(), "existing")


if __name__ == "__main__":
    unittest.main()
