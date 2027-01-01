"""Fetch CI metadata from the fixed GitHub API endpoint; not a signer."""
import json
import re
import urllib.request
from pinned_package import no_duplicate, no_constant

API='https://api.github.com/repos/TokyoWars/BarkMonitor/actions/runs/'
WORKFLOW_API='https://api.github.com/repos/TokyoWars/BarkMonitor/contents/.github/workflows/barkmonitor-dashboard-release.yml?ref='
MAX_BYTES=256*1024
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None

def _request(url,token,*,opener,accept):
    if not isinstance(token,str) or not 1<=len(token)<=4096 or not re.fullmatch(r'[A-Za-z0-9_\-]+',token):
        raise ValueError('invalid CI token')
    req=urllib.request.Request(url,headers={'Accept':accept,
        'Authorization':'Bearer '+token,'X-GitHub-Api-Version':'2022-11-28','User-Agent':'BarkMonitor-release-check'})
    client=opener if opener is not None else urllib.request.build_opener(NoRedirect())
    with client.open(req,timeout=15) as response:
        if response.status!=200:raise ValueError('CI API unavailable')
        raw=response.read(MAX_BYTES+1)
    if type(raw) is not bytes or len(raw)>MAX_BYTES:raise ValueError('CI API response too large')
    return raw

def fetch_run(run_id,token,*,opener=None):
    if type(run_id) is not int or not 0<run_id<10**20:raise ValueError('invalid CI run id')
    raw=_request(API+str(run_id),token,opener=opener,accept='application/vnd.github+json')
    data=json.loads(raw,object_pairs_hook=no_duplicate,parse_constant=no_constant)
    if not isinstance(data,dict) or data.get('id')!=run_id:raise ValueError('CI response identity mismatch')
    return data

def fetch_jobs(run_id,token,*,opener=None):
    if type(run_id) is not int or not 0<run_id<10**20:raise ValueError('invalid CI run id')
    raw=_request(API+str(run_id)+'/jobs?per_page=100',token,opener=opener,accept='application/vnd.github+json')
    data=json.loads(raw,object_pairs_hook=no_duplicate,parse_constant=no_constant)
    if not isinstance(data,dict) or not isinstance(data.get('jobs'),list) or type(data.get('total_count')) is not int:
        raise ValueError('invalid CI jobs response')
    if data['total_count']!=len(data['jobs']) or data['total_count']>100:
        raise ValueError('incomplete CI jobs response')
    return data['jobs']

def fetch_workflow(commit,token,*,opener=None):
    if not isinstance(commit,str) or not re.fullmatch(r'[0-9a-f]{40}',commit):raise ValueError('invalid commit')
    return _request(WORKFLOW_API+commit,token,opener=opener,accept='application/vnd.github.raw+json')
