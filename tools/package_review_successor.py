"""Build a candidate package for verification. Does not authorize publication."""
import base64
import hashlib
import json
from pathlib import Path
import struct
import zlib
import gen2_build_review_successor as builder


def package(base, source_dir, previous_manifest):
    sha = lambda b: hashlib.sha256(b).hexdigest()
    if previous_manifest['version'] != '2.2.0-rc72' or previous_manifest['sha256'] != sha(base):
        raise ValueError('Unexpected release baseline')
    candidate = builder.build(base, source_dir)
    manifest = dict(previous_manifest, version='2.2.0-rc73', sha256=sha(candidate))
    # A literal delta is supported by the installed updater. Bound its size.
    delta = zlib.compress(b'L' + struct.pack('>I', len(candidate)) + candidate, 9)
    result = dict(format=1, base_sha256=sha(base), manifest=manifest,
                  delta=base64.b64encode(delta).decode('ascii'))
    if len(json.dumps(result).encode()) > 2 * 1024 * 1024:
        raise ValueError('Package exceeds updater limit')
    return result
