"""Read-only observation of an existing local append-only log prefix.

This is not a recorder fence, inventory certification, clock proof, or release
approval. The caller must select and validate the parent directory and source.
No log content or private paths are returned.
"""
import hashlib
import os
import stat

MAX_BYTES = 128 * 1024 * 1024
CHUNK = 256 * 1024


def _prefix_hash(fd, length):
    digest = hashlib.sha256()
    offset = 0
    last = b""
    while offset < length:
        block = os.pread(fd, min(CHUNK, length - offset), offset)
        if not block:
            raise ValueError("prefix shortened")
        digest.update(block)
        last = block[-1:]
        offset += len(block)
    return digest.hexdigest(), last


def observe_prefix(path, *, dir_fd=None):
    """Observe the initially sized prefix twice without modifying the file.

    Growth after the first size observation is allowed, but an incomplete last
    line, a replaced path or any changed prefix fails closed. This observation
    cannot establish append-only behavior outside the observation window.
    """
    if not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "pread"):
        raise ValueError("required file safety features unavailable")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=dir_fd)
    try:
        first = os.fstat(fd)
        if not stat.S_ISREG(first.st_mode) or not 0 <= first.st_size <= MAX_BYTES:
            raise ValueError("invalid or oversized log")
        identity = (first.st_dev, first.st_ino)
        a, last = _prefix_hash(fd, first.st_size)
        if first.st_size and last != b"\n":
            raise ValueError("incomplete last line")
        b, _ = _prefix_hash(fd, first.st_size)
        after = os.fstat(fd)
        current = os.stat(path, dir_fd=dir_fd, follow_symlinks=False)
        if (a != b or after.st_size < first.st_size or
                (current.st_dev, current.st_ino) != identity or
                not stat.S_ISREG(current.st_mode)):
            raise ValueError("prefix or file changed")
        return dict(observed_bytes=first.st_size, prefix_sha256=a,
                    empty_at_first=first.st_size == 0,
                    grew=after.st_size > first.st_size,
                    inventory_fence_verified=False, clock_mapping_verified=False,
                    production_ready=False)
    finally:
        os.close(fd)
