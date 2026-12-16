# BEGIN target-dog readback v1 (read-only)
V_READBACK_START = 1797439317.274628
V_READBACK_LABELS = ('T', 'O', 'N', 'U')
V_READBACK_KEYS = ('id', 'sha256', 'start', 'end', 'label', 'notes', 'origin', 'saved_utc', 'source', 'category', 'strong_windows', 'disjoint_windows', 'original_overlap', 'live_overlap')

def target_validation(offset=0, limit=25):
    import math
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 50:
        raise ValueError('Invalid pagination')
    try:
        raw = json_file('target-dog-validation-v1.json')
        status = 'not_initialized' if raw is None else 'available'
        d = {'schema': 1, 'reviews': {}, 'history': []} if raw is None else raw
        if not isinstance(d, dict) or d.get('schema') != 1 or not isinstance(d.get('reviews'), dict) or not isinstance(d.get('history'), list):
            raise ValueError('Invalid store')
        counts = dict.fromkeys(V_READBACK_LABELS, 0)
        groups = {}
        cohorts = {'development': {}, 'dashboard': {}}
        rows = []
        for key, r in d['reviews'].items():
            if not isinstance(r, dict) or not all(k in r for k in V_READBACK_KEYS):
                raise ValueError('Invalid row')
            cid, digest = r['id'], r['sha256']
            if not isinstance(cid, str) or len(cid) > 250 or not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest) or key != cid+'|'+digest:
                raise ValueError('Invalid recording identity')
            if r['label'] not in V_READBACK_LABELS or r['category'] not in ('original', 'audit', 'possible', 'single', 'repeated') or r['source'] not in ('original', 'audit', 'live'):
                raise ValueError('Invalid classification')
            if not all(type(r[k]) in (int, float) and math.isfinite(r[k]) for k in ('start', 'end')) or not 0 < r['end']-r['start'] <= 600:
                raise ValueError('Invalid recording times')
            if r['origin'] not in ('dashboard', 'BarkPrint-validation-results.json', 'BarkPrint-validation-batch2-results.json') or not isinstance(r['notes'], str) or len(r['notes']) > 1000 or not isinstance(r['saved_utc'], str) or len(r['saved_utc']) > 64:
                raise ValueError('Invalid review metadata')
            if not all(type(r[k]) is int and 0 <= r[k] <= 10000 for k in ('strong_windows', 'disjoint_windows')) or not all(type(r[k]) is bool for k in ('original_overlap', 'live_overlap')):
                raise ValueError('Invalid match metadata')
            label, category = r['label'], r['category']
            cohort = 'dashboard' if r['origin'] == 'dashboard' and r['start'] >= V_READBACK_START else 'development'
            counts[label] += 1
            groups.setdefault(category, dict.fromkeys(V_READBACK_LABELS, 0))[label] += 1
            cohorts[cohort].setdefault(category, dict.fromkeys(V_READBACK_LABELS, 0))[label] += 1
            rows.append(pick(r, V_READBACK_KEYS))
        rows.sort(key=lambda x: (x['saved_utc'], x['id'], x['sha256']), reverse=True)
        return {'status': status, 'total': len(rows), 'history_count': len(d['history']), 'counts': counts, 'groups': groups, 'cohorts': cohorts, 'fresh_start_epoch': V_READBACK_START, 'offset': offset, 'next_offset': offset+limit if offset+limit < len(rows) else None, 'reviews': rows[offset:offset+limit], 'note': 'Saved human clip labels only; targeted samples, not population accuracy or proof of source. Audio integrity is not rechecked by this readback. No writes.'}
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        return {'status': 'unavailable', 'reviews': [], 'note': 'Store missing access or invalid; no data changed.'}

_previous_training = TOOLS['get_training_progress'][2]
def _training_with_target_validation():
    r = _previous_training()
    r['target_dog_validation'] = target_validation()
    return r
TOOLS['get_training_progress'] = (TOOLS['get_training_progress'][0], EMPTY, _training_with_target_validation)
TOOLS['list_target_dog_reviews'] = ('Read saved human target-dog classifications; no audio or writes.', {'type':'object','properties':{'offset':{'type':'integer','minimum':0},'limit':{'type':'integer','minimum':1,'maximum':50}},'additionalProperties':False}, target_validation)
# END target-dog readback v1

