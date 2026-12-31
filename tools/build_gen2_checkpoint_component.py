"""Deterministically package the bounded Gen2 checkpoint component, not Gen2.

Development-only, no install, remote action, evidence or recorder changes.
The archive writes only the existing private create-once diagnostic checkpoint
if a local owner explicitly chooses its fixed capture action.
"""
import argparse
import hashlib
import io
from pathlib import Path
import zipfile

VERSION = "0.2-shadow-checkpoint"
FILES = {
    "__main__.py": "gen2_checkpoint_cli.py",
    "gen2_live_checkpoint.py": "gen2_live_checkpoint.py",
    "gen2_private_checkpoint.py": "gen2_private_checkpoint.py",
    "gen2_live_log_observer.py": "gen2_live_log_observer.py",
    "gen2_prefix_observer.py": "gen2_prefix_observer.py",
}

def build(source):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_STORED) as z:
        for dest, name in sorted(FILES.items()):
            info = zipfile.ZipInfo(dest, date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            z.writestr(info, (Path(source)/name).read_bytes())
    return output.getvalue()

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    raw = build(Path(__file__).parent)
    with args.output.open("xb") as f:
        f.write(raw)
    print(f"{VERSION} {hashlib.sha256(raw).hexdigest()}")

if __name__ == "__main__":
    main()
