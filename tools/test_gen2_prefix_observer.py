import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import gen2_prefix_observer as observer


class PrefixObservationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "events.jsonl"
        self.path.write_bytes(b'{"event":1}\n')

    def test_stable_prefix_does_not_claim_certification(self):
        result = observer.observe_prefix(self.path)
        self.assertEqual(result["observed_bytes"], self.path.stat().st_size)
        self.assertFalse(result["inventory_fence_verified"])
        self.assertFalse(result["clock_mapping_verified"])

    def test_partial_line_fails_closed(self):
        self.path.write_bytes(b'{"event":1}')
        with self.assertRaises(ValueError):
            observer.observe_prefix(self.path)

    def test_empty_log_is_observed_without_certifying_inventory(self):
        self.path.write_bytes(b"")
        result = observer.observe_prefix(self.path)
        self.assertTrue(result["empty_at_first"])
        self.assertEqual(result["observed_bytes"], 0)
        self.assertFalse(result["inventory_fence_verified"])

    def test_changed_prefix_fails_closed(self):
        original = observer._prefix_hash
        calls = []

        def alter(fd, length):
            result = original(fd, length)
            if not calls:
                self.path.write_bytes(b'{"event":2}\n')
            calls.append(1)
            return result

        with patch.object(observer, "_prefix_hash", side_effect=alter):
            with self.assertRaises(ValueError):
                observer.observe_prefix(self.path)

    def test_symlink_rejected(self):
        link = self.path.parent / "link"
        os.symlink(self.path, link)
        with self.assertRaises(OSError):
            observer.observe_prefix(link)

    def test_append_is_observed_without_changing_prefix(self):
        original = observer._prefix_hash
        calls = []

        def append(fd, length):
            result = original(fd, length)
            if not calls:
                with self.path.open("ab") as f:
                    f.write(b'{"event":2}\n')
            calls.append(1)
            return result

        with patch.object(observer, "_prefix_hash", side_effect=append):
            self.assertTrue(observer.observe_prefix(self.path)["grew"])

    def test_path_replacement_fails_closed(self):
        original = observer._prefix_hash
        calls = []

        def replace(fd, length):
            result = original(fd, length)
            if not calls:
                other = self.path.parent / "new"
                other.write_bytes(self.path.read_bytes())
                os.replace(other, self.path)
            calls.append(1)
            return result

        with patch.object(observer, "_prefix_hash", side_effect=replace):
            with self.assertRaises(ValueError):
                observer.observe_prefix(self.path)


if __name__ == "__main__":
    unittest.main()
