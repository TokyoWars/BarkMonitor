"""Off-production Gen2 quarantine policy fixture.
Input is private metadata supplied by a future independently verified local
inventory/fence/clock observer. This pure function cannot attest the boundary,
historical upper bounds, capture origin, completeness, or membership. No I/O,
training, cutoff activation, evidence mutation or exposure of private rows.
"""
from collections import Counter, defaultdict
import re

HASH = re.compile(r"[0-9a-f]{64}\Z")
GAP = 120_000_000


def _int(x):
    return type(x) is int


def _hash(x):
    return isinstance(x, str) and HASH.fullmatch(x) is not None


def _time(row):
    a, b = row.get("start_us"), row.get("end_us")
    return (a, b) if _int(a) and _int(b) and 0 <= a < b else None


def partition_clean(records, cutoff, *, archived_upper_bounds=None,
                    protected_ids=(), prior_exposed_hashes=(), gap_us=GAP):
    """Return private assignments + aggregate summary, never certified results.

    An unresolved old row can cease blocking unrelated prospective candidates
    only if a separately attested prior-capture upper bound puts its entire
    possible interval strictly outside the candidate proximity gap. A known
    hash or time relationship still transmits quarantine/protection across
    components. Missing/uncertain current or unbounded data remain blocking.
    Historical fit eligibility is deliberately not decided by this function.
    """
    if not _int(cutoff) or cutoff < 0 or not _int(gap_us) or gap_us < 0:
        raise ValueError("invalid partition policy")
    quarantine_bounds = {} if archived_upper_bounds is None else dict(archived_upper_bounds)
    protected = set(protected_ids)
    exposed = set(prior_exposed_hashes)
    if any(not _hash(h) for h in exposed):
        raise ValueError("invalid exposed hash")
    rows, scopes, spans = {}, {}, {}
    for r in records:
        k = r.get("id")
        if not isinstance(k, str) or not k or k in rows:
            raise ValueError("invalid or duplicate identity")
        rows[k] = r
        t = _time(r)
        if t:
            spans[k] = t
        valid = t is not None and r.get("closed") is True and _hash(r.get("sha256"))
        scopes[k] = ("generation_1" if t[1] <= cutoff else
                     "generation_2" if t[0] >= cutoff else "bridge") if valid else "uncertified"
    if not protected.issubset(rows) or not set(quarantine_bounds).issubset(rows):
        raise ValueError("unknown hold or quarantine identity")

    isolated = set()
    for k, upper in quarantine_bounds.items():
        if not _int(upper) or upper < 0:
            raise ValueError("unverified upper bound")
        if k in spans and spans[k][1] > upper:
            raise ValueError("contradictory historical upper bound")
        if upper + gap_us < cutoff:
            isolated.add(k)

    unresolved = {k for k, v in scopes.items() if v == "uncertified"}
    blocking = (unresolved | set(quarantine_bounds)) - isolated
    parent = {k: k for k in rows}

    def root(k):
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    def join(a, b):
        a, b = root(a), root(b)
        if a != b:
            parent[max(a, b)] = min(a, b)

    # Partial metadata may still connect to a protected/unresolved component.
    by_hash = {}
    for k, r in rows.items():
        h = r.get("sha256")
        if _hash(h):
            if h in by_hash:
                join(k, by_hash[h])
            else:
                by_hash[h] = k
    frontier, end = None, -1
    for k in sorted(spans, key=lambda x: (*spans[x], x)):
        a, b = spans[k]
        if frontier is not None and a <= end + gap_us:
            join(k, frontier)
        if b > end:
            frontier, end = k, b
    groups = defaultdict(list)
    for k in rows:
        groups[root(k)].append(k)

    result = {}
    for group in groups.values():
        held = any(k in protected for k in group)
        uncertain = any(k in unresolved or k in quarantine_bounds for k in group)
        old_or_exposed = any(scopes[k] in ("generation_1", "bridge")
                             or (_hash(rows[k].get("sha256")) and rows[k]["sha256"] in exposed)
                             for k in group)
        for k in group:
            if k in isolated:
                state = "quarantined_historical"
            elif k in blocking:
                state = "blocking_unverified_scope"
            elif held:
                state = "protected_component"
            elif uncertain:
                state = "quarantined_connected_component"
            elif scopes[k] == "generation_1":
                state = "historical_requires_separate_fit_audit"
            elif scopes[k] == "bridge":
                state = "bridge_not_prospective"
            elif old_or_exposed:
                state = "historically_connected"
            elif blocking:
                state = "blocked_unverified_current_scope"
            else:
                state = "unassigned_requires_frozen_cohort"
            result[k] = dict(epoch=scopes[k], prospective=state)
    summary = dict(catalog_records=len(rows), components=len(groups),
                   isolated_historical_records=len(isolated),
                   blocking_unverified_records=len(blocking),
                   dispositions=dict(Counter(x["prospective"] for x in result.values())),
                   epoch_counts=dict(Counter(scopes.values())),
                   actual_boundary_verified=False, independent_cohort_verified=False,
                   training_membership_verified=False, production_ready=False)
    assert sum(summary["dispositions"].values()) == len(rows)
    return result, summary
