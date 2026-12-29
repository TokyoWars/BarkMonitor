"""Build source-only RC68 draft, proving exact RC67 preservation."""
import argparse, ast, hashlib, json, pathlib
P=pathlib.Path(__file__).parent
BASE='afe2cea7b35d75c0ec236e025cbe2b9dc364405ef910b805874557e5946c2c64'
START=b'\n# BEGIN RC68 MAINTENANCE ONLY\n'
END=b'\n# END RC68 MAINTENANCE ONLY\n'
RC67=b'\n# BEGIN RC67 MAINTENANCE ONLY\n'
CHANGES=((b"DASHBOARD_VERSION='2.2.0-rc67'",b"DASHBOARD_VERSION='2.2.0-rc68'"),(b'int(version[1])>67',b'int(version[1])>68'))
def change_version(raw,reverse=False):
    before,after=raw.split(RC67,1)
    for old,new in CHANGES:
        if reverse:old,new=new,old
        if before.count(old)!=1:raise ValueError('unexpected version anchor')
        before=before.replace(old,new,1)
    return before+RC67+after
def restore(raw):
    if raw.count(START)!=1 or raw.count(END)!=1:raise ValueError('unexpected block')
    before,rest=raw.split(START);_,after=rest.split(END)
    return change_version(before+after,True)
def build(raw,source67):
    if hashlib.sha256(raw).hexdigest()!=BASE:raise ValueError('RC67 fingerprint mismatch')
    old=json.loads(source67)['runtime67.py']
    f=next(n for n in ast.parse(old).body if isinstance(n,ast.FunctionDef) and n.name=='m67_install')
    installer=ast.get_source_segment(old,f)
    if installer not in raw.decode():raise ValueError('RC67 installer not source bound')
    for a,b in [('m67_install','m68_install'),('m67_probe','m68_probe'),('m67_connector_code','m68_connector_code'),('maintenance67','maintenance68')]:installer=installer.replace(a,b)
    audit=(P/'audit68.py').read_text();rd=(P/'readback68.py').read_text();rt=(P/'runtime68.py').read_text()
    payload=f'M68_BASE={BASE!r}\nM68_AUDIT_SOURCE={audit!r}\nM68_READBACK_SOURCE={rd!r}\n'+rd+'\n'+rt+'\n'+installer+'\n'
    # Default evaluated at definition; m68_probe is defined earlier.
    anchor=b"if __name__ == '__main__':\n    main()\n"
    new=change_version(raw)
    if new.count(anchor)!=1:raise ValueError('unexpected main')
    new=new.replace(anchor,START+payload.encode()+END+anchor,1)
    compile(new,'dashboard-rc68.py','exec')
    if restore(new)!=raw:raise ValueError('source restoration failed')
    return new
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--base',type=pathlib.Path,required=True);p.add_argument('--source67',type=pathlib.Path,required=True);p.add_argument('--output',type=pathlib.Path,required=True);a=p.parse_args()
    new=build(a.base.read_bytes(),a.source67.read_text());a.output.write_bytes(new);print('RC68 draft source SHA-256:',hashlib.sha256(new).hexdigest())
