"""Offline source transform of the fingerprinted Mac updater; no execution.

This only exposes the existing bounded Git fetch as raw package bytes; it does
not install code, authenticate a publisher, change activation or prove runtime.
"""
import ast
import hashlib

INSTALLED_SHA='b6a4887c8d7dc73c6213f1d6a227a0aec17818438bd2d06b8679fdbe3ab1979d'

def compose(seed):
    if not isinstance(seed,bytes) or hashlib.sha256(seed).hexdigest()!=INSTALLED_SHA:
        raise ValueError('installed updater source mismatch')
    tree=ast.parse(seed)
    matches=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='get_package']
    if len(matches)!=1:raise ValueError('unexpected fetch function')
    node=matches[0]
    if ast.unparse(node.body[-1])!='return (commit, json.loads(data))':
        raise ValueError('fetch return contract changed')
    lines=seed.decode('utf-8').splitlines(keepends=True)
    start,end=node.lineno-1,node.end_lineno
    node.name='get_package_bytes'
    node.body[-1]=ast.copy_location(ast.Return(value=ast.Tuple(elts=[ast.Name(id='commit',ctx=ast.Load()),ast.Name(id='data',ctx=ast.Load())],ctx=ast.Load())),node.body[-1])
    wrapper='def get_package():\n    commit,data=get_package_bytes()\n    return commit,json.loads(data)\n'
    candidate=(''.join(lines[:start])+ast.unparse(ast.fix_missing_locations(node))+'\n\n'+wrapper+''.join(lines[end:])).encode()
    compile(candidate,'<offline-updater-transform>','exec')
    return candidate
