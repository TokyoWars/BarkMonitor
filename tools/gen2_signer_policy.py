"""Offline exact workflow-policy validation before any signing is permitted.

Inputs must be fetched over authenticated GitHub API / Git object access by a
trusted workflow. This module does not authenticate inputs, execute workflows,
sign receipts or protect GitHub settings. Pin policy separately from the
candidate release and approve changes to it using repository controls.
"""
import hashlib
import hmac
import re
from gen2_ci_run_identity import check_run

SHA=re.compile(r'[0-9a-f]{64}\Z')

def check(*,run,jobs,workflow_bytes,commit,workflow_id,workflow_sha256,
          required_jobs,repository='TokyoWars/BarkMonitor',branch='dashboard-releases'):
    if not isinstance(workflow_sha256,str) or not SHA.fullmatch(workflow_sha256):
        raise ValueError('workflow policy pin invalid')
    if type(workflow_bytes) is not bytes or not 0<len(workflow_bytes)<=131072:
        raise ValueError('workflow source bounds')
    if not hmac.compare_digest(hashlib.sha256(workflow_bytes).hexdigest(),workflow_sha256):
        raise ValueError('workflow source differs from independently pinned policy')
    identity=check_run(run,expected_commit=commit,expected_workflow_id=workflow_id,
                       expected_repository=repository,expected_branch=branch)
    attempt=run.get('run_attempt')
    if type(attempt) is not int or attempt<1:raise ValueError('run attempt missing')
    if (not isinstance(required_jobs,(tuple,list)) or not required_jobs or
        any(not isinstance(x,str) or not x or len(x)>200 for x in required_jobs) or
        len(set(required_jobs))!=len(required_jobs)):
        raise ValueError('required jobs invalid')
    if not isinstance(jobs,list) or not 0<len(jobs)<=1000:raise ValueError('jobs invalid')
    found={}
    for job in jobs:
        if not isinstance(job,dict) or not isinstance(job.get('name'),str):raise ValueError('malformed job')
        name=job['name']
        if name not in required_jobs:continue
        if name in found:raise ValueError('ambiguous required job')
        if (job.get('run_id')!=identity['run_id'] or job.get('run_attempt')!=attempt or
            job.get('head_sha')!=commit or job.get('status')!='completed' or job.get('conclusion')!='success'):
            raise ValueError('required CI job not verified')
        found[name]=True
    if set(found)!=set(required_jobs):raise ValueError('required CI job missing')
    return {'commit':commit,'run_id':identity['run_id'],'workflow_sha256':workflow_sha256,
            'run_attempt':attempt,'policy_verified':True,'publisher_authenticated':False}
