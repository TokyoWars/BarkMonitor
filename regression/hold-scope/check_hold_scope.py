"""Source-only proof and candidate isolation fix. No production publication.
Works on exact recovered immutable RC61/62/66 snapshots, not Mac data."""
import ast,bisect,hashlib,pathlib,types

HASHES={61:"baef09ad126c2e4d8f250abcd1e1b3ec3a007c07b5446856aa5ceddf32fbf2d7",
        62:"48dcbd2f9a29bfbce74e5e89c77b9ec6c3d8ce68d905f7bdc1a63a9ed553d291",
        66:"890861b4f0805e80aafcc23a25658bded0abb8350d6aa1d691107d00596352d9"}

def get_worker(path,version):
    raw=path.read_bytes()
    assert hashlib.sha256(raw).hexdigest()==HASHES[version]
    tree=ast.parse(raw)
    slot=next(n for n in tree.body if isinstance(n,ast.Assign) and isinstance(n.targets[0],ast.Name) and n.targets[0].id=="RC33_CODE")
    return ast.literal_eval(slot.value)

def archive_tree(w):
    return next(n for n in ast.parse(w).body if isinstance(n,ast.FunctionDef) and n.name=="archive_run")

def assigned(fn,name):
    return [n for n in ast.walk(fn) if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id==name for t in n.targets)]

def exercise(w):
    """Run exact held() and exact positive-interval assignment with synthetic input.
    Deliberately use two protection spans; predicted local span is in frames,
    whereas protected ranges are epoch seconds."""
    fn=archive_tree(w)
    held=next(n for n in ast.walk(fn) if isinstance(n,ast.FunctionDef) and n.name=="held")
    scope=dict(bisect=bisect,hashes={"exact-protected"},spans=[(100,200),(300,400)],ends=[200,400],
               protected_spans=((100,200),(300,400)),protected_ends=(200,400),protected_hashes=frozenset({"exact-protected"}))
    row={"start":310,"end":320,"sha256":"different-hash"}
    exact={"start":800,"end":810,"sha256":"exact-protected"}
    exec(compile(ast.Module(body=[held],type_ignores=[]),"<exact held>","exec"),scope)
    before=scope["held"](row);exact_before=scope["held"](exact)
    # Find actual positive assignment by its call to event43.
    bad=[n for n in ast.walk(fn) if isinstance(n,ast.Assign) and any(isinstance(x,ast.Call) and isinstance(x.func,ast.Name) and x.func.id=="event43" for x in ast.walk(n.value))]
    bad=[n for n in bad if isinstance(n.value,ast.ListComp)]
    if bad:
        assert len(bad)==1
        scope.update(start47=10*48000,x={},pos=[],mask47=[],event43=lambda *a:{"intervals":[(0,24000)]})
        exec(compile(ast.Module(body=[bad[0]],type_ignores=[]),"<exact positive assignment>","exec"),scope)
    return before,scope["held"](row),exact_before,scope["held"](exact)

def patch_draft(w):
    def once(a,b):
        nonlocal w
        assert w.count(a)==1,a
        w=w.replace(a,b)
    once("spans=d.merge(inv.historical_withheld+[(r['start']-120,r['end']+120) for r in protected]);ends=[b for a,b in spans]",
         "protected_spans=tuple(tuple(v) for v in d.merge(inv.historical_withheld+[(r['start']-120,r['end']+120) for r in protected]));protected_ends=tuple(b for a,b in protected_spans);protected_hashes=frozenset(hashes)")
    once("j=bisect.bisect_right(ends,r['start'])\n            return r['sha256'] in hashes or j<len(spans) and spans[j][0]<r['end']",
         "j=bisect.bisect_right(protected_ends,r['start'])\n            return r['sha256'] in protected_hashes or j<len(protected_spans) and protected_spans[j][0]<r['end']")
    once('spans=[(start47+a,start47+b) for a,b in event43(x,pos,mask47)["intervals"]]\n                        spans47.extend(spans)\n                        ordinance_rows.append(dict(id=x["id"],sha256=x["sha256"],intervals=spans))',
         'positive_spans=[(start47+a,start47+b) for a,b in event43(x,pos,mask47)["intervals"]]\n                        spans47.extend(positive_spans)\n                        ordinance_rows.append(dict(id=x["id"],sha256=x["sha256"],intervals=positive_spans))')
    compile(w,"<draft worker only>","exec")
    return w

def main():
    root=pathlib.Path(__file__).resolve().parent.parent/"recovered"
    workers={v:get_worker(root/f"dashboard{v}.py",v) for v in HASHES}
    results={v:exercise(w) for v,w in workers.items()}
    assert results=={61:(True,True,True,True),62:(True,False,True,True),66:(True,False,True,True)},results
    draft=patch_draft(workers[66])
    assert exercise(draft)==(True,True,True,True)
    print("Exact RC61/RC62/RC66 held() before/after positive assignment:",results)
    print("Unintegrated worker-only fix passes closure isolation:",hashlib.sha256(draft.encode()).hexdigest())
if __name__=="__main__":main()
