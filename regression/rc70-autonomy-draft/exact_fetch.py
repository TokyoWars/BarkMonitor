"""Compose the pinned archived local updater's raw exact package fetch.

Preserve Git invocation, existing credential helper, timeouts, immutable
commit pin and size checks. Only replace the final parsed result with raw
bytes for signature/package verification. Manual parser remains unchanged.
No invocation, network or authorization by this module itself.
"""
import ast,hashlib
SEED_SHA='3e62f20b9adea80925238de1566d211cd5af431f802cf8b4d5b65cd0b5c7410e'
def raw_fetch_node(seed):
    if type(seed) is not bytes or hashlib.sha256(seed).hexdigest()!=SEED_SHA:raise ValueError('unexpected updater seed')
    n=next(x for x in ast.parse(seed).body if isinstance(x,ast.FunctionDef) and x.name=='get_package')
    last=n.body[-1]
    if ast.unparse(last)!='return (commit, json.loads(data))':raise ValueError('updater fetch contract changed')
    n.name='get_package_bytes'
    n.body[-1]=ast.copy_location(ast.Return(value=ast.Tuple(elts=[ast.Name(id='commit',ctx=ast.Load()),ast.Name(id='data',ctx=ast.Load())],ctx=ast.Load())),last)
    return ast.fix_missing_locations(n)
def compose(seed):
    n=raw_fetch_node(seed)
    src=seed.decode('utf-8')
    orig=next(x for x in ast.parse(seed).body if isinstance(x,ast.FunctionDef) and x.name=='get_package')
    lines=src.splitlines(keepends=True)
    wrapper="def get_package():\n    commit,data=get_package_bytes()\n    return commit,json.loads(data)\n"
    return (''.join(lines[:orig.lineno-1])+ast.unparse(n)+'\n\n'+wrapper+''.join(lines[orig.end_lineno:])).encode()
