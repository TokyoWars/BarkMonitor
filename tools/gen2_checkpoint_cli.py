"""Local development-only current-run checkpoint tool; not Gen2 activation.

Uses only Python standard libraries. It writes a private create-only diagnostic
checkpoint under ~/BarkMonitor-Gen2-Checkpoints, never in evidence folders.
The digest must be independently preserved by the operator. The result cannot
prove complete inventory, real process identity, or UTC accuracy.
"""
import argparse
import json
import os
from pathlib import Path
import sys

from gen2_live_checkpoint import capture, verify
import gen2_prefix_observer

# Limit disk reads on the live Mac. Oversized logs stop the diagnostic rather
# than being silently omitted or scanned in full.
gen2_prefix_observer.MAX_BYTES = 8 * 1024 * 1024


def main(argv=None):
    parser = argparse.ArgumentParser(description="Gen2 checkpoint observation (development only)")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("capture", help="create one private checkpoint")
    checker = sub.add_parser("verify", help="recheck an existing private checkpoint")
    checker.add_argument("checkpoint_sha256", help="independently saved checkpoint digest")
    args = parser.parse_args(argv)
    home = Path.home()
    os.umask(0o077)
    if args.action == "capture":
        directory = home / "BarkMonitor-Gen2-Checkpoints"
        try:
            directory.mkdir(mode=0o700)
        except FileExistsError:
            pass  # The checkpoint writer checks ownership, mode and symlinks.
        result = capture(home)
    else:
        result = verify(home, args.checkpoint_sha256)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except FileExistsError:
        print("Stopped: a checkpoint already exists; nothing was overwritten.", file=sys.stderr)
        sys.exit(1)
    except FileNotFoundError:
        print("Stopped: a required fixed directory or file is unavailable.", file=sys.stderr)
        sys.exit(1)
    except (OSError, ValueError, KeyError, TypeError) as e:
        # Avoid exposing private recording paths or individual log entries.
        print("Stopped:", type(e).__name__, file=sys.stderr)
        sys.exit(1)
