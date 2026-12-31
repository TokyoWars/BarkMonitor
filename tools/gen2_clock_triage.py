"""Private candidate triage for a future trusted local shadow collector.

This code only classifies independently supplied anchor observations. It does
not create anchors, certify a cutoff, read audio, or change evidence.
"""
from collections import Counter
from gen2_candidate_bounds import candidate_from_anchor
from gen2_prospective_ledger import valid_sha


def triage(records, segments, cutoff_us):
    """Keep uncertain or crossing time bounds out of the collector batch.

    Return private candidates and quarantined identities plus aggregate counts;
    all supplied provenance flags still require independent local verification.
    """
    if type(cutoff_us) is not int or cutoff_us < 0:
        raise ValueError("invalid cutoff")
    if not isinstance(records, (list, tuple)) or not isinstance(segments, (list, tuple)):
        raise ValueError("invalid observation set")
    candidates, quarantined, seen = [], [], set()
    counts = Counter()
    for record in records:
        if not isinstance(record, dict) or not valid_sha(record.get("sha")):
            raise ValueError("invalid identity")
        sha = record["sha"]
        if sha in seen:
            raise ValueError("duplicate identity")
        seen.add(sha)
        try:
            candidate = candidate_from_anchor(record, segments, cutoff_us)
        except ValueError:
            quarantined.append(sha)
            counts["clock_unverified_or_crossing"] += 1
        else:
            candidates.append(candidate)
            counts["candidate_bounds_supplied"] += 1
    return candidates, quarantined, dict(total=len(records),
        candidate_bounds_supplied=counts["candidate_bounds_supplied"],
        clock_unverified_or_crossing=counts["clock_unverified_or_crossing"],
        clock_mapping_verified=False, production_ready=False)
