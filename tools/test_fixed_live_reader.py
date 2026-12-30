import os
import tempfile
import unittest
from pathlib import Path
from fixed_live_reader import FixedReader, LOG_NAME, ReaderUnavailable, READ_LIMIT


class FixedReaderTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.TemporaryDirectory()
        self.fd = os.open(self.root.name, os.O_DIRECTORY)
        self.log = Path(self.root.name) / LOG_NAME
        self.log.write_bytes(b'{"a":1}\n')
        self.binding = ("run1", "pid1", "source1", "model1")
        self.reader = None

    def tearDown(self):
        if self.reader:
            self.reader.close()
        os.close(self.fd)
        self.root.cleanup()

    def start(self):
        self.reader = FixedReader(self.fd, lambda: self.binding)
        return self.reader

    def append(self, value):
        with self.log.open("ab") as f:
            f.write(value)

    def test_incremental_and_empty(self):
        r = self.start()
        self.assertEqual(r.poll(), ([b'{"a":1}'], 0))
        self.assertEqual(r.poll(), ([], 0))
        self.append(b'{"a":2}\n')
        self.assertEqual(r.poll(), ([b'{"a":2}'], 0))

    def test_partial_line(self):
        r = self.start()
        r.poll()
        self.append(b'{"')
        self.assertEqual(r.poll(), ([], 0))
        self.append(b'a":2}\n')
        self.assertEqual(r.poll(), ([b'{"a":2}'], 0))

    def test_bounded_backlog(self):
        rows = b'{}\n' * 100000
        self.log.write_bytes(rows)
        r = self.start()
        one, rest = r.poll()
        self.assertGreater(rest, 0)
        self.assertEqual(rest, len(rows)-READ_LIMIT)
        two, rest = r.poll()
        self.assertEqual(len(one)+len(two), 100000)
        self.assertEqual(rest, 0)

    def test_replace_reject(self):
        r = self.start()
        r.poll()
        replacement = self.log.with_suffix(".new")
        replacement.write_bytes(b'{}\n')
        replacement.replace(self.log)
        with self.assertRaises(ReaderUnavailable):
            r.poll()

    def test_truncate_reject(self):
        r = self.start()
        r.poll()
        self.log.write_bytes(b'')
        with self.assertRaises(ReaderUnavailable):
            r.poll()

    def test_tail_overwrite_plus_growth_reject(self):
        r = self.start()
        r.poll()
        self.log.write_bytes(b'{"b":9}\n{}\n')
        with self.assertRaises(ReaderUnavailable):
            r.poll()

    def test_binding_change_reject(self):
        r = self.start()
        r.poll()
        self.binding = ("run2", "pid2", "source1", "model1")
        with self.assertRaises(ReaderUnavailable):
            r.poll()

    def test_symlink_reject(self):
        self.log.unlink()
        other = self.log.with_suffix(".other")
        other.write_bytes(b'{}\n')
        self.log.symlink_to(other)
        with self.assertRaises(ReaderUnavailable):
            self.start()

    def test_hardlink_reject(self):
        os.link(self.log, self.log.with_suffix(".other"))
        with self.assertRaises(ReaderUnavailable):
            self.start()

    def test_same_size_rewrite_reject(self):
        r = self.start()
        r.poll()
        self.log.write_bytes(b'{"b":9}\n')
        with self.assertRaises(ReaderUnavailable):
            r.poll()

    def test_guard_error_reject(self):
        r = self.start()
        def bad():
            raise RuntimeError("private detail")
        r.guard = bad
        with self.assertRaisesRegex(ReaderUnavailable, "^invalidated$"):
            r.poll()

    def test_guard_disappears_reject(self):
        r = self.start()
        self.binding = None
        with self.assertRaises(ReaderUnavailable):
            r.poll()
        with self.assertRaises(ReaderUnavailable):
            r.poll()

if __name__ == "__main__":
    unittest.main()
