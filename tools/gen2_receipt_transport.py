"""Bounded Git transport for signed receipts; prototype, not an installed updater.

The attestation branch is only a transport. A signature bound to an independently
owner-enrolled key authenticates the receipt; branch contents are not trusted.
No caller-controlled paths, refs, host, commands, or credential values.
"""
import os
import re
import subprocess
from pathlib import Path

URL='https://github.com/TokyoWars/BarkMonitor.git'
BRANCH='refs/heads/dashboard-attestations'
REF='refs/barkmonitor/dashboard-attestation-candidate'
FILES=(('releases/dashboard-receipt.json',8192),('releases/dashboard-receipt.sig',4096))
COMMIT=re.compile(r'[0-9a-f]{40}\Z')

def fetch(home, *, runner=subprocess.run):
    """Fetch only fixed signed-receipt files. Does not verify or stage them."""
    home=Path(home)
    git=['/usr/bin/git','-C',str(home/'BarkMonitor-Source'),'-c','core.hooksPath=/dev/null',
         '-c','fetch.recurseSubmodules=false']
    env=dict(os.environ,GIT_TERMINAL_PROMPT='0')
    def run(args,limit):
        result=runner(git+args,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                      stderr=subprocess.DEVNULL,timeout=60,check=True)
        if type(result.stdout) is not bytes or len(result.stdout)>limit:raise ValueError('receipt output bounds')
        return result.stdout
    run(['fetch','--no-tags','--no-recurse-submodules',URL,'+'+BRANCH+':'+REF],4096)
    commit=run(['rev-parse','--verify',REF+'^{commit}'],128).decode('ascii').strip()
    if not COMMIT.fullmatch(commit):raise ValueError('invalid attestation commit')
    results=[]
    for path,limit in FILES:
        obj=commit+':'+path
        size_raw=run(['cat-file','-s',obj],64)
        if not re.fullmatch(rb'[0-9]+\n',size_raw):raise ValueError('invalid object size')
        size=int(size_raw)
        if not 0<size<=limit:raise ValueError('receipt file outside bound')
        raw=run(['show',obj],limit)
        if len(raw)!=size:raise ValueError('receipt length mismatch')
        results.append(raw)
    return tuple(results)
