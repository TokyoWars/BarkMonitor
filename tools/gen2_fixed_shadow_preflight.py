"""Source-only fixed Gen2 preflight for a future locally authorized action.

No shell, caller-controlled path, remote endpoint, model fit or audit. This
module does NOT supply or bypass the dashboard's local authorization and lock;
the embedding service must enforce both before calling it. It writes one
create-only v2 diagnostic checkpoint under the existing fixed private path.
"""
from pathlib import Path
import re

import gen2_live_checkpoint as checkpoint
import gen2_mac_recorder_witness as witness
import gen2_mac_checkpoint_preflight as preflight
import gen2_prefix_observer as prefix


def observe():
    """Perform a fixed witness, v2 checkpoint and immediate recheck.

    This function alone is not an authorization or lock. No private values,
    including the checkpoint digest, leave the return value. Existing v2
    checkpoints are never replaced. A post-creation failure leaves the new
    checkpoint in place for inspection, with no automatic retry.
    """
    if type(prefix.MAX_BYTES) is not int or not 0 < prefix.MAX_BYTES <= 32*1024*1024:
        raise ValueError("isolated bounded prefix reader required")
    before = witness.observe_binding()
    first = checkpoint.capture(Path.home())
    if (not isinstance(first, dict) or first.get("checkpoint_schema") != 2 or
            first.get("logs_observed") != 4 or first.get("production_ready") is not False or
            first.get("externally_anchored") is not False or
            first.get("clock_mapping_verified") is not False or
            first.get("inventory_fence_verified") is not False or
            not isinstance(first.get("checkpoint_sha256"), str) or
            not re.fullmatch(r"[0-9a-f]{64}", first["checkpoint_sha256"])):
        raise ValueError("checkpoint not observed")
    second = preflight._verify(Path.home(), first["checkpoint_sha256"], witness.observe_binding)
    if (not isinstance(second, dict) or second.get("checkpoint_schema") != 2 or
            second.get("logs_matched") != 4 or second.get("production_ready") is not False or
            second.get("externally_anchored") is not False or
            second.get("clock_mapping_verified") is not False or
            second.get("inventory_fence_verified") is not False or
            second.get("loaded_source_verified") is not False or
            second.get("training_membership_verified") is not False or
            type(second.get("private_metadata_links")) is not int or second["private_metadata_links"] < 0 or
            type(second.get("logs_grew")) is not int or not 0 <= second["logs_grew"] <= 4):
        raise ValueError("checkpoint recheck failed")
    if witness.observe_binding() != before:
        raise ValueError("recorder changed around checkpoint")
    # The verifier compares private OS-observed and checkpoint identity at
    # discrete points; it does not prove loaded bytes, clock or external anchor.
    return dict(state="observed_not_certified", logs_observed=4, logs_matched=4,
                logs_grew=second["logs_grew"], private_metadata_links=second["private_metadata_links"],
                local_process_and_disk_observed=True,
                reported_identity_linked=True, loaded_source_verified=False, externally_anchored=False,
                clock_mapping_verified=False, inventory_fence_verified=False,
                training_membership_verified=False, production_ready=False)
