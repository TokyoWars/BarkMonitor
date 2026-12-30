"""Source-only fixed-log reader for Gen2. No remote route, no recorder changes,
no arbitrary paths, no activation or actual runtime attestation. The trusted
local caller must independently authorize the directory fd and supply a
source-bound process guard; fixture guards are NOT production attestation.
"""
import os
import stat

from live_screen import AppendCursor, MAX_LOG

LOG_NAME = "v05-standalone-blocks.jsonl"
READ_LIMIT = 256 * 1024
ANCHOR_LIMIT = 4096


class ReaderUnavailable(Exception):
    """Closed category; never forward path or private exception text."""


class FixedReader:
    def __init__(self, directory_fd, guard):
        self.dirfd = os.dup(directory_fd)
        self.fd = None
        self.guard = guard
        self.bad = False
        try:
            self.binding = self._guard()
            self.fd = os.open(LOG_NAME, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                              dir_fd=self.dirfd)
            initial = self._observe()
            self.identity = initial.st_dev, initial.st_ino
            self.cursor = AppendCursor(self.identity)
            self.anchor = b""
            self.last = initial
            if self._guard() != self.binding:
                raise ReaderUnavailable("binding_changed")
        except (OSError, ValueError, ReaderUnavailable):
            self.close()
            raise ReaderUnavailable("unavailable") from None

    def _guard(self):
        try:
            value = self.guard()
        except Exception:
            raise ReaderUnavailable("source_unavailable") from None
        if value is None:
            raise ReaderUnavailable("source_unavailable")
        return value

    def _observe(self):
        if self.fd is None:
            raise ReaderUnavailable("closed")
        a = os.fstat(self.fd)
        b = os.stat(LOG_NAME, dir_fd=self.dirfd, follow_symlinks=False)
        for s in (a, b):
            if (not stat.S_ISREG(s.st_mode) or s.st_nlink != 1
                    or s.st_uid != os.geteuid() or not 0 <= s.st_size <= MAX_LOG):
                raise ReaderUnavailable("unsafe_log")
        if (a.st_dev, a.st_ino) != (b.st_dev, b.st_ino):
            raise ReaderUnavailable("source_replaced")
        return a

    @staticmethod
    def _unchanged_or_grew(a, b):
        return ((a.st_dev, a.st_ino) == (b.st_dev, b.st_ino)
                and b.st_size >= a.st_size
                and (b.st_size > a.st_size or
                     (b.st_mtime_ns, b.st_ctime_ns) == (a.st_mtime_ns, a.st_ctime_ns)))

    def poll(self):
        """Return complete rows locally; callers must adapt and redact locally.
        On failure invalidate reader. Never combine across a new source/run.
        A bounded tail anchor detects nearby overwrite, not arbitrary earlier
        prefix mutation. Hence this is not a certified immutable history fence.
        """
        if self.bad or self.fd is None:
            raise ReaderUnavailable("invalidated")
        try:
            if self._guard() != self.binding:
                raise ReaderUnavailable("binding_changed")
            a = self._observe()
            if not self._unchanged_or_grew(self.last, a):
                raise ReaderUnavailable("invalidated")
            off = self.cursor.offset
            if off > a.st_size:
                raise ReaderUnavailable("truncated")
            if self.anchor and os.pread(self.fd, len(self.anchor), off-len(self.anchor)) != self.anchor:
                raise ReaderUnavailable("tail_changed")
            size = min(READ_LIMIT, a.st_size-off)
            chunk = os.pread(self.fd, size, off)
            if len(chunk) != size:
                raise ReaderUnavailable("short_read")
            end = off + size
            anchor = (self.anchor + chunk)[-ANCHOR_LIMIT:]
            if anchor and os.pread(self.fd, len(anchor), end-len(anchor)) != anchor:
                raise ReaderUnavailable("tail_changed")
            b = self._observe()
            if not self._unchanged_or_grew(a, b) or self._guard() != self.binding:
                raise ReaderUnavailable("source_changed")
            rows = self.cursor.feed(self.identity, off, a.st_size, chunk)
            self.last, self.anchor = b, anchor
            return rows, b.st_size - end
        except (OSError, ValueError, ReaderUnavailable):
            self.bad = True
            raise ReaderUnavailable("invalidated") from None

    def close(self):
        for key in ("fd", "dirfd"):
            fd = getattr(self, key, None)
            if fd is not None:
                os.close(fd)
                setattr(self, key, None)
