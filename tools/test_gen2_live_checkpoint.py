import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import gen2_live_checkpoint as checkpoint


class LiveCheckpointTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.private = self.home / "BarkMonitor-Gen2-Checkpoints"
        self.private.mkdir(mode=0o700)
        self.base = self.home / "BarkPrint-Live"
        self.run_id = "20261230T010203Z-1234abcd"
        self.run = self.base / "runs" / self.run_id
        self.run.mkdir(parents=True)
        self.status = dict(run_id=self.run_id, status="running", pid=123,
            script_sha256="a"*64, capture_sha256="b"*64, model_sha256="c"*64)
        (self.base / "status.json").write_text(json.dumps(self.status))
        for name in checkpoint.LOGS:
            (self.run/name).write_bytes(b'{"event":1}\n')

    def test_checkpoint_revalidates_old_prefix_after_append(self):
        initial = checkpoint.capture(self.home)
        with (self.run/"candidates.jsonl").open("ab") as f:
            f.write(b'{"event":2}\n')
        result = checkpoint.verify(self.home, initial["checkpoint_sha256"])
        self.assertEqual(result["logs_matched"], 4)
        self.assertEqual(result["logs_grew"], 1)
        self.assertFalse(result["inventory_fence_verified"])
        self.assertFalse(result["externally_anchored"])
        self.assertEqual(result["checkpoint_schema"], 2)

    def test_changed_prefix_rejected(self):
        initial = checkpoint.capture(self.home)
        (self.run/"audits.jsonl").write_bytes(b'{"event":2}\n')
        with self.assertRaises(ValueError):
            checkpoint.verify(self.home, initial["checkpoint_sha256"])

    def test_different_process_rejected(self):
        initial = checkpoint.capture(self.home)
        self.status["pid"] += 1
        (self.base / "status.json").write_text(json.dumps(self.status))
        with self.assertRaises(ValueError):
            checkpoint.verify(self.home, initial["checkpoint_sha256"])

    def test_missing_log_does_not_create_checkpoint(self):
        (self.run/"audits.jsonl").unlink()
        with self.assertRaises(OSError): checkpoint.capture(self.home)
        self.assertEqual(list(self.private.iterdir()), [])

    def test_missing_actual_scoring_log_refused(self):
        (self.run/"v05-standalone-blocks.jsonl").unlink()
        with self.assertRaises(OSError): checkpoint.capture(self.home)
        self.assertEqual(list(self.private.iterdir()), [])

    def test_scoring_prefix_mutation_detected(self):
        initial = checkpoint.capture(self.home)
        (self.run/"v05-standalone-blocks.jsonl").write_bytes(b'{"event":9}\n')
        with self.assertRaises(ValueError):
            checkpoint.verify(self.home, initial["checkpoint_sha256"])

    def test_v1_checkpoint_preserved(self):
        old = self.private/"gen2-prefix-checkpoint.json"
        old.write_bytes(b"historical fixture")
        checkpoint.capture(self.home)
        self.assertEqual(old.read_bytes(), b"historical fixture")
        self.assertTrue((self.private/"gen2-prefix-checkpoint-v2.json").is_file())

    def test_checkpoint_never_overwrites(self):
        checkpoint.capture(self.home)
        with self.assertRaises(FileExistsError): checkpoint.capture(self.home)

    def test_changed_run_during_capture_leaves_no_checkpoint(self):
        original = checkpoint._status
        calls = []
        def changed(fd):
            data = original(fd)
            if calls: data["pid"] += 1
            calls.append(True)
            return data
        with patch.object(checkpoint, "_status", side_effect=changed):
            with self.assertRaises(ValueError): checkpoint.capture(self.home)
        self.assertEqual(list(self.private.iterdir()), [])

    def test_untrusted_external_anchor_rejected(self):
        checkpoint.capture(self.home)
        with self.assertRaises(ValueError): checkpoint.verify(self.home, "f"*64)


if __name__ == "__main__":
    unittest.main()
