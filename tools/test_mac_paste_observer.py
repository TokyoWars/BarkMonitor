import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import mac_paste_observer as observer


class MacPasteObserverTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.run = "20261230T010203Z-1234abcd"
        self.base = self.home / "BarkPrint-Live"
        self.folder = self.base / "runs" / self.run
        self.folder.mkdir(parents=True)
        (self.base / "status.json").write_text(json.dumps(dict(run_id=self.run,
            status="running", pid=123, script_sha256="a"*64,
            capture_sha256="b"*64, model_sha256="c"*64)))
        for name in ("candidates.jsonl", "audits.jsonl", "coverage.jsonl"):
            (self.folder / name).write_text('{"event":"fixture"}\n')

    def test_observes_without_exposing_run_or_certifying(self):
        result = observer.observe(self.home)
        self.assertEqual(result["logs_observed"], 3)
        self.assertFalse(result["inventory_fence_verified"])
        self.assertNotIn(self.run, json.dumps(result))

    def test_partial_log_unavailable(self):
        (self.folder / "coverage.jsonl").write_text('{"partial":')
        self.assertEqual(observer.observe(self.home)["logs_unavailable"], 1)

    def test_empty_log_observed_separately(self):
        (self.folder / "candidates.jsonl").write_bytes(b"")
        result=observer.observe(self.home)
        self.assertEqual(result["logs_observed"], 3)
        self.assertEqual(result["logs_empty_at_first"], 1)
        self.assertEqual(result["logs_unavailable"], 0)

    def test_symlink_log_unavailable(self):
        p = self.folder / "audits.jsonl"
        p.unlink(); p.symlink_to(self.folder / "coverage.jsonl")
        self.assertEqual(observer.observe(self.home)["logs_unavailable"], 1)

    def test_changed_process_aborts(self):
        original = observer.status
        calls = []
        def change(base):
            result = original(base)
            if calls:
                result["pid"] += 1
            calls.append(True)
            return result
        with patch.object(observer, "status", side_effect=change):
            with self.assertRaises(ValueError):
                observer.observe(self.home)

    def test_missing_fingerprint_aborts(self):
        p=self.base / "status.json"
        data=json.loads(p.read_text()); del data["script_sha256"]
        p.write_text(json.dumps(data))
        with self.assertRaises(ValueError):
            observer.observe(self.home)


if __name__ == "__main__":
    unittest.main()
