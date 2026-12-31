"""Read-only aggregate recorder-log observation; no Gen2 certification."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat

LIMIT = 8 * 1024 * 1024
RUN = re.compile(r"\d{8}T\d{6}Z-[0-9a-f]{8}\Z")
SHA = re.compile(r"[0-9a-f]{64}\Z")
IDENTITY = ("run_id", "pid", "script_sha256", "capture_sha256", "model_sha256")


def directory(parent, name):
    return os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)


def status(base):
    fd = os.open("status.json", os.O_RDONLY | os.O_NOFOLLOW, dir_fd=base)
    try:
        s = os.fstat(fd)
        if not stat.S_ISREG(s.st_mode) or not 0 < s.st_size <= 262144:
            raise ValueError("invalid status")
        data = bytearray()
        while len(data) < s.st_size:
            part = os.read(fd, s.st_size - len(data))
            if not part:
                raise ValueError("incomplete status")
            data.extend(part)
        row = json.loads(data)
        if (not isinstance(row, dict) or not isinstance(row.get("run_id"), str)
                or not RUN.fullmatch(row["run_id"]) or row.get("status") != "running"
                or type(row.get("pid")) is not int or row["pid"] <= 0
                or any(not isinstance(row.get(k), str) or not SHA.fullmatch(row[k])
                       for k in IDENTITY[2:])):
            raise ValueError("invalid reported identity")
        return row
    finally:
        os.close(fd)


def prefix(run, name):
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=run)
    try:
        first = os.fstat(fd)
        if not stat.S_ISREG(first.st_mode) or not 0 <= first.st_size <= LIMIT:
            raise ValueError("invalid or oversized log")
        def digest():
            h = hashlib.sha256(); pos = 0; last = b""
            while pos < first.st_size:
                chunk = os.pread(fd, min(262144, first.st_size-pos), pos)
                if not chunk:
                    raise ValueError("short log")
                h.update(chunk); pos += len(chunk); last = chunk[-1:]
            return h.digest(), last
        a, last = digest(); b, _ = digest()
        after = os.fstat(fd)
        current = os.stat(name, dir_fd=run, follow_symlinks=False)
        if ((first.st_size and last != b"\n") or a != b or after.st_size < first.st_size
                or (current.st_dev, current.st_ino) != (first.st_dev, first.st_ino)
                or not stat.S_ISREG(current.st_mode)):
            raise ValueError("unstable log")
        return after.st_size > first.st_size, first.st_size == 0
    finally:
        os.close(fd)


def observe(home):
    homefd = os.open(home, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        base = directory(homefd, "BarkPrint-Live")
        try:
            first = status(base)
            runs = directory(base, "runs")
            try:
                run = directory(runs, first["run_id"])
                try:
                    observed = grew = empty = 0
                    for name in ("candidates.jsonl", "audits.jsonl", "coverage.jsonl"):
                        try:
                            appended, was_empty = prefix(run, name)
                        except (OSError, ValueError):
                            continue
                        observed += 1; grew += int(appended); empty += int(was_empty)
                finally:
                    os.close(run)
            finally:
                os.close(runs)
            second = status(base)
            if any(first[k] != second[k] for k in IDENTITY):
                raise ValueError("reported identity changed")
            return dict(logs_expected=3, logs_observed=observed,
                        logs_unavailable=3-observed, logs_grew=grew,
                        logs_empty_at_first=empty,
                        inventory_fence_verified=False, clock_mapping_verified=False,
                        production_ready=False)
        finally:
            os.close(base)
    finally:
        os.close(homefd)


if __name__ == "__main__":
    try:
        print(json.dumps(observe(Path.home()), sort_keys=True))
    except (OSError, ValueError, KeyError, TypeError) as e:
        print("Observation stopped:", type(e).__name__)
