"""Owner-local private feature spool for bounded Research67 shadow fitting.

No raw audio, remote API, local activation, authorization, or production store
writes. The trusted local caller supplies an independently anchored ledger,
verified context, and a current guard. This is not that trusted collector.
"""
import json
import os
from pathlib import Path
import stat
import struct
import numpy as np

from gen2_prospective_ledger import valid_sha
from gen2_research67_fit import checked, fit_any_bark
from gen2_rc72_feature_ingest import prepare_one

ROOT = "BarkMonitor-Gen2-Private"
MAX_FILE = 32 * 1024**2
MAX_HEADER = 2 * 1024**2
MAX_TOTAL = 8 * 1024**3
MAX_RECORDS = 50000
MAX_BATCH = 64


def _directory(parent, name, create=False):
    if create:
        try:
            os.mkdir(name, mode=0o700, dir_fd=parent)
        except FileExistsError:
            pass
    fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    st = os.fstat(fd)
    if st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) != 0o700:
        os.close(fd)
        raise ValueError("private directory protection")
    return fd


def _regular(st):
    if (not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid()
            or stat.S_IMODE(st.st_mode) != 0o600 or st.st_nlink != 1
            or not 0 < st.st_size <= MAX_FILE):
        raise ValueError("private feature file protection or size")


def _name(h):
    if not valid_sha(h):
        raise ValueError("record identity")
    return h + ".feature"


def _encode(record, data):
    n, p, f, labels, recipe = checked(record, data)
    header = json.dumps(dict(frame_count=n, count=len(p), labels=labels,
                             recipe_sha=recipe), sort_keys=True,
                        separators=(",", ":"), allow_nan=False).encode()
    if not 0 < len(header) <= MAX_HEADER:
        raise ValueError("feature header bound")
    raw = struct.pack(">I", len(header)) + header + p.tobytes() + f.tobytes()
    if len(raw) > MAX_FILE:
        raise ValueError("feature file bound")
    return raw


def _decode(record, raw):
    if not 4 < len(raw) <= MAX_FILE:
        raise ValueError("feature file bound")
    size = struct.unpack(">I", raw[:4])[0]
    if not 0 < size <= MAX_HEADER or 4 + size >= len(raw):
        raise ValueError("feature header bound")
    h = json.loads(raw[4:4+size])
    if not isinstance(h, dict) or set(h) != {"frame_count","count","labels","recipe_sha"}:
        raise ValueError("feature header schema")
    count = h.pop("count")
    if type(count) is not int or count <= 0 or len(raw) != 4 + size + count * 264:
        raise ValueError("feature byte count")
    offset = 4 + size
    h["positions"] = np.frombuffer(raw, "<i8", count=count, offset=offset)
    h["matrix"] = np.frombuffer(raw, "<f4", count=count*64,
                                offset=offset+count*8).reshape(count,64)
    checked(record,h)
    return h


class FeatureSpool:
    """Explicit local shadow session, keyed by an independently anchored digest.

    A spool is create-only. No automatic cleanup, overwrites, or retry after a
    partial write/failed ledger commit. Orphans fail the exact membership check.
    """
    def __init__(self, home, session_sha, *, create=False):
        if not valid_sha(session_sha):
            raise ValueError("session digest")
        self.fd = None
        homefd = os.open(Path(home), os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            if os.fstat(homefd).st_uid != os.getuid():
                raise ValueError("home ownership")
            root = _directory(homefd, ROOT, create)
            try:
                if create:
                    # Unlike the common root, a session may never be reopened
                    # in create mode: a failed prior attempt is not retried.
                    os.mkdir(session_sha, 0o700, dir_fd=root)
                    os.fsync(root)
                self.fd = _directory(root, session_sha)
            finally:
                os.close(root)
        finally:
            os.close(homefd)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    def inventory(self):
        names = os.listdir(self.fd)
        if len(names) > MAX_RECORDS:
            raise ValueError("feature count bound")
        total = 0
        for name in names:
            if not name.endswith(".feature") or not valid_sha(name[:-8]):
                raise ValueError("unexpected private file")
            st = os.stat(name, dir_fd=self.fd, follow_symlinks=False)
            _regular(st)
            total += st.st_size
        if total > MAX_TOTAL:
            raise ValueError("feature storage bound")
        return frozenset(n[:-8] for n in names), total

    def put(self, record, data):
        if record["disposition"] != "eligible":
            raise ValueError("protected or excluded feature")
        raw = _encode(record, data)
        # Caller holds the shared private session lock. No reuse or overwrite.
        fd = os.open(_name(record["sha"]), os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,
                     0o600, dir_fd=self.fd)
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.fsync(self.fd)

    def get(self, record):
        if record["disposition"] != "eligible":
            raise ValueError("protected or excluded feature")
        fd = os.open(_name(record["sha"]),os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,
                     dir_fd=self.fd)
        with os.fdopen(fd,"rb") as f:
            before = os.fstat(f.fileno()); _regular(before)
            raw = f.read(MAX_FILE+1)
            after = os.fstat(f.fileno())
        if (len(raw)!=before.st_size or
            (before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns,before.st_ctime_ns)
            != (after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns,after.st_ctime_ns)):
            raise ValueError("private feature changed")
        return _decode(record,raw)


def stage_batch(engine, context, plans, guard, read_verified, ledger,
                expected_head, spool, anchor):
    """Stream committed feature bags to private disk before ledger publication.

    On failure retain partial files, do not fit or silently omit a member.
    External anchor must persist and independently verify each ledger head.
    """
    if not isinstance(plans,(tuple,list)) or not 0<len(plans)<=MAX_BATCH:
        raise ValueError("batch size")
    guard()
    selected,_=ledger.staging_plan(expected_head)
    seen,total=spool.inventory()
    if seen!=set(selected):
        raise ValueError("spool is incomplete, orphaned or no longer eligible")
    if anchor(expected_head)!=expected_head:
        raise ValueError("staged input anchor mismatch")
    events = []
    pending = set()
    for plan in plans:
        guard()
        h=plan["sha"]
        if h in seen or h in pending:
            raise ValueError("duplicate staged feature")
        pending.add(h)
        if len(seen)+len(pending)>MAX_RECORDS or total+MAX_FILE>MAX_TOTAL:
            raise ValueError("private spool bound")
        event,data=prepare_one(engine,context,plan,guard,read_verified,committed=True)
        spool.put(event,data)
        total += os.stat(_name(h),dir_fd=spool.fd,follow_symlinks=False).st_size
        events.append(("record",event))
    guard()
    head=ledger.append_batch(events,expected_head)
    if anchor(head)!=head:
        raise ValueError("staged membership anchor mismatch")
    guard()
    return head


def fit_staged(ledger, expected_head, spool, guard, anchor):
    """No feature contents read by learner before durable exposure reservation."""
    guard()
    selected,_=ledger.representation_plan(expected_head)
    present,_=spool.inventory()
    if present!=set(selected):
        raise ValueError("spool is incomplete, orphaned or no longer eligible")
    def stream():
        for h in sorted(selected):
            guard()
            yield h,spool.get(selected[h])
    return fit_any_bark(ledger,expected_head,stream(),guard,anchor)
