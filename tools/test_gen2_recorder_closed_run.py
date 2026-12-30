"""Synthetic tests using exact recovered source writer functions; no live capture."""
import copy
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest

import numpy as np
from gen2_recorder_closed_run import (
    RECORDER_SHA, HELPER_SHA, MODEL_SHA, MODE, RATE, META,
    observe_closed_run,
)

RUN = "20260101T000000Z-0123abcd"


def linefeed(rows):
    return b"".join(json.dumps(row).encode() + b"\n" for row in rows)


class SourceBoundClosedRunTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = Path(os.environ["BARKMONITOR_RECORDER_SOURCE"])
        cls.source = path.read_bytes()
        spec = importlib.util.spec_from_file_location("synthetic_source", path)
        cls.recorder = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.recorder)
        cls.temp = tempfile.TemporaryDirectory()
        root = Path(cls.temp.name)
        run = root / "runs" / RUN
        run.mkdir(parents=True)
        f = lambda: 40 * 1024**3
        audio = np.arange(4*RATE, dtype="<i2")
        writer = cls.recorder.ShadowAudio(run, free=f)
        a = cls.recorder.candidate_result(audio, 0, 4*RATE, 1767225600., None, writer, scorer=lambda *a: [(0, .5)])
        b = cls.recorder.candidate_result(audio, 0, 6*RATE, 1767225600., None, writer, scorer=lambda *a: [])
        c = cls.recorder.audit_save(root, run, np.zeros(10*RATE, dtype="<i2"), 0, 300*RATE, 1767225600., free=f)
        c.update(segment=0, block_end_frame=300*RATE, note="Periodic independent audit; not selected by recognition.")
        cls.blocks = [a, b]
        cls.audits = [c]
        cls.wav = {a["audio"]["path"]: (run/a["audio"]["path"]).read_bytes(),
                   c["audio"]: (run/c["audio"]).read_bytes()}

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def setUp(self):
        self.report = dict(run_id=RUN, script_sha256=RECORDER_SHA, capture_sha256=HELPER_SHA,
                           model_sha256=MODEL_SHA, mode=MODE, status="completed", suppression=False,
                           v04_evaluated=False, audit_audio_missing=0, audit_pending=0, audit_errors=0,
                           candidate_audio_missing_windows=0, scored_blocks=2, audit_files=1,
                           segment=0, capture_frames=301*RATE, pending_unscored_frames=RATE,
                           clock_discontinuities=1, sample_discontinuities=0,
                           invalid_sample_timestamps=0, discarded_frames=124,
                           candidate_audio_files=1, strong_windows=1)
        self.shadow = dict(run_id=RUN, model_sha256=MODEL_SHA, mode=MODE, state="completed", suppression=False,
                           v04_evaluated=False, dropped_blocks=0, errors=0, pending_blocks=0, audit_pending=0,
                           audit_errors=0, audit_audio_missing=0, shadow_audio_missing=0,
                           v05_candidate_audio_missing_windows=0, scored_blocks=2, audit_files=1,
                           submitted_blocks=2, audit_submitted=1, shadow_audio_saved=1, v05_strong_windows=1)
        self.coverage = [
            dict(type="heartbeat", status="starting", segment=0, capture_frames=0),
            dict(type="rollover", segment=0, capture_frames=301*RATE, carried_pending_frames=RATE, context_preserved=True),
            dict(type="heartbeat", status="completed", segment=0, capture_frames=301*RATE,
                 scored_blocks=2, audit_files=1, dropped_blocks=0,
                 counts=dict(clock_discontinuities=1, discarded_frames=124)),
        ]
        self.blocks = copy.deepcopy(type(self).blocks)
        self.audits = copy.deepcopy(type(self).audits)
        self.wav = dict(type(self).wav)
        self.counts = {}

    def read(self, name, limit):
        self.counts[name] = self.counts.get(name, 0) + 1
        table = {
            "report.json": json.dumps(self.report).encode(),
            "v05-shadow-status.json": json.dumps(self.shadow).encode(),
            "coverage.jsonl": linefeed(self.coverage),
            "v05-standalone-blocks.jsonl": linefeed(self.blocks),
            "audits.jsonl": linefeed(self.audits),
            "candidates.jsonl": b"",
        }
        data = table[name] if name in table else self.wav[name]
        self.assertLessEqual(len(data), limit)
        return data

    def observe(self, reader=None, guard=lambda: None, source=None):
        return observe_closed_run(self.source if source is None else source, RUN, reader or self.read, guard)

    def refused(self, phase, **kwargs):
        got = self.observe(**kwargs)
        self.assertFalse(got["closed_rollover_observation_pass"])
        self.assertEqual(got["blockers"], {phase: 1})
        for k in ("inventory_fence_verified", "clock_mapping_verified", "training_membership_verified", "production_ready", "cutover_authorized"):
            self.assertFalse(got[k])

    def test_exact_real_writer_and_private_aggregate(self):
        got = self.observe()
        self.assertTrue(got["closed_rollover_observation_pass"])
        self.assertEqual(got["counts"]["first_hash_pcm_matches"], 2)
        self.assertEqual(got["counts"]["second_hash_pcm_matches"], 2)
        self.assertEqual(got["counts"]["no_candidate_audio_rows"], 1)
        self.assertEqual(got["counts"]["carried_pending_frames"], RATE)
        self.assertEqual(got["counts"]["clock_discontinuities"], 1)
        self.assertFalse(got["clock_mapping_verified"])
        self.assertFalse(got["inventory_fence_verified"])
        self.assertFalse(got["cross_run_open_span_verified"])
        self.assertFalse(got["production_ready"])
        out = json.dumps(got)
        for secret in (RUN, self.blocks[0]["audio"]["sha256"], self.blocks[0]["audio"]["path"], self.audits[0]["audio"]):
            self.assertNotIn(secret, out)
        self.assertEqual(self.counts["report.json"], 3)

    def test_wrong_source(self):
        self.refused("source_or_scope_unverified", source=self.source+b"\n")
        self.assertFalse(self.counts)

    def test_active_run_refused(self):
        self.report["status"] = "running"
        self.refused("metadata_unverified")

    def test_wrong_actual_report_source(self):
        self.report["script_sha256"] = "f"*64
        self.refused("metadata_unverified")

    def test_writer_pending_refused(self):
        self.shadow["audit_pending"] = 1
        self.refused("metadata_unverified")

    def test_no_log_counter_reconciliation(self):
        self.blocks.pop()
        self.refused("metadata_unverified")

    def test_partial_log_refused(self):
        def read(name, limit):
            v = self.read(name, limit)
            return v[:-1] if name == "audits.jsonl" else v
        self.refused("metadata_unverified", reader=read)

    def test_duplicate_metadata_key(self):
        def read(name, limit):
            v = self.read(name, limit)
            return b'{"run_id":"a",'+v[1:] if name == "report.json" else v
        self.refused("metadata_unverified", reader=read)

    def test_path_traversal_refused_without_read(self):
        self.blocks[0]["audio"]["path"] = "../../audio.wav"
        self.refused("record_links_unverified")
        self.assertNotIn("../../audio.wav", self.counts)

    def test_missing_rollover_context_refused(self):
        self.coverage[1]["context_preserved"] = False
        self.refused("metadata_unverified")

    def test_wrong_receipt_counter(self):
        self.report["clock_discontinuities"] = 0
        self.refused("metadata_unverified")

    def test_raw_mismatch(self):
        k=next(iter(self.wav))
        self.wav[k] += b"x"
        self.refused("raw_audio_unverified")

    def test_raw_mutates_second_read(self):
        def read(name,limit):
            raw=self.read(name,limit)
            return raw[:-1]+b"x" if name in self.wav and self.counts[name]==2 else raw
        self.refused("second_raw_audio_unverified", reader=read)

    def test_metadata_mutates_between_sweeps(self):
        def read(name,limit):
            raw=self.read(name,limit)
            return raw+b" " if name=="report.json" and self.counts[name]==2 else raw
        self.refused("metadata_changed_or_unreadable", reader=read)

    def test_metadata_mutates_after_second_sweep(self):
        def read(name,limit):
            raw=self.read(name,limit)
            return raw+b" " if name=="report.json" and self.counts[name]==3 else raw
        self.refused("metadata_changed_or_unreadable", reader=read)

    def test_guard_denies_before_reads(self):
        def guard():
            raise PermissionError("synthetic guard refused")
        self.refused("source_or_scope_unverified", guard=guard)
        self.assertFalse(self.counts)

    def test_legacy_source_unexpected(self):
        def read(name,limit):
            return b'{}\n' if name=="candidates.jsonl" else self.read(name,limit)
        self.refused("metadata_unverified", reader=read)


if __name__ == "__main__":
    unittest.main()
