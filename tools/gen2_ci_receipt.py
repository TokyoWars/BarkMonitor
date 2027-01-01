"""Development-only pre-signing receipt construction.

`run` must be obtained directly from authenticated GitHub API by trusted
workflow code. A workflow ID is not proof that its definition or test gates are
trustworthy; that must be pinned and protected by the deployer. This module
never loads a private key, signs, publishes or asserts live Mac readiness.
"""
import hashlib
import json
from gen2_ci_run_identity import check_run
from gen2_rc73_integrity import verify_candidate
from pinned_package import Receipt, bind, canonical, no_duplicate, no_constant
from eligibility import CHANNEL,SCOPE

REPO='TokyoWars/BarkMonitor'

def prepare(*,run,commit,workflow_id,package_raw,base,previous_manifest,reconstruct,
            source_dir,now,release_gate_passed):
    if type(now) is not int or now<1 or release_gate_passed is not True:
        raise ValueError('trusted release gate unavailable')
    ci=check_run(run,expected_commit=commit,expected_workflow_id=workflow_id,
                 expected_repository=REPO,expected_branch=CHANNEL)
    if type(package_raw) is not bytes or len(package_raw)>2*1024*1024:raise ValueError('package invalid')
    pkg=json.loads(package_raw,object_pairs_hook=no_duplicate,parse_constant=no_constant)
    if not isinstance(pkg,dict) or not isinstance(pkg.get('manifest'),dict):raise ValueError('manifest invalid')
    m=pkg['manifest'];dep=m.get('dependencies')
    if not isinstance(dep,dict):raise ValueError('dependencies invalid')
    sha=lambda b:hashlib.sha256(b).hexdigest()
    r=Receipt(commit,sha(package_raw),m.get('sha256'),sha(base),sha(canonical(dep)),CHANNEL,SCOPE,73,True,True,True)
    pinned=bind(r,commit,package_raw,base,previous_manifest,reconstruct=reconstruct)
    verify_candidate(pinned.dashboard_bytes,authenticated_source_sha256=r.source_sha,rc72_source=base,source_dir=source_dir)
    return canonical({'schema':1,'repository':REPO,'channel':CHANNEL,'scope':SCOPE,'commit':commit,
        'package_sha':r.package_sha,'source_sha':r.source_sha,'base_sha':r.base_sha,'dependencies_sha':r.dependencies_sha,
        'rc':r.rc,'ci_run':ci['run_id'],'ci_commit':commit,'ci_passed':True,'release_gate_passed':True,
        'issued':now,'expires':now+1800})
