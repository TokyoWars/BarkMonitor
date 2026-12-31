"""Private, read-only current-run log observation; not a certified fence.

Fixed BarkPrint paths only. Returns aggregate availability, never log content,
recording identities or hashes. It does not execute an audit or activate Gen2.
"""
import json
import os
import re
import stat

from gen2_prefix_observer import observe_prefix

RUN = re.compile(r"\d{8}T\d{6}Z-[0-9a-f]{8}\Z")
SHA = re.compile(r"[0-9a-f]{64}\Z")
LOGS = ("candidates.jsonl", "audits.jsonl", "coverage.jsonl")
STATUS_LIMIT = 256 * 1024
IDENTITY_FIELDS = ("run_id", "pid", "script_sha256", "capture_sha256", "model_sha256")


def _directory(parent_fd, name):
    if not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_DIRECTORY"):
        raise ValueError("safe directory access unavailable")
    return os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)


def _status(base_fd):
    fd = os.open("status.json", os.O_RDONLY | os.O_NOFOLLOW, dir_fd=base_fd)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= STATUS_LIMIT:
            raise ValueError("invalid status file")
        data = bytearray()
        while len(data) < info.st_size:
            chunk = os.read(fd, info.st_size - len(data))
            if not chunk:
                raise ValueError("incomplete status")
            data.extend(chunk)
        obj = json.loads(data)
        if not isinstance(obj, dict) or not isinstance(obj.get("run_id"), str) or not RUN.fullmatch(obj["run_id"]):
            raise ValueError("invalid run status")
        if type(obj.get("pid")) is not int or obj["pid"] <= 0:
            raise ValueError("invalid reported process identity")
        if any(not isinstance(obj.get(k), str) or not SHA.fullmatch(obj[k])
               for k in ("script_sha256", "capture_sha256", "model_sha256")):
            raise ValueError("invalid reported source fingerprint")
        return obj
    finally:
        os.close(fd)


def observe_current_run(home):
    """Observe fixed logs in one active run and verify the run did not change.

    Requires a trusted home directory. Missing, active partial, or
    unobservable logs count as unavailable. Empty means only that the log
    had zero bytes at the first read, not that no activity occurred. This does not
    check other runs, labels, open files, timestamp bounds, or process identity.
    """
    home_fd = os.open(home, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        base_fd = _directory(home_fd, "BarkPrint-Live")
        try:
            first = _status(base_fd)
            if first.get("status") != "running":
                raise ValueError("recorder not reported running")
            runs_fd = _directory(base_fd, "runs")
            try:
                run_fd = _directory(runs_fd, first["run_id"])
                try:
                    observed = 0
                    grew = 0
                    empty = 0
                    for name in LOGS:
                        try:
                            result = observe_prefix(name, dir_fd=run_fd)
                        except (OSError, ValueError):
                            continue
                        observed += 1
                        grew += int(result["grew"])
                        empty += int(result["empty_at_first"])
                finally:
                    os.close(run_fd)
            finally:
                os.close(runs_fd)
            second = _status(base_fd)
            if (second.get("status") != "running" or
                    any(second.get(k) != first.get(k) for k in IDENTITY_FIELDS)):
                raise ValueError("reported recorder identity changed")
            return dict(logs_expected=len(LOGS), logs_observed=observed,
                        logs_unavailable=len(LOGS)-observed, logs_grew=grew,
                        logs_empty_at_first=empty,
                        inventory_fence_verified=False, clock_mapping_verified=False,
                        production_ready=False)
        finally:
            os.close(base_fd)
    finally:
        os.close(home_fd)
