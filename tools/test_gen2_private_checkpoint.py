import os
from pathlib import Path
import tempfile
import unittest

import gen2_private_checkpoint as checkpoint


class PrivateCheckpointTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = dict(run_id="20261230T010203Z-1234abcd", pid=123,
                           script_sha256="b"*64, capture_sha256="c"*64, model_sha256="d"*64)
        self.logs = {name:dict(observed_bytes=10, prefix_sha256="a"*64,
                              private_file_identity=[1, 2]) for name in checkpoint.LOGS}

    def test_round_trip_with_external_anchor(self):
        anchor = checkpoint.write_checkpoint(self.root, self.logs, self.source)
        self.assertEqual(checkpoint.read_checkpoint(self.root, anchor)["logs"], self.logs)
        self.assertEqual((self.root/checkpoint.NAME).stat().st_mode & 0o777, 0o600)

    def test_never_replaces_checkpoint(self):
        checkpoint.write_checkpoint(self.root, self.logs, self.source)
        old = (self.root/checkpoint.NAME).read_bytes()
        with self.assertRaises(FileExistsError):
            checkpoint.write_checkpoint(self.root, self.logs, self.source)
        self.assertEqual((self.root/checkpoint.NAME).read_bytes(), old)

    def test_tampering_detected_with_independent_anchor(self):
        anchor = checkpoint.write_checkpoint(self.root, self.logs, self.source)
        (self.root/checkpoint.NAME).write_bytes(b"{}")
        with self.assertRaises(ValueError):
            checkpoint.read_checkpoint(self.root, anchor)

    def test_missing_log_set_is_not_accepted(self):
        self.logs.pop(next(iter(self.logs)))
        with self.assertRaises(ValueError):
            checkpoint.write_checkpoint(self.root, self.logs, self.source)

    def test_rejects_nonprivate_directory(self):
        os.chmod(self.root, 0o755)
        with self.assertRaises(ValueError):
            checkpoint.write_checkpoint(self.root, self.logs, self.source)

    def test_rejects_symlinked_checkpoint(self):
        target = self.root / "target"
        target.write_text("{}")
        (self.root/checkpoint.NAME).symlink_to(target)
        with self.assertRaises(OSError):
            checkpoint.read_checkpoint(self.root, "a"*64)

    def test_store_selects_only_comparison_fields(self):
        observations = {k:dict(v, production_ready=False, grew=False)
                        for k, v in self.logs.items()}
        anchor = checkpoint.write_observations(self.root, observations, self.source)
        self.assertEqual(checkpoint.read_checkpoint(self.root, anchor)["logs"], self.logs)

    def test_missing_observation_fails_before_file_creation(self):
        with self.assertRaises(ValueError):
            checkpoint.write_observations(self.root, {}, self.source)
        self.assertFalse((self.root/checkpoint.NAME).exists())


if __name__ == "__main__":
    unittest.main()
