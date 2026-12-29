"""Create an unpublished exact RC67-to-RC68 source-only delta."""
import argparse,base64,difflib,hashlib,itertools,json,pathlib,struct,sys,zlib
from build68 import BASE,restore
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parent.parent/'tools'))
from reconstruct_dashboard import delta_apply
def package(base,new,previous):
    if hashlib.sha256(base).hexdigest()!=BASE or previous['manifest']['sha256']!=BASE:raise ValueError('base mismatch')
    if restore(new)!=base:raise ValueError('source isolation failed')
    a,b=base.splitlines(keepends=True),new.splitlines(keepends=True)
    offsets=list(itertools.accumulate(map(len,a),initial=0));delta=bytearray()
    for tag,i,j,k,l in difflib.SequenceMatcher(None,a,b,autojunk=False).get_opcodes():
        if tag=='equal':delta.extend(b'C'+struct.pack('>II',offsets[i],offsets[j]-offsets[i]))
        elif tag in ('replace','insert'):
            v=b''.join(b[k:l]);delta.extend(b'L'+struct.pack('>I',len(v))+v)
    candidate=dict(format=1,base_sha256=BASE,manifest=dict(previous['manifest'],version='2.2.0-rc68',sha256=hashlib.sha256(new).hexdigest()),delta=base64.b64encode(zlib.compress(delta,9)).decode())
    if delta_apply(base,candidate)!=new:raise ValueError('delta reconstruction failed')
    return candidate
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--base',type=pathlib.Path,required=True);p.add_argument('--new',type=pathlib.Path,required=True);p.add_argument('--previous',type=pathlib.Path,required=True);p.add_argument('--output',type=pathlib.Path,required=True);a=p.parse_args()
    result=package(a.base.read_bytes(),a.new.read_bytes(),json.loads(a.previous.read_text()))
    data=json.dumps(result,separators=(',',':'))+'\n';a.output.write_text(data)
    print('Unpublished package verified:',result['manifest']['sha256'])
    print('RC68_SOURCE_ONLY_PACKAGE='+data.strip())
