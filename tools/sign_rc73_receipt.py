"""Sign only the exact reviewed RC73 package after independent GitHub CI checks.

Run from the protected main workflow. Candidate files are treated as data.
The signing key is never written to the repository or logged.
"""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import tempfile
import time
import urllib.request
import urllib.error

REPO = 'TokyoWars/BarkMonitor'
STAGING = 'rc73-release-staging'
CHANNEL = 'dashboard-releases'
ATTEST = 'dashboard-attestations'
WORKFLOW = '.github/workflows/barkmonitor-rc73-release-check.yml'
WORKFLOW_SHA = 'df96caa88a93748dc68fc802e469f19222a1a3c81b250371f276647568b6e6cd'
PACKAGE_SHA = '5a048c3257368cda38fe9436ee5db65352785abc83e65db7f8d0f7dce2180f74'
SOURCE_SHA = '2efaabc0d01309ec76e60fa01fc16874826fa68eb5a1f9a194e5a1b23ac6be75'
BASE_SHA = 'ace16d3ab068c269fe495bc2a6ba94fc0fd3ef4b069e56ad7ed2ebc431a05a5c'
DEPS_SHA = 'cbf15582e7557798d7564cf4bb22368c7f87c982920fb812990d2477dec4ce57'
KEY_SHA = '0a6b2449edb15123cb2f60ed1444ea9408925097fd8372550054924a86543360'
NAMESPACE = 'barkmonitor-dashboard-release-v1'

def sha(raw):
    return hashlib.sha256(raw).hexdigest()

def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode()

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

class GitHub:
    def __init__(self, token):
        if not isinstance(token, str) or not 10 <= len(token) <= 4096 or any(not 33 <= ord(c) <= 126 for c in token):
            raise ValueError('Invalid GitHub token')
        self.token = token
        self.opener = urllib.request.build_opener(NoRedirect())

    def request(self, path, data=None, method='GET'):
        if not path.startswith('/') or '..' in path:
            raise ValueError('Invalid API path')
        req = urllib.request.Request(
            'https://api.github.com/repos/' + REPO + path,
            data=canonical(data) if data is not None else None,
            method=method,
            headers={'Authorization': 'Bearer ' + self.token,
                     'Accept': 'application/vnd.github+json',
                     'Content-Type': 'application/json',
                     'X-GitHub-Api-Version': '2022-11-28',
                     'User-Agent': 'BarkMonitor-RC73-signer'})
        with self.opener.open(req, timeout=30) as response:
            raw = response.read(4 * 1024 * 1024 + 1)
        if len(raw) > 4 * 1024 * 1024:
            raise ValueError('API response too large')
        return json.loads(raw)

    def file(self, path, commit):
        item = self.request('/contents/' + path + '?ref=' + commit)
        if item.get('type') != 'file' or item.get('encoding') != 'base64':
            raise ValueError('Expected regular GitHub file')
        raw = base64.b64decode(''.join(item['content'].split()), validate=True)
        if len(raw) != item['size']:
            raise ValueError('GitHub file size mismatch')
        return raw

def verify_release(api, commit, run_id):
    if not re.fullmatch(r'[0-9a-f]{40}', commit) or not re.fullmatch(r'[1-9][0-9]{0,19}', run_id):
        raise ValueError('Invalid release identity')
    head = api.request('/git/ref/heads/' + STAGING)['object']['sha']
    if head != commit:
        raise ValueError('Staging head changed')
    run = api.request('/actions/runs/' + run_id)
    if (str(run.get('id')) != run_id or run.get('head_sha') != commit or
        run.get('head_branch') != STAGING or run.get('event') != 'push' or
        run.get('status') != 'completed' or run.get('conclusion') != 'success' or
        run.get('repository', {}).get('full_name') != REPO or
        run.get('path') != WORKFLOW or type(run.get('run_attempt')) != int):
        raise ValueError('CI identity or outcome mismatch')
    if sha(api.file(WORKFLOW, commit)) != WORKFLOW_SHA:
        raise ValueError('Untrusted verification workflow')
    jobs = api.request('/actions/runs/' + run_id + '/attempts/' +
                       str(run['run_attempt']) + '/jobs?per_page=100')
    if jobs.get('total_count') != len(jobs.get('jobs', [])):
        raise ValueError('Incomplete CI jobs')
    matching = [j for j in jobs['jobs'] if j.get('name') == 'verify-rc73-package']
    if (len(matching) != 1 or matching[0].get('run_id') != int(run_id) or
        matching[0].get('head_sha') != commit or matching[0].get('status') != 'completed' or
        matching[0].get('conclusion') != 'success'):
        raise ValueError('Required CI job failed or missing')
    package = api.file('releases/dashboard-release.json', commit)
    if sha(package) != PACKAGE_SHA:
        raise ValueError('Package differs from reviewed RC73')
    p = json.loads(package)
    if (p['base_sha256'] != BASE_SHA or p['manifest']['sha256'] != SOURCE_SHA or
        p['manifest']['version'] != '2.2.0-rc73' or
        sha(canonical(p['manifest']['dependencies'])) != DEPS_SHA):
        raise ValueError('Package manifest differs from reviewed RC73')
    return True

def sign(raw, key):
    if not key or len(key) > 8192:
        raise ValueError('Missing signing key')
    with tempfile.TemporaryDirectory() as d:
        keypath = Path(d) / 'key'
        fd = os.open(keypath, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w') as f:
            f.write(key.rstrip() + '\n')
        pub = subprocess.run(['ssh-keygen', '-y', '-f', str(keypath)], stdin=subprocess.DEVNULL,
                             capture_output=True, check=True, timeout=10).stdout.decode().strip()
        parts = pub.split()
        if len(parts) < 2 or parts[0] != 'ssh-ed25519' or sha(base64.b64decode(parts[1], validate=True)) != KEY_SHA:
            raise ValueError('Signing key does not match enrolled public key')
        p = Path(d) / 'receipt'
        p.write_bytes(raw)
        subprocess.run(['ssh-keygen', '-Y', 'sign', '-f', str(keypath), '-n', NAMESPACE, str(p)],
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, check=True, timeout=10)
        return p.with_suffix('.sig').read_bytes()

def publish(api, raw, sig):
    # Update both files in one commit, with a non-forced ref update.
    try:
        head = api.request('/git/ref/heads/' + ATTEST)['object']['sha']
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
        head = api.request('/git/ref/heads/main')['object']['sha']
        api.request('/git/refs', {'ref': 'refs/heads/' + ATTEST, 'sha': head}, 'POST')
    tree = api.request('/git/commits/' + head)['tree']['sha']
    entries = [{'path': name, 'mode': '100644', 'type': 'blob',
                'content': value.decode('ascii')}
               for name, value in [('releases/dashboard-receipt.json', raw),
                                   ('releases/dashboard-receipt.sig', sig)]]
    newtree = api.request('/git/trees', {'base_tree': tree, 'tree': entries}, 'POST')['sha']
    new = api.request('/git/commits', {'message': 'Publish signed RC73 receipt',
                      'tree': newtree, 'parents': [head]}, 'POST')['sha']
    api.request('/git/refs/heads/' + ATTEST, {'sha': new, 'force': False}, 'PATCH')

def main():
    commit, run_id = os.environ['RELEASE_COMMIT'], os.environ['CI_RUN']
    api = GitHub(os.environ['GH_TOKEN'])
    verify_release(api, commit, run_id)
    now = int(time.time())
    raw = canonical({'schema': 1, 'repository': REPO, 'channel': CHANNEL,
        'scope': 'dashboard-only', 'commit': commit, 'package_sha': PACKAGE_SHA,
        'source_sha': SOURCE_SHA, 'base_sha': BASE_SHA, 'dependencies_sha': DEPS_SHA,
        'rc': 73, 'ci_run': int(run_id), 'ci_commit': commit, 'ci_passed': True,
        'release_gate_passed': True, 'issued': now, 'expires': now + 1800})
    sig = sign(raw, os.environ['SIGNING_KEY'])
    if api.request('/git/ref/heads/' + STAGING)['object']['sha'] != commit:
        raise ValueError('Staging head changed before publication')
    publish(api, raw, sig)
    print('Signed RC73 receipt published to the attestation branch.')

if __name__ == '__main__':
    main()

