"""Source-only snapshot guard for a fixed, local Gen2 preview. No I/O or writes.

The trusted local collector must supply complete, fenced inventory and revision
metadata. A successful preview is NOT authorization or proof of a live cutover.
"""
import hashlib
import json
from collections import Counter
from gen2_partition import SHA, partition

REQUIRED_STORES = frozenset(('whole', 'active', 'short', 'legacy', 'windows',
                             'incidents', 'historical_imports', 'holdouts'))


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                     allow_nan=False).encode('utf-8')).hexdigest()


def _sha(value):
    return isinstance(value, str) and SHA.fullmatch(value) is not None


def _indexed(rows):
    result = {}
    for row in rows:
        identity = row.get('id')
        if not isinstance(identity, str) or not identity or identity in result:
            raise ValueError('invalid or duplicate recording identity')
        result[identity] = row
    return result


def preview(first, second, hypothetical_cutoff_us):
    """Compare fenced reads and report fixed aggregate counts/reasons only.

    A fence is a collector's durable high-water mark, *not* the Gen2 cutoff.
    Both reads must use the same fence. Records may include open spans, which
    partition marks uncertified; do not drop them. A clock discontinuity must be
    resolved per run by the collector before any affected span is certified.
    No row identities, label payloads, exact timestamps or private hashes leave
    this function. A matching snapshot alone cannot prove collector completeness.
    """
    reasons = Counter()
    if first.get('fence_verified') is not True or second.get('fence_verified') is not True:
        reasons['unverified_inventory_fence'] += 1
    if not _sha(first.get('fence_sha256')) or first.get('fence_sha256') != second.get('fence_sha256'):
        reasons['fence_missing_or_changed'] += 1
    for snap in (first, second):
        if snap.get('inventory_complete') is not True:
            reasons['inventory_completeness_unverified'] += 1
        if not isinstance(snap.get('records'), list) or not snap['records']:
            reasons['missing_or_empty_inventory'] += 1
        if snap.get('clock_mapping_verified') is not True:
            reasons['capture_clock_mapping_unverified'] += 1
        if snap.get('protection_complete') is not True:
            reasons['holdout_or_exposure_inventory_unverified'] += 1
        stores = snap.get('stores', {})
        for key in REQUIRED_STORES:
            entry = stores.get(key, {})
            if entry.get('status') != 'verified' or not _sha(entry.get('sha256')):
                reasons['missing_or_unverified_'+key] += 1
    if first.get('stores') != second.get('stores'):
        reasons['store_revision_changed'] += 1
    for key in ('protected_ids', 'previously_exposed_hashes'):
        if key not in first or key not in second or sorted(first.get(key, ())) != sorted(second.get(key, ())):
            reasons['changed_or_missing_'+key] += 1
    a = _indexed(first.get('records') or ())
    b = _indexed(second.get('records') or ())
    if _digest(a) != _digest(b):
        reasons['inventory_changed'] += 1
    records = []
    for row in b.values():
        item = dict(row)
        if row.get('clock_verified') is not True or row.get('raw_sha_verified') is not True:
            item['closed'] = False
            reasons['unverified_record_span_or_raw_hash'] += 1
        records.append(item)
    summary = partition(records, hypothetical_cutoff_us, second.get('protected_ids', ()),
                        second.get('previously_exposed_hashes', ()))[1]
    if summary['uncertified_records']:
        reasons['uncertified_catalog_records'] += summary['uncertified_records']
    return {'preview': summary, 'blockers': dict(sorted(reasons.items())),
            'snapshot_checks_pass': not reasons, 'cutover_authorized': False,
            'production_ready': False, 'training_membership_verified': False,
            'independent_cohort_verified': False}
