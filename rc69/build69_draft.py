"""Reconstruct exact RC68 and append isolated read-only local status draft."""
import argparse,hashlib,pathlib
P=pathlib.Path(__file__).parent
BASE='2912816d2d0dfa68b070efafb663ec7a6acb2c38cb585444fb971fcefb4ef328'
START=b'\n# BEGIN RC69 STATUS-FIRST DRAFT\n';END=b'\n# END RC69 STATUS-FIRST DRAFT\n'
ANCHOR=b'\n# BEGIN RC67 MAINTENANCE ONLY\n'
CHANGES=((b"DASHBOARD_VERSION='2.2.0-rc68'",b"DASHBOARD_VERSION='2.2.0-rc69'"),(b'int(version[1])>68',b'int(version[1])>69'))
def version(raw,reverse=False):
    before,after=raw.split(ANCHOR,1)
    for old,new in CHANGES:
        if reverse:old,new=new,old
        if before.count(old)!=1:raise ValueError('unexpected version anchor')
        before=before.replace(old,new,1)
    return before+ANCHOR+after
def restore(raw):
    if raw.count(START)!=1 or raw.count(END)!=1:raise ValueError('unexpected draft')
    first,rest=raw.split(START,1);_,last=rest.split(END,1)
    return version(first+last,True)
def build(raw):
    if hashlib.sha256(raw).hexdigest()!=BASE:raise ValueError('RC68 fingerprint mismatch')
    source=(P/'status69.py').read_text(); rt=(P/'runtime69_draft.py').read_text()
    payload=f'M69_BASE={BASE!r}\n_m69_status=m67_module({source!r},"status69_fixed")\n'+rt+'\n'
    anchor=b"if __name__ == '__main__':\n    main()\n"
    new=version(raw)
    if new.count(anchor)!=1:raise ValueError('main anchor mismatch')
    new=new.replace(anchor,START+payload.encode()+END+anchor,1)
    compile(new,'dashboard-rc69-draft.py','exec')
    if restore(new)!=raw:raise ValueError('source isolation failed')
    return new
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--base',type=pathlib.Path,required=True);p.add_argument('--output',type=pathlib.Path,required=True);a=p.parse_args()
    new=build(a.base.read_bytes());a.output.write_bytes(new);print('Unpublished RC69 read-only local draft SHA-256:',hashlib.sha256(new).hexdigest())
