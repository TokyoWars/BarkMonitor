"""Private draft checkpoint storage for prefix observations; not a fence.

The caller must independently secure an external expected digest and protect
the directory. This module does not verify completeness, clock provenance,
model exposure, or production readiness. It never touches recorder files.
"""
import hashlib
import json
import os
import re
import stat

NAME = "gen2-prefix-checkpoint-v2.json"
VERSION = 2
MAX_BYTES = 16384
SHA = re.compile(r"[0-9a-f]{64}\Z")
LOGS = frozenset(("candidates.jsonl", "audits.jsonl", "coverage.jsonl",
                  "v05-standalone-blocks.jsonl"))
RUN = re.compile(r"\d{8}T\d{6}Z-[0-9a-f]{8}\Z")
SOURCE_FIELDS = frozenset(("run_id", "pid", "script_sha256", "capture_sha256", "model_sha256"))


def _validate(doc):
    if (not isinstance(doc, dict) or set(doc) != {"version", "source", "logs"} or
            type(doc["version"]) is not int or doc["version"] != VERSION):
        raise ValueError("invalid checkpoint schema")
    source = doc["source"]
    if (not isinstance(source, dict) or set(source) != SOURCE_FIELDS or
            not isinstance(source["run_id"], str) or not RUN.fullmatch(source["run_id"]) or
            type(source["pid"]) is not int or source["pid"] <= 0 or
            any(not isinstance(source[k], str) or not SHA.fullmatch(source[k])
                for k in ("script_sha256", "capture_sha256", "model_sha256"))):
        raise ValueError("invalid reported source identity")
    if not isinstance(doc["logs"], dict) or set(doc["logs"]) != LOGS:
        raise ValueError("incomplete log set")
    for item in doc["logs"].values():
        if not isinstance(item, dict) or set(item) != {"observed_bytes", "prefix_sha256", "private_file_identity"}:
            raise ValueError("invalid log observation")
        size, sha, identity = item["observed_bytes"], item["prefix_sha256"], item["private_file_identity"]
        if (type(size) is not int or not 0 <= size <= 128*1024*1024 or
                not isinstance(sha, str) or not SHA.fullmatch(sha) or
                not isinstance(identity, (tuple, list)) or len(identity) != 2 or
                any(type(x) is not int or x < 0 for x in identity)):
            raise ValueError("invalid log identity")


def _directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    info = os.fstat(fd)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        os.close(fd)
        raise ValueError("checkpoint directory must be private and owned")
    return fd


def write_checkpoint(directory, observations, source):
    """Create once, never replace. A crash can leave a partial file.

    Return its digest for a separately controlled anchor. An existing file is
    never modified, including after interrupted creation.
    """
    doc = {"version": VERSION, "source": source, "logs": observations}
    _validate(doc)
    raw = json.dumps(doc, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    if len(raw) > MAX_BYTES:
        raise ValueError("checkpoint too large")
    parent = _directory(directory)
    try:
        fd = os.open(NAME, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600, dir_fd=parent)
        try:
            with os.fdopen(fd, "wb") as output:
                output.write(raw)
                output.flush()
                os.fsync(output.fileno())
        except BaseException:
            # Leave an incomplete file in place. Never guess whether it is safe
            # to replace after a failed or interrupted write.
            raise
    finally:
        os.close(parent)
    return hashlib.sha256(raw).hexdigest()


def write_observations(directory, observed, source):
    """Store only the private prefix fields needed for later comparison.

    The caller supplies all four source observations; this function does not
    establish that they were captured under one consistent recorder boundary.
    """
    if not isinstance(observed, dict) or set(observed) != LOGS:
        raise ValueError("incomplete observations")
    keys = ("observed_bytes", "prefix_sha256", "private_file_identity")
    try:
        selected = {name: {k: observed[name][k] for k in keys} for name in LOGS}
    except (KeyError, TypeError):
        raise ValueError("invalid observations") from None
    return write_checkpoint(directory, selected, source)


def read_checkpoint(directory, expected_sha):
    """Read only if independently supplied anchor and strict schema match."""
    if not isinstance(expected_sha, str) or not SHA.fullmatch(expected_sha):
        raise ValueError("external anchor required")
    parent = _directory(directory)
    try:
        fd = os.open(NAME, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=parent)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or
                    info.st_mode & 0o077 or not 0 < info.st_size <= MAX_BYTES):
                raise ValueError("unsafe checkpoint")
            chunks = bytearray()
            while len(chunks) < info.st_size:
                b = os.read(fd, info.st_size - len(chunks))
                if not b:
                    raise ValueError("incomplete checkpoint")
                chunks.extend(b)
            raw = bytes(chunks)
            if hashlib.sha256(raw).hexdigest() != expected_sha:
                raise ValueError("checkpoint anchor mismatch")
            doc = json.loads(raw)
            _validate(doc)
            return doc
        finally:
            os.close(fd)
    finally:
        os.close(parent)
