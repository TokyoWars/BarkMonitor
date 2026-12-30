"""Disposable log, synthetic status and test-only source digest.
No private files, real audio, installed process, or live authorization.
"""
import datetime as dt
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import live_screen as s
from fixed_live_reader import LOG_NAME
from live_observer import LiveObserver

RUN = "20260101T000000Z-1234abcd"
START = 1767225600 * s.RATE
SOURCE = b"synthetic source fixture, not the real recorder"


def stamp(x):
    return dt.datetime.fromtimestamp(x/s.RATE, dt.timezone.utc).isoformat()


class ObserverTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.fd = os.open(self.tmp.name, os.O_DIRECTORY)
        self.log = Path(self.tmp.name)/LOG_NAME
        self.log.write_bytes(b"")
        self.now = START+4*s.RATE
        self.offset = 0
        self.run = RUN
        self.pid = 102
        self.age = 0
        self.valid = True
        self.patcher = patch.object(s, "RECORDER_SHA", hashlib.sha256(SOURCE).hexdigest())
        self.patcher.start()
        self.obs = None

    def tearDown(self):
        if self.obs:
            self.obs.close()
        self.patcher.stop()
        os.close(self.fd)
        self.tmp.cleanup()

    def observation(self):
        if not self.valid:
            raise RuntimeError("private diagnostic")
        when = stamp(self.now-self.age)
        common = dict(run_id=self.run,pid=self.pid,mode="v05_independent_live",
                      model_sha256=s.MODEL_SHA,reference_sha256=s.REF_SHA,
                      v04_evaluated=False,suppression=False,identity_validated=False,
                      updated_utc=when)
        base = dict(common,script_sha256=s.RECORDER_SHA,capture_sha256=s.HELPER_SHA,
                    version="0.5-dev1-independent",status="running",last_packet_utc=when)
        worker = dict(common,state="running",errors=0,dropped_blocks=0,last_scored_utc=when)
        return SOURCE,base,worker

    def row(self, seconds, positive=True):
        f=seconds*s.RATE
        windows=([dict(frame=f-s.WINDOW,epoch_approx=(START+f-s.WINDOW)/s.RATE,
                       duration_seconds=.5,v05_margin=.3)] if positive else [])
        return json.dumps(dict(schema=1,mode="v05_independent_unverified",segment=0,
                               block_end_frame=f,block_end_utc=stamp(START+f),
                               v05_strong_windows=len(windows),v04_evaluated=False,
                               windows=windows,audio="synthetic-private-name")).encode()+b"\n"

    def append(self, data):
        with self.log.open("ab") as f:
            f.write(data)

    def start(self):
        self.obs = LiveObserver(self.fd,self.observation,lambda: self.now)
        return self.obs

    def test_live_appended_candidate(self):
        self.append(self.row(4))
        a=self.start().poll()
        self.assertEqual(a["status"],"current")
        self.assertEqual(a["latest_class"],"unsure")
        self.assertEqual(a["observed_any_bark_candidate_frames"],s.WINDOW)
        self.assertIsNone(a["target_positive_frames"])
        self.assertIsNone(a["confidence"])
        self.assertNotIn("synthetic-private-name",str(a))
        self.now+=2*s.RATE
        self.append(self.row(6))
        a=self.obs.poll()
        self.assertEqual(a["observed_any_bark_candidate_frames"],2*s.WINDOW)
        self.assertEqual(a["last_processed_watermark_frame"],self.now)
        self.assertFalse(a["legal_or_evidence_certified"])

    def test_no_positive_is_not_quiet(self):
        self.append(self.row(4,False))
        a=self.start().poll()
        self.assertEqual(a["latest_class"],"unsure")
        self.assertIsNone(a["target_30min_candidate"])
        self.assertIsNone(a["target_60min_candidate"])

    def test_empty_never_zero_target(self):
        a=self.start().poll()
        self.assertNotEqual(a["status"],"current")
        self.assertIsNone(a["target_positive_frames"])

    def test_partial_row(self):
        row=self.row(4)
        self.append(row[:20])
        o=self.start()
        self.assertNotEqual(o.poll()["status"],"current")
        self.append(row[20:])
        self.assertEqual(o.poll()["status"],"current")

    def test_stale_watermark(self):
        self.append(self.row(4))
        o=self.start();o.poll()
        self.now+=12*s.RATE
        a=o.poll()
        self.assertNotEqual(a["status"],"current")
        self.assertIsNone(a["observed_any_bark_candidate_frames"])

    def test_stale_provider_invalidates(self):
        self.append(self.row(4))
        o=self.start();o.poll()
        self.age=12*s.RATE
        a=o.poll()
        self.assertEqual(a["status"],"unavailable")
        self.assertIsNone(a["last_processed_watermark_frame"])

    def test_malformed_batch_no_partial(self):
        self.append(self.row(4)+b"not json\n")
        o=self.start()
        a=o.poll()
        self.assertEqual(a["status"],"unavailable")
        self.assertIsNone(a["observed_any_bark_candidate_frames"])
        self.assertNotIn("not json",str(a))

    def test_source_change_invalidates(self):
        self.append(self.row(4))
        o=self.start();o.poll()
        self.pid +=1
        self.assertEqual(o.poll()["status"],"unavailable")

    def test_provider_error_redacted(self):
        self.append(self.row(4))
        o=self.start();o.poll()
        self.valid=False
        a=o.poll()
        self.assertEqual(a["status"],"unavailable")
        self.assertNotIn("private",str(a))

    def test_backlog_not_current(self):
        self.append(self.row(4)*1000)
        o=self.start()
        a=o.poll()
        self.assertEqual(a["status"],"catching_up")
        self.assertGreater(a["backlog_bytes"],0)
        self.assertIsNone(a["observed_any_bark_candidate_frames"])

    def test_identical_duplicate_not_double_counted(self):
        self.append(self.row(4)*2)
        a=self.start().poll()
        self.assertEqual(a["observed_any_bark_candidate_frames"],s.WINDOW)

    def test_clock_unavailable_no_invented_timestamp(self):
        self.append(self.row(4))
        o=self.start();o.poll()
        o.clock=lambda: None
        a=o.poll()
        self.assertEqual(a["status"],"unavailable")
        self.assertIsNone(a["display_as_of_frame"])
        self.assertIsNone(a["target_positive_frames"])

    def test_delete_no_target(self):
        self.append(self.row(4))
        o=self.start();o.poll()
        self.log.unlink()
        a=o.poll()
        self.assertEqual(a["status"],"unavailable")
        self.assertIsNone(a["target_positive_frames"])


if __name__=="__main__":
    unittest.main()
