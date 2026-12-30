"""Source-only exact RC72 protection comparison; never import or execute dashboard."""
import ast, bisect, hashlib, json, math, re
from collections import Counter, defaultdict
from pathlib import Path

PIN='ace16d3ab068c269fe495bc2a6ba94fc0fd3ef4b069e56ad7ed2ebc431a05a5c'
WORKER='c5a22ce5b89fed58ea17d22c3bcf2e43f22ca91a48d472205d0a256ccf0c874a'
ADAPTER='48b7826021fdca8a29841c4408ec491f9e227735b185056cc7366b611191c8b4'

def sha(b):return hashlib.sha256(b).hexdigest()
def one(seq):
    seq=list(seq)
    if len(seq)!=1:raise ValueError('source anchor changed')
    return seq[0]

def exact_sources(raw):
    if sha(raw)!=PIN:raise ValueError('exact RC72 required')
    tree=ast.parse(raw)
    out=[]
    for name,pin in [('RC33_CODE',WORKER),('M67_ADAPTER_SOURCE',ADAPTER)]:
        n=one(n for n in tree.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id==name for t in n.targets))
        x=ast.literal_eval(n.value)
        if not isinstance(x,str) or sha(x.encode())!=pin:raise ValueError('embedded source mismatch')
        out.append(ast.parse(x))
    return out

def extract(tree,name,cls=ast.FunctionDef):
    return one(x for x in ast.walk(tree) if isinstance(x,cls) and x.name==name)

def load_nodes(nodes,scope):
    exec(compile(ast.Module(body=nodes,type_ignores=[]),'<exact isolated software fixture>','exec'),scope)
    return scope

def proof(raw):
    w,a=exact_sources(raw)
    archive=extract(w,'archive_run')
    held=extract(archive,'held')
    assign=one(n for n in ast.walk(archive) if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='spans' for t in n.targets) and isinstance(n.value,ast.ListComp) and any(isinstance(x,ast.Call) and isinstance(x.func,ast.Name) and x.func.id=='event43' for x in ast.walk(n)))
    def make(k,start,end,alias=None):
        return dict(id=k,start=start,end=end,sha256=sha((alias or k).encode()),source='original')
    catalog={x['id']:x for x in [make('seed',0,10),make('near',100,110),make('bridge',200,210),make('far',1000,1010),make('alias',2000,2010,'seed')]}
    reasons={k:[] for k in catalog}
    reasons['seed']=['independent'];reasons['alias']=['independent'];reasons['near']=['proximity']
    scope=dict(bisect=bisect,hashes={catalog['seed']['sha256']},spans=[(-120,130)],ends=[130],Counter=Counter,defaultdict=defaultdict)
    load_nodes([held,extract(w,'CorpusLearning',ast.ClassDef)],scope)
    direct=scope['held'];before={k:direct(x) for k,x in catalog.items()}
    corpus=scope['CorpusLearning'](catalog,direct,lambda x:False)
    scope.update(start47=500*48000,x=catalog['far'],pos=[],mask47=[],event43=lambda *args:{'intervals':[(0,24000)]})
    # Exact worker assignment rebinds the closure cell to local frame coordinates.
    load_nodes([assign],scope)
    after={k:direct(x) for k,x in catalog.items()}
    frozen={k:corpus.held_for_training(x) for k,x in catalog.items()}
    adapter=load_nodes([extract(a,'digest'),extract(a,'certified_groups')],dict(SHA=re.compile(r'[a-f0-9]{64}\Z'),math=math,defaultdict=defaultdict,hashlib=hashlib,json=json))
    member,protected,_=adapter['certified_groups'](catalog,reasons)
    closed={k:member[k] in protected for k in catalog}
    return dict(direct_before=before,direct_after=after,corpus_frozen=frozen,component_closed=closed)

if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser();p.add_argument('dashboard',type=Path);args=p.parse_args()
    print(json.dumps(proof(args.dashboard.read_bytes()),sort_keys=True))
