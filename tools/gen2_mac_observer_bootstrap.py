"""One-shot source-pinned, read-only recorder log observation.

Fetches development source with existing Git credentials into the existing Git
object store, executes two exact hash-pinned files in a temporary directory,
and returns only aggregate observations. No collector install or activation.
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

COMMIT = "66dee4eb177089feb0762843817782351b2be8c4"
BRANCH = "gen2-rc72-feature-integration-20261230"
REPO_URL = "https://github.com/TokyoWars/BarkMonitor.git"
FILES = {
    "gen2_prefix_observer.py": "65e1f55fcb5708fd494adc195f90bb8b4ec97a0dcf81979ae7011d9c95c7f5a3",
    "gen2_live_log_observer.py": "8398c2b579f985cfe415b97ddfb9169719c46161f55c66722cd9b704a29c1b2d",
}
FILE_LIMIT = 64 * 1024


def run(home):
    source = Path(home) / "BarkMonitor-Source"
    if not source.is_dir() or source.is_symlink():
        raise ValueError("existing Git source directory unavailable")
    git = ["/usr/bin/git", "-C", str(source), "-c", "core.hooksPath=/dev/null",
           "-c", "fetch.recurseSubmodules=false"]
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    subprocess.run(git + ["fetch", "--no-tags", "--no-recurse-submodules",
        "--no-write-fetch-head", REPO_URL, "refs/heads/" + BRANCH],
        env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        check=True, timeout=60)
    data = {}
    for name, expected in FILES.items():
        obj = COMMIT + ":tools/" + name
        size = int(subprocess.check_output(git + ["cat-file", "-s", obj],
                    env=env, stderr=subprocess.DEVNULL, timeout=5))
        if not 0 < size <= FILE_LIMIT:
            raise ValueError("invalid source size")
        raw = subprocess.check_output(git + ["show", obj], env=env,
                    stderr=subprocess.DEVNULL, timeout=5)
        if len(raw) != size or hashlib.sha256(raw).hexdigest() != expected:
            raise ValueError("source verification failed")
        data[name] = raw
    with tempfile.TemporaryDirectory(prefix="barkmonitor-observe-") as tmp:
        for name, raw in data.items():
            (Path(tmp) / name).write_bytes(raw)
        sys.path.insert(0, tmp)
        sys.dont_write_bytecode = True
        from gen2_live_log_observer import observe_current_run
        import gen2_prefix_observer
        # Bound I/O on the active recorder: at most 8 MiB per log per pass.
        gen2_prefix_observer.MAX_BYTES = 8 * 1024 * 1024
        return observe_current_run(Path(home))


if __name__ == "__main__":
    try:
        print(json.dumps(run(Path.home()), sort_keys=True))
    except (OSError, ValueError, subprocess.SubprocessError, ImportError) as e:
        print("Observation stopped:", type(e).__name__, file=sys.stderr)
        sys.exit(1)
