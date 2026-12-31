import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import gen2_mac_observer_bootstrap as bootstrap


class MacObserverBootstrapTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        (self.home / "BarkMonitor-Source").mkdir()
        base = self.home / "BarkPrint-Live"
        run = "20261230T010203Z-1234abcd"
        folder = base / "runs" / run
        folder.mkdir(parents=True)
        (base / "status.json").write_text(json.dumps(dict(run_id=run, status="running",
            pid=123, script_sha256="a"*64, capture_sha256="b"*64, model_sha256="c"*64)))
        for name in ("candidates.jsonl", "audits.jsonl", "coverage.jsonl"):
            (folder / name).write_text('{"event":"fixture"}\n')
        source = Path(__file__).parent
        self.files = {name:(source/name).read_bytes() for name in bootstrap.FILES}

    def fake_output(self, args, **kwargs):
        obj=args[-1]
        name=obj.rsplit("/",1)[-1]
        data=self.files[name]
        return str(len(data)).encode() if "cat-file" in args else data

    def test_fixed_source_yields_aggregate_only(self):
        with patch.object(bootstrap.subprocess,"run"), patch.object(
                bootstrap.subprocess,"check_output",side_effect=self.fake_output):
            result=bootstrap.run(self.home)
        self.assertEqual(result["logs_observed"],3)
        self.assertFalse(result["production_ready"])
        self.assertNotIn("20261230",json.dumps(result))

    def test_source_mismatch_stops_before_execution(self):
        self.files["gen2_live_log_observer.py"] += b"\n"
        with patch.object(bootstrap.subprocess,"run"), patch.object(
                bootstrap.subprocess,"check_output",side_effect=self.fake_output):
            with self.assertRaisesRegex(ValueError,"source verification failed"):
                bootstrap.run(self.home)

    def test_missing_source_repository_stops(self):
        with tempfile.TemporaryDirectory() as home:
            with self.assertRaises(ValueError):
                bootstrap.run(home)


if __name__ == "__main__":
    unittest.main()
