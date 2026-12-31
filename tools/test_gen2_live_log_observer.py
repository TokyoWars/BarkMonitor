import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import gen2_live_log_observer as observer


class LiveLogObserverTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.base = self.home / "BarkPrint-Live"
        self.run = "20261230T010203Z-1234abcd"
        self.rundir = self.base / "runs" / self.run
        self.rundir.mkdir(parents=True)
        self.status = self.base / "status.json"
        self.status.write_text(json.dumps(dict(run_id=self.run, status="running", pid=123,
            script_sha256="a"*64, capture_sha256="b"*64, model_sha256="c"*64)))
        for name in observer.LOGS:
            (self.rundir / name).write_text('{"event":"fixture"}\n')

    def test_fixed_logs_only_and_no_false_certification(self):
        result = observer.observe_current_run(self.home)
        self.assertEqual(result["logs_observed"], 3)
        self.assertFalse(result["inventory_fence_verified"])
        self.assertFalse(result["clock_mapping_verified"])
        self.assertFalse(result["production_ready"])
        self.assertNotIn(self.run, json.dumps(result))

    def test_missing_log_is_not_counted_as_empty_activity(self):
        (self.rundir / "audits.jsonl").unlink()
        result = observer.observe_current_run(self.home)
        self.assertEqual(result["logs_unavailable"], 1)

    def test_empty_candidate_log_is_distinct_from_missing(self):
        (self.rundir / "candidates.jsonl").write_bytes(b"")
        result = observer.observe_current_run(self.home)
        self.assertEqual(result["logs_observed"], 3)
        self.assertEqual(result["logs_empty_at_first"], 1)
        self.assertEqual(result["logs_unavailable"], 0)
        self.assertFalse(result["production_ready"])

    def test_run_rollover_aborts(self):
        original = observer._status
        calls = []
        def change(fd):
            value = original(fd)
            if calls:
                value["run_id"] = "20261231T010203Z-1234abcd"
            calls.append(True)
            return value
        with patch.object(observer, "_status", side_effect=change):
            with self.assertRaises(ValueError):
                observer.observe_current_run(self.home)

    def test_untrusted_run_identifier_rejected(self):
        self.status.write_text(json.dumps(dict(run_id="../../other", status="running")))
        with self.assertRaises(ValueError):
            observer.observe_current_run(self.home)

    def test_process_change_aborts(self):
        original = observer._status
        calls = []
        def change(fd):
            value = original(fd)
            if calls:
                value["pid"] += 1
            calls.append(True)
            return value
        with patch.object(observer, "_status", side_effect=change):
            with self.assertRaises(ValueError):
                observer.observe_current_run(self.home)

    def test_missing_reported_source_fingerprint_aborts(self):
        value=json.loads(self.status.read_text())
        del value["script_sha256"]
        self.status.write_text(json.dumps(value))
        with self.assertRaises(ValueError):
            observer.observe_current_run(self.home)

    def test_symlinked_run_directory_rejected(self):
        for path in self.rundir.iterdir():
            path.unlink()
        self.rundir.rmdir()
        self.rundir.symlink_to(self.home, target_is_directory=True)
        with self.assertRaises(OSError):
            observer.observe_current_run(self.home)


if __name__ == "__main__":
    unittest.main()
