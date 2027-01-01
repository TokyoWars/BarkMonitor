"""Development signing function. Never an HTTP endpoint or active workflow.

Caller must independently protect the workflow definition and release gate,
provide an authenticated Actions API token, and provide a secure signing-key
file. No setup, secret provisioning, publication or updater installation.
"""
import os
from pathlib import Path
import stat
import subprocess
import tempfile
from gen2_ci_api import fetch_run, fetch_jobs, fetch_workflow
from gen2_ci_receipt import prepare
from gen2_signer_policy import check as check_policy

NAMESPACE='barkmonitor-dashboard-release-v1'

def sign(*,run_id,github_token,key_file,receipt_args,policy):
    path=Path(key_file)
    s=path.lstat()
    if not stat.S_ISREG(s.st_mode) or s.st_uid!=os.getuid() or s.st_mode&0o077 or s.st_nlink!=1:
        raise ValueError('unsafe private signing key')
    run=fetch_run(run_id,github_token)
    if not isinstance(policy,dict) or set(policy)!={'workflow_sha256','required_jobs'}:
        raise ValueError('independently pinned workflow policy unavailable')
    jobs=fetch_jobs(run_id,github_token)
    workflow_bytes=fetch_workflow(receipt_args['commit'],github_token)
    check_policy(run=run,jobs=jobs,workflow_bytes=workflow_bytes,
        commit=receipt_args['commit'],workflow_id=receipt_args['workflow_id'],**policy)
    receipt=prepare(run=run,**receipt_args)
    with tempfile.TemporaryDirectory() as tmp:
        path_receipt=Path(tmp)/'receipt'
        fd=os.open(path_receipt,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
        with os.fdopen(fd,'wb') as f:f.write(receipt)
        subprocess.run(['/usr/bin/ssh-keygen','-Y','sign','-f',str(path),'-n',NAMESPACE,str(path_receipt)],
            stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=10,check=True)
        signed=path_receipt.with_suffix('.sig').read_bytes()
        if not 0<len(signed)<=4096:raise ValueError('invalid signature size')
    return receipt,signed
