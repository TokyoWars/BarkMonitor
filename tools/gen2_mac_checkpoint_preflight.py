"""Local read-only composition of recorder witness and existing v2 checkpoint.

No capture, installation, training, network, or independent attestation.
Only the fixed non-root Mac owner session may invoke the public entry point.
Never serialize private process identity, checkpoint digest or catalog rows.
"""
from pathlib import Path
from gen2_live_checkpoint import _checkpoint_dir, verify
from gen2_private_checkpoint import read_checkpoint, VERSION, LOGS
from gen2_live_log_observer import IDENTITY_FIELDS
from gen2_mac_recorder_witness import observe_binding
from gen2_recorder_prefix_catalog import private_catalog


def _verify(home, expected_sha, witness):
    before = witness()
    doc = read_checkpoint(_checkpoint_dir(home), expected_sha)
    if before[0] != tuple(doc["source"][key] for key in IDENTITY_FIELDS):
        raise ValueError("checkpoint does not bind observed recorder")
    result = verify(home, expected_sha)
    if result["checkpoint_schema"] != VERSION or result["logs_matched"] != len(LOGS):
        raise ValueError("incomplete checkpoint")
    claims = private_catalog(home, expected_sha)
    # Recheck prefix after catalog extraction, then check stable OS identity.
    latest = verify(home, expected_sha)
    if latest["logs_matched"] != len(LOGS) or witness() != before:
        raise ValueError("recorder changed during preflight")
    return {
        "checkpoint_schema": VERSION,
        "logs_matched": latest["logs_matched"],
        "logs_grew": latest["logs_grew"],
        "private_metadata_links": len(claims),
        "local_process_and_disk_observed": True,
        "loaded_source_verified": False,
        "externally_anchored": False,
        "inventory_fence_verified": False,
        "clock_mapping_verified": False,
        "training_membership_verified": False,
        "production_ready": False,
    }


def verify_local_checkpoint(expected_sha):
    return _verify(Path.home(), expected_sha, observe_binding)
