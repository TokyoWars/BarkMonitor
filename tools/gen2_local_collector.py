"""Source-only private shadow collector. No CLI or installation mechanism.

Call only with an independently established context, inventory fence, clock
bounds and trusted ledger anchor. This prototype does not attest any of them.
It neither runs the previous audit nor changes production capture or models.
"""
from gen2_context_plan import plan_for_hash
from gen2_shadow_batch import MAX_BATCH, prepare_batch


def collect_batch(*, context, candidates, boundary, ledger, expected_head,
                  engine, guard, read_verified):
    """Prepare records against an already recorded exact boundary.

    Each candidate contains a hash and caller-verified conservative clock
    bounds. No guessed timestamps, raw data, or membership claims are emitted.
    The returned head requires separate trusted anchoring by the caller.
    """
    if not isinstance(candidates, (list, tuple)) or not 0 < len(candidates) <= MAX_BATCH:
        raise ValueError("invalid candidate count")
    if not isinstance(boundary, dict):
        raise ValueError("invalid boundary")
    guard()
    head, _, state = ledger._read()
    if head != expected_head or state["boundary"] != boundary:
        raise ValueError("ledger head or boundary mismatch")
    cutoff = boundary["cutoff_us"]
    plans = []
    seen = set()
    for candidate in candidates:
        if not isinstance(candidate, dict) or set(candidate) != {"sha", "start_us", "end_us"}:
            raise ValueError("invalid candidate")
        if candidate["sha"] in seen:
            raise ValueError("duplicate candidate")
        seen.add(candidate["sha"])
        plans.append(plan_for_hash(context, candidate["sha"],
            start_us=candidate["start_us"], end_us=candidate["end_us"], cutoff_us=cutoff))
    guard()
    return prepare_batch(engine, context, plans, guard, read_verified, ledger, expected_head)
