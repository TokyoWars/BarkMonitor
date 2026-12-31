"""Fixed local macOS process / disk-source observation, not certification.

No writes, new capture, signals, remote commands, or raw readback. Disk bytes
and process argv are NOT proof of bytes loaded at startup. The collector
must remain disabled until independent clock/inventory/ledger proof exists.
"""
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import stat
import subprocess
import sys

from gen2_live_log_observer import _directory, RUN, IDENTITY_FIELDS

LABEL = "local.barkprint.live.v04"
SCRIPT = "BarkPrint-Live/barkprint-v05-standalone.py"
CAPTURE = "BarkPrint-Live/capture"
MODEL = "BarkPrint-Development/0.5-dev1-20261216T222710Z/prototype.npz"
EXPECTED = {
    "script_sha256": "5dfb84023caa67dc3aac25494607b26b93017debd07fefdcee6e240c2515e9f2",
    "capture_sha256": "fe4394fd4c499716e80ff07743a4cb96a088d22fe869fb4810dd9988e18dc988",
    "model_sha256": "d90fb80faa02dd2321e9ca8d844de4d159679bcc23cda8094608b09abf4391b8",
}


def read_fixed(root, path, limit):
    parts = path.split("/")
    fd = os.dup(root)
    try:
        for part in parts[:-1]:
            new = _directory(fd, part)
            os.close(fd)
            fd = new
        f = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        try:
            before = os.fstat(f)
            if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= limit:
                raise ValueError("invalid file")
            data = bytearray()
            while len(data) <= limit:
                chunk = os.read(f, min(65536, limit + 1 - len(data)))
                if not chunk:
                    break
                data.extend(chunk)
            after = os.fstat(f)
            key = lambda st: (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
            if key(before) != key(after) or len(data) != before.st_size:
                raise ValueError("file changed")
            return bytes(data)
        finally:
            os.close(f)
    finally:
        os.close(fd)


def query(args):
    return subprocess.check_output(args, stdin=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, timeout=5, text=True, env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"})


def _os_snapshot(home, uid, pid, program, device, run):
    launch = run(["/bin/launchctl", "print", f"gui/{uid}/{LABEL}"])
    matches = re.findall(r"^\s*pid = ([0-9]+)\s*$", launch, re.M)
    if matches != [str(pid)]:
        raise ValueError("launch service PID mismatch")
    def ps(p, field):
        return run(["/bin/ps", "-ww", "-p", str(p), "-o", field + "="]).strip()
    def witness(p, args):
        if ps(p, "uid") != str(uid) or ps(p, "command") != " ".join(args):
            raise ValueError("process identity mismatch")
        started = ps(p, "lstart")
        if not started or "\n" in started:
            raise ValueError("process start unavailable")
        return (p, started)
    parent = witness(pid, program)
    children = run(["/usr/bin/pgrep", "-P", str(pid)]).split()
    if len(children) != 1 or not children[0].isdigit() or int(children[0]) <= 0:
        raise ValueError("capture child ambiguous")
    child = int(children[0])
    if ps(child, "ppid") != str(pid):
        raise ValueError("capture parent mismatch")
    return parent, witness(child, [str(home / CAPTURE), device])


def _check_status(status, now):
    if (not isinstance(status, dict) or not isinstance(status.get("run_id"), str)
        or not RUN.fullmatch(status["run_id"]) or type(status.get("pid")) is not int or status["pid"] <= 0):
        raise ValueError("invalid recorder identity")
    if status.get("status") != "running" or status.get("suppression") is not False:
        raise ValueError("recorder not eligible")
    if any(status.get(k) != v for k, v in EXPECTED.items()):
        raise ValueError("recorder fingerprint mismatch")
    for field in ("updated_utc", "last_packet_utc"):
        stamp = dt.datetime.fromisoformat(status[field])
        if stamp.utcoffset() != dt.timedelta(0) or not 0 <= (now - stamp).total_seconds() <= 30:
            raise ValueError("stale or future recorder observation")
    for field in ("sample_discontinuities", "clock_discontinuities", "invalid_sample_timestamps",
                  "audit_audio_missing", "audit_errors"):
        if type(status.get(field)) is not int or status[field] != 0:
            raise ValueError("recorder continuity or audit error")


def _observe(home, uid, run, now, *, private_binding=False):
    root = os.open(home, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        base = _directory(root, "BarkPrint-Live")
        try:
            def snapshot():
                s = json.loads(read_fixed(base, "status.json", 256*1024))
                _check_status(s, now())
                hold = json.loads(read_fixed(root, "BarkMonitor/retention-v05.json", 128*1024))
                if hold.get("hold") is not True or hold.get("enabled") is not False:
                    raise ValueError("evidence hold unavailable")
                cfg = json.loads(read_fixed(root, "BarkPrint-Live/config.json", 128*1024))
                device = cfg.get("uid")
                if (cfg.get("audit") is not True or cfg.get("capture_sha256") != EXPECTED["capture_sha256"]
                    or not isinstance(device, str) or not device or device != s.get("requested_uid")):
                    raise ValueError("capture configuration mismatch")
                pl = plistlib.loads(read_fixed(root, "Library/LaunchAgents/" + LABEL + ".plist", 128*1024))
                args = pl.get("ProgramArguments")
                if (pl.get("Label") != LABEL or "Program" in pl or not isinstance(args, list)
                    or len(args) != 3 or not isinstance(args[0], str) or not os.path.isabs(args[0])
                    or args[1:] != [str(home / SCRIPT), "--run"]):
                    raise ValueError("launch agent definition mismatch")
                for field, path, limit in (
                    ("script_sha256", SCRIPT, 1024*1024), ("capture_sha256", CAPTURE, 32*1024**2),
                    ("model_sha256", MODEL, 32*1024**2)):
                    if hashlib.sha256(read_fixed(root, path, limit)).hexdigest() != EXPECTED[field]:
                        raise ValueError("disk fingerprint mismatch")
                w = _os_snapshot(home, uid, s["pid"], args, device, run)
                return tuple(s[k] for k in IDENTITY_FIELDS), w, tuple(args), device
            first = snapshot()
            if first != snapshot():
                raise ValueError("recorder changed during observation")
            if private_binding:
                return first
            return {"local_process_and_disk_observed": True, "loaded_source_verified": False,
                    "clock_mapping_verified": False, "inventory_fence_verified": False,
                    "production_ready": False}
        finally:
            os.close(base)
    finally:
        os.close(root)


def observe():
    if sys.platform != "darwin" or os.getuid() == 0:
        raise ValueError("requires existing non-root local macOS owner session")
    return _observe(Path.home(), os.getuid(), query, lambda: dt.datetime.now(dt.timezone.utc))


def observe_binding():
    """Private in-process identity only; never serialize or export."""
    if sys.platform != "darwin" or os.getuid() == 0:
        raise ValueError("requires existing non-root local macOS owner session")
    return _observe(Path.home(), os.getuid(), query, lambda: dt.datetime.now(dt.timezone.utc), private_binding=True)


if __name__ == "__main__":
    try:
        print(json.dumps(observe(), sort_keys=True))
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError, plistlib.InvalidFileException):
        print("Local recorder observation unavailable", file=sys.stderr)
        sys.exit(1)
