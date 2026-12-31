import datetime as dt
import hashlib
import json
from pathlib import Path
import plistlib
import tempfile
import unittest
from unittest.mock import patch

import gen2_mac_recorder_witness as w


class WitnessTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.now = dt.datetime(2026, 12, 31, tzinfo=dt.timezone.utc)
        self.device = "fixture-device"
        self.args = ["/usr/bin/python3", str(self.home / w.SCRIPT), "--run"]
        expected = {}
        for name, path in (("script_sha256", w.SCRIPT), ("capture_sha256", w.CAPTURE), ("model_sha256", w.MODEL)):
            raw = path.encode()
            self.put(path, raw)
            expected[name] = hashlib.sha256(raw).hexdigest()
        p = patch.object(w, "EXPECTED", expected)
        p.start()
        self.addCleanup(p.stop)
        self.status = dict(expected, status="running", suppression=False, run_id="20261231T000000Z-abcdef12",
                           pid=42, updated_utc=self.now.isoformat(), last_packet_utc=self.now.isoformat(),
                           requested_uid=self.device, sample_discontinuities=0, clock_discontinuities=0,
                           invalid_sample_timestamps=0, audit_audio_missing=0, audit_errors=0)
        self.save_status()
        self.put("BarkMonitor/retention-v05.json", json.dumps({"hold": True, "enabled": False}).encode())
        self.put("BarkPrint-Live/config.json", json.dumps({"audit": True, "uid": self.device, **expected}).encode())
        self.put("Library/LaunchAgents/"+w.LABEL+".plist", plistlib.dumps({"Label":w.LABEL,"ProgramArguments":self.args}))
        self.fail = None
        self.calls = 0

    def put(self, path, raw):
        path = self.home / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)

    def save_status(self):
        self.put("BarkPrint-Live/status.json", json.dumps(self.status).encode())

    def query(self, argv):
        if argv[0] == "/bin/launchctl":
            self.calls += 1
            return "  pid = 43\n" if self.fail == "launch" else "  pid = 42\n"
        if argv[0] == "/usr/bin/pgrep":
            return "43\n44\n" if self.fail == "children" else "43\n"
        pid, field = argv[3], argv[-1]
        values = {"uid=": "501", "ppid=":"42", "lstart=": "Thu Dec 31 00:00:00 2026"}
        if field == "command=":
            return "wrong" if self.fail == "argv" else " ".join(self.args if pid == "42" else [str(self.home/w.CAPTURE), self.device])
        if field == "lstart=" and self.fail == "restart" and self.calls > 1:
            return "Thu Dec 31 00:00:01 2026"
        return values[field]

    def observe(self):
        return w._observe(self.home, 501, self.query, lambda:self.now)

    def test_success_aggregate_only(self):
        r = self.observe()
        self.assertTrue(r.pop("local_process_and_disk_observed"))
        self.assertEqual(set(r.values()), {False})
        self.assertEqual(self.calls, 2)

    def test_process_failures(self):
        for kind in ("launch","children","argv","restart"):
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                self.calls = 0
                self.fail = kind
                self.observe()

    def test_stale_and_future(self):
        for seconds in (-31, 1):
            self.status["last_packet_utc"] = (self.now+dt.timedelta(seconds=seconds)).isoformat()
            self.save_status()
            with self.assertRaises(ValueError):
                self.observe()

    def test_wrong_disk(self):
        self.put(w.SCRIPT, b"changed")
        with self.assertRaises(ValueError):
            self.observe()

    def test_symlink(self):
        p = self.home/w.SCRIPT
        raw = p.read_bytes()
        p.unlink()
        self.put("elsewhere", raw)
        p.symlink_to(self.home/"elsewhere")
        with self.assertRaises(OSError):
            self.observe()

    def test_hold_disabled(self):
        self.put("BarkMonitor/retention-v05.json", b'{"hold":false,"enabled":false}')
        with self.assertRaises(ValueError):
            self.observe()

    def test_discontinuity(self):
        self.status["clock_discontinuities"] = 1
        self.save_status()
        with self.assertRaises(ValueError):
            self.observe()

    def test_non_mac(self):
        with patch.object(w.sys, "platform", "linux"), self.assertRaises(ValueError):
            w.observe()

if __name__ == "__main__":
    unittest.main()
