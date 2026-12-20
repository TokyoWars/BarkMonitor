"""Read-only verification of a management checkpoint against the original request."""
import hashlib, json, os, stat
import management as m


def verify(id):
    r = m.get(id)
    body = {k:r[k] for k in ('operation','arguments','created','expires','expected','before')}
    if m.digest(body) != r['digest']:
        raise ValueError('Request digest mismatch')
    if r['operation'] not in ('settings','forest') or r['state'] != 'completed':
        raise ValueError('Completed settings or forest request required')
    expected = r['expected']
    if set(expected) != set(m.FILES[r['operation']]):
        raise ValueError('Unexpected checkpoint file list')
    base = m.STATE/'checkpoints'
    dest = base/id
    for p in (m.STATE,base,dest):
        s = p.lstat()
        if not stat.S_ISDIR(s.st_mode) or s.st_uid != os.getuid() or s.st_mode & 0o077:
            raise ValueError('Unsafe checkpoint directory')
    if (r['result'] or {}).get('checkpoint') != str(dest):
        raise ValueError('Unexpected checkpoint location')
    manifest = json.loads(m.filebytes(dest/'manifest.json'))
    required = {'manifest.json'} | {n for n,h in expected.items() if h is not None}
    extra = sorted(p.name for p in dest.iterdir() if p.name not in required)
    results = []
    for n,h in sorted(expected.items()):
        p = dest/n
        if h is None:
            status = 'absent_as_expected' if not p.exists() and not p.is_symlink() else 'unexpected_file'
        else:
            try: status = 'match' if hashlib.sha256(m.filebytes(p)).hexdigest() == h else 'mismatch'
            except (OSError,ValueError): status = 'missing_or_unsafe'
        results.append({'file':n,'status':status})
    return {'id':id,'verified':manifest == expected and not extra and all(x['status'] in ('match','absent_as_expected') for x in results), 'manifest_matches_request':manifest==expected, 'unexpected_entries':extra,'files':results,'note':'Compared to original recorded request fingerprints; local database is not tamper-proof. No production data modified.'}
