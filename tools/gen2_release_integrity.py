"""Offline release verification for the Gen2 dashboard draft.

The expected candidate digest must come from an independently authenticated
release record. This module does not authenticate such a record, change RC72's
runtime proof, install a release, or authorize an update.
"""
import hashlib
import hmac
import re

import gen2_build_dashboard_preflight_draft as builder

MAX_SOURCE_BYTES = 2 * 1024 * 1024


def verify_candidate(candidate, *, trusted_candidate_sha256, rc72_source, source_dir):
    """Verify exact external pin and reproduce candidate from pinned inputs."""
    if not isinstance(candidate, bytes) or not 0 < len(candidate) <= MAX_SOURCE_BYTES:
        raise ValueError('invalid candidate size or type')
    if not isinstance(trusted_candidate_sha256, str) or not re.fullmatch(r'[0-9a-f]{64}', trusted_candidate_sha256):
        raise ValueError('invalid external release pin')
    digest = hashlib.sha256(candidate).hexdigest()
    if not hmac.compare_digest(digest, trusted_candidate_sha256):
        raise ValueError('candidate does not match external release pin')
    rebuilt = builder.build(rc72_source, source_dir)
    if not hmac.compare_digest(candidate, rebuilt):
        raise ValueError('candidate differs from reproduced pinned sources')
    return {'source_sha256': digest, 'base_sha256': builder.BASE_SHA,
            'source_reproduced': True, 'manifest_authentication_verified': False,
            'runtime_integrity_updated': False, 'production_ready': False}
