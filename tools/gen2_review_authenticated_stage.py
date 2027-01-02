"""Source-only integration; not installed or an unattended authorization path.

An owner-enrolled, locally pinned signer must provide a verified receipt. The
caller owns the real update lock and must independently verify running process
identity after any eventual installation. No activation or runtime bypass.
"""
import ast
from pathlib import Path

from local_trust import verify, read_grant
from pinned_package import bind
from stage_bridge import stage_pinned
from gen2_review_integrity import verify_candidate


def dashboard_version(code):
    tree = ast.parse(code)
    values = [n.value.value for n in tree.body if isinstance(n, ast.Assign)
              and any(isinstance(t, ast.Name) and t.id == 'DASHBOARD_VERSION' for t in n.targets)
              and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str)]
    if len(values) != 1:
        raise ValueError('dashboard version identity unavailable')
    return values[0]


def authenticated_stage(*, release, lock, grant_root, receipt_raw, signature,
                        now, commit, package_raw, expected_active, reconstruct,
                        rc72_source, source_dir):
    lock.assert_held()
    grant = read_grant(grant_root)
    receipt = verify(receipt_raw, signature, grant_root, now=now, expected_commit=commit)
    if release.status()['selected_for_next_start'] != expected_active:
        raise ValueError('selected release changed')
    with release.db() as db:
        current = release.verified(db, expected_active)
    base = release.regular(release.payload_path(expected_active))
    pinned = bind(receipt, commit, package_raw, base, current['manifest'], reconstruct=reconstruct)
    verify_candidate(pinned.dashboard_bytes, authenticated_source_sha256=receipt.source_sha,
                     rc72_source=rc72_source, source_dir=Path(source_dir))
    if dashboard_version(pinned.dashboard_bytes) != '2.2.0-rc%d' % receipt.rc:
        raise ValueError('candidate source version does not match signed release')
    if read_grant(grant_root) != grant:
        raise ValueError('owner grant changed')
    lock.assert_held()
    return stage_pinned(release, receipt, commit, package_raw, expected_active=expected_active,
                        reconstruct=reconstruct, lock=lock)
