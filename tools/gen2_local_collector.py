"""Source-only private shadow collector. No CLI or installation mechanism.

Call only with an independently established context, inventory fence, clock
bounds and trusted ledger anchor. This prototype does not attest any of them.
It neither runs the previous audit nor changes production capture or models.
"""
from gen2_context_plan import plan_for_hash
from gen2_shadow_batch import MAX_BATCH, prepare_batch
from gen2_clock_triage import triage


def collect_anchored_batch(*, context, records, segments, boundary, ledger,
                           expected_head, engine, guard, read_verified):
    """Use supplied anchor observations for a batch, failing closed on doubt.

    The caller must independently establish complete inventory and protection
    coverage, as well as the provenance of the observations. Triage of this
    batch alone says nothing about records not supplied here.
    """
    guard()
    candidates, quarantined, summary = triage(records, segments, boundary["cutoff_us"])
    if quarantined:
        raise ValueError("batch contains uncertain or boundary-crossing clocks")
    if not candidates:
        raise ValueError("empty candidate batch")
    head, features = collect_batch(context=context, candidates=candidates,
        boundary=boundary, ledger=ledger, expected_head=expected_head,
        engine=engine, guard=guard, read_verified=read_verified)
    return head, features, summary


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
