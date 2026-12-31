"""Off-production batch wiring for the RC72 feature bridge and ledger.

The caller must establish and protect the local boundary, anchor the ledger
head independently, and provide the existing verified-record reader. This
module provides no installer, remote access, model training, or certification.
"""
from gen2_rc72_feature_ingest import prepare_one

MAX_BATCH = 64


def prepare_batch(engine, context, plans, guard, read_verified, ledger, expected_head):
    """Prepare a bounded private batch; commit all record events or none.

    Feature matrices are returned only after the ledger transaction succeeds.
    The returned head must be anchored by the trusted caller before use.
    """
    if not isinstance(plans, (list, tuple)) or not 0 < len(plans) <= MAX_BATCH:
        raise ValueError("invalid batch size")
    events, features = [], []
    for plan in plans:
        guard()
        event, data = prepare_one(engine, context, plan, guard, read_verified)
        events.append(("record", event))
        features.append(data)
    guard()
    head = ledger.append_batch(events, expected_head)
    return head, features
