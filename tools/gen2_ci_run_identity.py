"""Pre-signing CI run identity validation, development only.

Caller must independently obtain the run from GitHub's authenticated API,
verify the required workflow's definition, and apply all release-specific
checks before signing. This module does not fetch, sign, publish or trust a
record merely because it is a dict.
"""
import re

COMMIT=re.compile(r'[0-9a-f]{40}\Z')

def check_run(run, *, expected_commit, expected_workflow_id, expected_repository, expected_branch):
    if not isinstance(run,dict) or not isinstance(expected_commit,str) or not COMMIT.fullmatch(expected_commit):
        raise ValueError('invalid run or commit')
    if type(expected_workflow_id) is not int or expected_workflow_id<=0 or not expected_repository or not expected_branch:
        raise ValueError('invalid trust parameters')
    repo=run.get('repository')
    if (type(run.get('id')) is not int or run['id']<=0 or type(run.get('workflow_id')) is not int or
        run['workflow_id']!=expected_workflow_id or run.get('head_sha')!=expected_commit or
        run.get('head_branch')!=expected_branch or run.get('event')!='push' or
        run.get('status')!='completed' or run.get('conclusion')!='success' or
        not isinstance(repo,dict) or repo.get('full_name')!=expected_repository):
        raise ValueError('CI run identity or outcome mismatch')
    return {'run_id':run['id'],'commit':expected_commit,'workflow_id':expected_workflow_id}
