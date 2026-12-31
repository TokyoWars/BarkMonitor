"""Read-only observation of an existing local append-only log prefix.

This is not a recorder fence, inventory certification, clock proof, or release
approval. The caller must select and validate the parent directory and source.
No log content or private paths are returned.
"""
import hashlib
import os
import re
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
                    private_file_identity=(first.st_dev, first.st_ino),
                    empty_at_first=first.st_size == 0,
                    grew=after.st_size > first.st_size,
                    inventory_fence_verified=False, clock_mapping_verified=False,
                    production_ready=False)
    finally:
        os.close(fd)


def verify_prior_prefix(path, previous, *, dir_fd=None):
    """Recheck a private earlier prefix, permitting an appended tail.

    The caller must protect the observation against replacement and choose a
    trusted path. It cannot detect changes later restored to the same bytes;
    it is not a complete inventory or UTC proof.
    """
    if not isinstance(previous, dict):
        raise ValueError("invalid prior observation")
    length = previous.get("observed_bytes")
    expected = previous.get("prefix_sha256")
    identity = previous.get("private_file_identity")
    if (type(length) is not int or not 0 <= length <= MAX_BYTES or
            not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected) or
            not isinstance(identity, (tuple, list)) or len(identity) != 2 or
            any(type(x) is not int or x < 0 for x in identity)):
        raise ValueError("invalid prior observation")
    if not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "pread"):
        raise ValueError("required file safety features unavailable")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=dir_fd)
    try:
        first = os.fstat(fd)
        if (not stat.S_ISREG(first.st_mode) or first.st_size < length or
                (first.st_dev, first.st_ino) != tuple(identity)):
            raise ValueError("prior file identity or length changed")
        a, last = _prefix_hash(fd, length)
        b, _ = _prefix_hash(fd, length)
        after = os.fstat(fd)
        current = os.stat(path, dir_fd=dir_fd, follow_symlinks=False)
        if (a != expected or b != expected or (length and last != b"\n") or
                after.st_size < length or not stat.S_ISREG(current.st_mode) or
                (current.st_dev, current.st_ino) != tuple(identity)):
            raise ValueError("prior prefix changed")
        return dict(prefix_matches=True, grew=after.st_size > length,
                    inventory_fence_verified=False, clock_mapping_verified=False,
                    production_ready=False)
    finally:
        os.close(fd)
