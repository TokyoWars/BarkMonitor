"""Exercise the draft against exact RC72 local lock and status primitives.

No dashboard initialization, network, Mac actions or production state.
"""
import ast
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

import gen2_fixed_job_adapter as adapter
import gen2_fixed_shadow_preflight as job
import test_gen2_recorder_prefix_catalog as writer_fixture
from test_gen2_fixed_job_adapter import ImmediateThread

EXPECTED = "ace16d3ab068c269fe495bc2a6ba94fc0fd3ef4b069e56ad7ed2ebc431a05a5c"


def exact_primitives():
    raw = Path(os.environ["GEN2_RC72_SOURCE"]).read_bytes()
    if hashlib.sha256(raw).hexdigest() != EXPECTED:
        raise ValueError("RC72 source mismatch")
    tree = ast.parse(raw)
    names = {"atomic_json", "sr_read"}
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "AIManagement")
    methods = [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name in {"safe_root", "lock"}]
    if len(nodes) != 2 or len(methods) != 2:
        raise ValueError("RC72 primitive mismatch")
    env = dict(Path=Path, os=os, stat=stat, tempfile=tempfile, json=json)
    exec(compile(ast.Module(body=nodes+methods, type_ignores=[]), "<pinned RC72>", "exec"), env)
    return env


class ContractTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = exact_primitives()
        class Manager:
            pass
        self.manager = Manager()
        self.manager.home = Path(self.tmp.name)
        self.manager.root = self.manager.home / "BarkPrint-Development"
        self.manager.safe_root = self.env["safe_root"].__get__(self.manager)
        self.manager.lock = self.env["lock"].__get__(self.manager)
        self.sentinel = object()
        self.report = dict(state="observed_not_certified", logs_observed=4,
            logs_matched=4, logs_grew=0, private_metadata_links=2,
            local_process_and_disk_observed=True, reported_identity_linked=True,
            loaded_source_verified=False, externally_anchored=False,
            clock_mapping_verified=False, inventory_fence_verified=False,
            training_membership_verified=False, production_ready=False)

    def start(self):
        return adapter.start(self.manager, self.sentinel, expected_authorization=self.sentinel,
            guard=lambda: None, atomic_write=self.env["atomic_json"],
            fixed_reader=self.env["sr_read"], fixed_worker=lambda: dict(self.report),
            thread_factory=ImmediateThread, now=lambda:123)

    def test_real_rc72_lock_atomic_status_and_safe_reader(self):
        self.assertEqual(self.start()["state"], "accepted")
        status = adapter.read_status(self.manager.home, self.env["sr_read"])
        self.assertEqual(status["state"], "completed")
        self.assertFalse(status["production_ready"])
        self.assertNotIn("checkpoint_sha256", json.dumps(status))
        before = (self.manager.root/adapter.STATUS_NAME).read_bytes()
        with self.assertRaises(ValueError): self.start()
        self.assertEqual((self.manager.root/adapter.STATUS_NAME).read_bytes(), before)

    def test_real_rc72_lock_blocks_concurrent_job(self):
        fd = self.manager.lock()
        try:
            with self.assertRaises(BlockingIOError): self.start()
        finally:
            os.close(fd)
        self.assertFalse((self.manager.root/adapter.STATUS_NAME).exists())

    def test_exact_writer_to_rc72_lock_and_aggregate_status(self):
        fixture = writer_fixture.PrefixCatalog()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.manager.home = fixture.home
        self.manager.root = fixture.home / "BarkPrint-Development"
        identity = tuple(fixture.status[k] for k in job.preflight.IDENTITY_FIELDS)
        binding = (identity, ("fixture-process",), ("fixture-argv",), "fixture-device")
        with patch.object(job.Path, "home", return_value=fixture.home), \
             patch.object(job.prefix, "MAX_BYTES", 8*1024*1024), \
             patch.object(job.witness, "observe_binding", return_value=binding):
            result = adapter.start(self.manager, self.sentinel, expected_authorization=self.sentinel,
                guard=lambda: None, atomic_write=self.env["atomic_json"],
                fixed_reader=self.env["sr_read"], fixed_worker=job.observe,
                thread_factory=ImmediateThread, now=lambda:123)
        self.assertEqual(result["state"], "accepted")
        status = adapter.read_status(self.manager.home, self.env["sr_read"])
        self.assertEqual(status["state"], "completed")
        self.assertEqual(status["report"]["private_metadata_links"], 2)
        self.assertFalse(status["report"]["production_ready"])
        self.assertNotIn(fixture.run_id, json.dumps(status))


if __name__ == "__main__":
    unittest.main()
