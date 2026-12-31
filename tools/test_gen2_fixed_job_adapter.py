import fcntl
import json
import os
from pathlib import Path
import tempfile
import unittest

import gen2_fixed_job_adapter as adapter


class ImmediateThread:
    def __init__(self, target, daemon):
        self.target = target
        assert daemon is True
    def start(self): self.target()


class Manager:
    def __init__(self, home):
        self.home = Path(home)
        self.root = self.home / "BarkPrint-Development"
        self.root.mkdir(mode=0o700)
        self.lockfile = self.home / "test-lock"
    def lock(self):
        fd = os.open(self.lockfile, os.O_CREAT | os.O_RDWR, 0o600)
        try: fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BaseException:
            os.close(fd); raise
        return fd


class FixedJobAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.manager = Manager(self.temp.name)
        self.sentinel = object()
        self.report = dict(state="observed_not_certified", logs_observed=4,
            logs_matched=4, logs_grew=0, private_metadata_links=2,
            local_process_and_disk_observed=True, reported_identity_linked=True,
            loaded_source_verified=False, externally_anchored=False,
            clock_mapping_verified=False, inventory_fence_verified=False,
            training_membership_verified=False, production_ready=False)
        self.calls = []

    def read(self, root, name, limit):
        data = (root/name).read_bytes()
        if len(data) > limit: raise ValueError("oversized")
        return data

    def write(self, path, payload):
        self.calls.append(payload["state"])
        path.write_text(json.dumps(payload))

    def start(self, **changes):
        args = dict(expected_authorization=self.sentinel, guard=lambda: None,
                    atomic_write=self.write, fixed_worker=lambda: dict(self.report),
                    fixed_reader=self.read, thread_factory=ImmediateThread, now=lambda:123)
        args.update(changes)
        return adapter.start(self.manager, self.sentinel, **args)

    def test_authorized_fixed_job_and_aggregate_readback(self):
        self.assertEqual(self.start()["state"], "accepted")
        self.assertEqual(self.calls, ["running", "completed"])
        state = adapter.read_status(self.manager.home, self.read)
        self.assertEqual(state["state"], "completed")
        self.assertEqual(state["report"]["logs_matched"], 4)
        self.assertNotIn("checkpoint_sha256", json.dumps(state))
        self.assertFalse(state["production_ready"])

    def test_no_authorization_no_job(self):
        with self.assertRaises(PermissionError):
            adapter.start(self.manager, object(), expected_authorization=self.sentinel,
                guard=lambda: self.fail("guard called"), atomic_write=self.write,
                fixed_worker=lambda: self.fail("worker called"), fixed_reader=self.read)
        self.assertEqual(self.calls, [])

    def test_repeat_does_not_overwrite_completed_result(self):
        self.start()
        saved = (self.manager.root/adapter.STATUS_NAME).read_bytes()
        with self.assertRaises(ValueError): self.start()
        self.assertEqual((self.manager.root/adapter.STATUS_NAME).read_bytes(), saved)

    def test_worker_failure_only_emits_closed_failure_state(self):
        def fail(): raise ValueError("private path and detail")
        self.start(fixed_worker=fail)
        state = adapter.read_status(self.manager.home, self.read)
        self.assertEqual(state["state"], "failed")
        self.assertNotIn("private", json.dumps(state))
        with self.assertRaises(ValueError): self.start()

    def test_unexpected_extra_fields_are_not_emitted(self):
        self.report["private_path"] = "/private"
        self.start()
        state = adapter.read_status(self.manager.home, self.read)
        self.assertEqual(state["state"], "failed")
        self.assertNotIn("/private", json.dumps(state))

    def test_protection_failure_after_worker_is_not_reported_complete(self):
        count = []
        def guard():
            count.append(1)
            if len(count) == 3: raise ValueError("protection changed")
        self.start(guard=guard)
        self.assertEqual(adapter.read_status(self.manager.home,self.read)["state"], "failed")

    def test_invalid_prior_status_fails_closed(self):
        (self.manager.root/adapter.STATUS_NAME).write_text("invalid")
        self.assertEqual(adapter.read_status(self.manager.home,self.read)["state"], "unavailable")
        with self.assertRaises(ValueError): self.start()

    def test_existing_lock_stops_job(self):
        fd = self.manager.lock()
        try:
            with self.assertRaises(BlockingIOError): self.start()
        finally:
            os.close(fd)
        self.assertEqual(self.calls, [])

    def test_lock_released_after_worker_failure(self):
        def fail(): raise ValueError("failure")
        self.start(fixed_worker=fail)
        fd = self.manager.lock()
        os.close(fd)


if __name__ == "__main__":
    unittest.main()
