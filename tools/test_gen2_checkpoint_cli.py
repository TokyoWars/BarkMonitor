import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from build_gen2_checkpoint_component import build


class CheckpointPackageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.home = self.root / "home"; self.home.mkdir()
        self.runid = "20261230T010203Z-1234abcd"
        base = self.home / "BarkPrint-Live"
        self.run = base / "runs" / self.runid; self.run.mkdir(parents=True)
        (base / "status.json").write_text(json.dumps(dict(run_id=self.runid,
            status="running", pid=123, script_sha256="a"*64,
            capture_sha256="b"*64, model_sha256="c"*64)))
        for name in ("candidates.jsonl", "audits.jsonl", "coverage.jsonl", "v05-standalone-blocks.jsonl"):
            (self.run/name).write_text('{"event":"fixture"}\n')
        source = Path(__file__).parent
        self.archive = self.root / "observer.pyz"
        self.archive.write_bytes(build(source))

    def call(self, *args):
        env = dict(os.environ, HOME=str(self.home))
        return subprocess.run([sys.executable, "-I", str(self.archive), *args],
                              env=env, text=True, capture_output=True, timeout=15)

    def test_capture_then_verify_after_append(self):
        capture = self.call("capture")
        self.assertEqual(capture.returncode, 0, capture.stderr)
        first = json.loads(capture.stdout)
        self.assertFalse(first["production_ready"])
        with (self.run/"candidates.jsonl").open("a") as f: f.write('{"event":2}\n')
        result = self.call("verify", first["checkpoint_sha256"])
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data["logs_matched"], 4)
        self.assertEqual(data["logs_grew"], 1)
        self.assertFalse(data["externally_anchored"])

    def test_missing_scoring_log_stops_without_checkpoint(self):
        (self.run/"v05-standalone-blocks.jsonl").unlink()
        result = self.call("capture")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.home/"BarkMonitor-Gen2-Checkpoints"/
                          "gen2-prefix-checkpoint-v2.json").exists())

    def test_capture_never_overwrites(self):
        self.assertEqual(self.call("capture").returncode, 0)
        again = self.call("capture")
        self.assertNotEqual(again.returncode, 0)
        self.assertIn("nothing was overwritten", again.stderr)

    def test_symlink_checkpoint_directory_rejected(self):
        (self.home/"BarkMonitor-Gen2-Checkpoints").symlink_to(self.root, target_is_directory=True)
        result = self.call("capture")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.root/"gen2-prefix-checkpoint-v2.json").exists())

    def test_oversized_log_stops_before_checkpoint_creation(self):
        with (self.run/"coverage.jsonl").open("wb") as f:
            f.seek(8*1024*1024)
            f.write(b"\n")
        result = self.call("capture")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.home/"BarkMonitor-Gen2-Checkpoints"/
                          "gen2-prefix-checkpoint-v2.json").exists())


if __name__ == "__main__":
    unittest.main()
