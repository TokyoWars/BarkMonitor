"""Private current-run prefix checkpoint prototype; not a verified fence.

No CLI, installer, training, or release activation. Status fingerprints are
reported values, not proof of the actual process. The caller must independently
protect the checkpoint digest and establish complete inventory and clock bounds.
"""
import os
import stat
from pathlib import Path

from gen2_live_log_observer import _directory, _status, IDENTITY_FIELDS
from gen2_prefix_observer import observe_prefix, verify_prior_prefix
from gen2_private_checkpoint import read_checkpoint, write_observations, LOGS, VERSION


def _checkpoint_dir(home):
    # Fixed dedicated location, never create or write into evidence directories.
    return Path(home) / "BarkMonitor-Gen2-Checkpoints"


def _same_run(first, second):
    if (first.get("status") != "running" or second.get("status") != "running" or
            any(first.get(k) != second.get(k) for k in IDENTITY_FIELDS)):
        raise ValueError("reported recorder identity changed")


def _same_directory(runs_fd, run_fd, run_id):
    opened = os.fstat(run_fd)
    current = os.stat(run_id, dir_fd=runs_fd, follow_symlinks=False)
    if (not stat.S_ISDIR(current.st_mode) or
            (opened.st_dev, opened.st_ino) != (current.st_dev, current.st_ino)):
        raise ValueError("run directory changed")


def _open_current(home):
    """Open fixed path components without following a final-component link."""
    fds = []
    try:
        homefd = os.open(home, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW); fds.append(homefd)
        base = _directory(homefd, "BarkPrint-Live"); fds.append(base)
        first = _status(base)
        if first.get("status") != "running":
            raise ValueError("recorder not reported running")
        runs = _directory(base, "runs"); fds.append(runs)
        run = _directory(runs, first["run_id"]); fds.append(run)
        return fds, first
    except BaseException:
        for fd in reversed(fds): os.close(fd)
        raise


def capture(home):
    """Write one create-only private checkpoint and return its digest locally."""
    fds, first = _open_current(home)
    try:
        _, base, runs, run = fds
        observations = {name: observe_prefix(name, dir_fd=run) for name in LOGS}
        # Recheck every prefix after the complete pass; no missing log is ignored.
        for name in LOGS:
            verify_prior_prefix(name, observations[name], dir_fd=run)
        _same_directory(runs, run, first["run_id"])
        _same_run(first, _status(base))
        identity = {key: first[key] for key in IDENTITY_FIELDS}
        digest = write_observations(_checkpoint_dir(home), observations, identity)
        return dict(checkpoint_sha256=digest, logs_observed=len(LOGS), checkpoint_schema=VERSION,
                    externally_anchored=False, inventory_fence_verified=False,
                    clock_mapping_verified=False, production_ready=False)
    finally:
        for fd in reversed(fds): os.close(fd)


def verify(home, expected_sha):
    """Compare current prefixes with a separately anchored private digest."""
    doc = read_checkpoint(_checkpoint_dir(home), expected_sha)
    fds, current = _open_current(home)
    try:
        _, base, runs, run = fds
        if any(current.get(k) != doc["source"].get(k) for k in IDENTITY_FIELDS):
            raise ValueError("reported source differs from checkpoint")
        checks = [verify_prior_prefix(name, doc["logs"][name], dir_fd=run) for name in LOGS]
        _same_directory(runs, run, current["run_id"])
        _same_run(current, _status(base))
        return dict(checkpoint_schema=VERSION, logs_matched=len(checks), logs_grew=sum(int(c["grew"]) for c in checks),
                    externally_anchored=False, inventory_fence_verified=False,
                    clock_mapping_verified=False, production_ready=False)
    finally:
        for fd in reversed(fds): os.close(fd)
