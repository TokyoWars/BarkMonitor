"""Build private feature-bridge plans from a reconciled local context.

The caller must independently verify clock bounds, the inventory fence and
the cutoff. This module does not attest them or access actual recordings.
"""
from gen2_rc72_feature_ingest import context_commitment
from gen2_prospective_ledger import digest, valid_sha


def plan_for_hash(context, recording_sha, *, start_us, end_us, cutoff_us):
    """Bind all known aliases to current private catalog and hold snapshots.

    A returned plan is a candidate for the bridge, not evidence of eligibility
    or an independently verified clock. The bridge rechecks protection and
    original bytes before it produces features.
    """
    if not valid_sha(recording_sha):
        raise ValueError("invalid recording hash")
    if any(type(x) is not int or x < 0 for x in (start_us, end_us, cutoff_us)):
        raise ValueError("invalid clock bounds")
    if not start_us < end_us or start_us < cutoff_us < end_us:
        raise ValueError("invalid or crossing boundary")
    catalog = context["catalog"]
    ids = sorted(k for k, value in catalog.items() if value["sha256"] == recording_sha)
    if not ids:
        raise ValueError("recording absent from catalog")
    groups = {context["groups"][key] for key in ids}
    if len(groups) != 1:
        raise ValueError("alias group mismatch")
    group = groups.pop()
    if not valid_sha(group) or group in context["protected"]:
        raise ValueError("protected group")
    if any(context["direct"][key] or key in context["extra"] for key in ids):
        raise ValueError("held or unresolved identity")
    return dict(sha=recording_sha, group_sha=group, record_ids=ids,
                start_us=start_us, end_us=end_us, cutoff_us=cutoff_us,
                snapshot_sha=digest(context["snapshot"]),
                pool_sha=digest(context["pool"]),
                context_sha=context_commitment(context), disposition="eligible")
