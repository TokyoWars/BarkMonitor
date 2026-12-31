"""Create private collector inputs from supplied clock-anchor observations.

The caller is responsible for verifying source and anchor attestations before
calling this prototype. It does not establish a fence or approve a cutover.
"""
from gen2_clock_anchor import recording_bounds
from gen2_clock_bounds import classify
from gen2_prospective_ledger import valid_sha


def candidate_from_anchor(record, segments, cutoff_us):
    if not isinstance(record, dict) or not valid_sha(record.get("sha")):
        raise ValueError("invalid recording identity")
    bounds = recording_bounds(record, segments)
    epoch = classify(bounds, cutoff_us)
    if epoch not in ("generation_1", "generation_2"):
        raise ValueError("uncertified or crossing clock bounds")
    return dict(sha=record["sha"], start_us=bounds["start_low_us"],
                end_us=bounds["end_high_us"])
