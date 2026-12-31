"""Private Research67 any-bark learner bridge; not a local collector or installer.

Only an independently authorized, source/clock/inventory-attested local caller
may invoke this library. Neither the guard nor anchor callback is an attestation
by itself. No audio, label rows, scores or learned artifact leave the Mac.
"""
from collections import Counter
import hashlib
from pathlib import Path
import numpy as np
from gen2_prospective_ledger import digest,valid_sha
from gen2_rc72_feature_ingest import RATE,WINDOW

RESEARCH_PINS = {
    "bridge67.py":"11c43fbb126e2172b0608581562241f1e41581c88fd9efdf241c18eb50e4bf01",
    "nested67.py":"ead50a58de7a6c878f5f9bdb99962f8ff8374da88bcd1ab2c580e42ea2a79ce7",
}
DOG={"T","O","B","target","other_dog"}
MAX_BAG_BYTES=128*1024**2

def sha(raw):
    return hashlib.sha256(raw).hexdigest()

def research():
    # Only the sibling, exact canonical source modules, not downloaded flags.
    root=Path(__file__).resolve().parent
    for name,pin in RESEARCH_PINS.items():
        if sha((root/name).read_bytes())!=pin:
            raise ValueError("research source pin")
    import bridge67, nested67
    for mod,name in ((bridge67,"bridge67.py"),(nested67,"nested67.py")):
        if Path(mod.__file__).resolve()!=root/name:
            raise ValueError("research import origin")
    return bridge67

def checked(record,data):
    if not isinstance(data,dict) or set(data)!={"frame_count","positions","matrix","labels","recipe_sha"}:
        raise ValueError("feature package schema")
    n,p,f,labels,recipe=(data[k] for k in ("frame_count","positions","matrix","labels","recipe_sha"))
    if (type(n) is not int or n<=0 or not valid_sha(recipe) or not isinstance(labels,list)
        or not isinstance(p,np.ndarray) or not isinstance(f,np.ndarray)
        or p.dtype!=np.dtype("<i8") or f.dtype!=np.dtype("<f4") or p.ndim!=1
        or not len(p) or f.shape!=(len(p),64) or not np.isfinite(f).all()
        or np.any(p<0) or np.any(p+WINDOW>n) or np.any(np.diff(p)<=0)):
        raise ValueError("invalid verified feature package")
    # Recompute from the actual arrays and label supports, not copied metadata.
    if digest([recipe,record["sha"],n,len(p),sha(p.tobytes()),sha(f.tobytes())])!=record["feature_sha"]:
        raise ValueError("feature commitment mismatch")
    if (digest(labels) if labels else None)!=record["label_sha"]:
        raise ValueError("label commitment mismatch")
    return n,p,f,labels,recipe

def fit_any_bark(ledger,expected_head,prepared,guard,anchor):
    """Reserve all exposure before the learner consumes features.

    prepared is a private iterator of (record hash, committed feature package).
    anchor must durably anchor and independently read back the returned head.
    A failure after reservation remains conservatively exposed and cannot retry
    automatically. This returns a PRIVATE unfrozen binary research artifact;
    identity/env/duration/threshold validation and production activation absent.
    """
    bridge=research()
    guard()
    selected,blocked=ledger.representation_plan(expected_head)
    if not blocked:
        raise ValueError("explicit protected group inventory required")
    new=ledger.reserve_representation(expected_head,selected)
    if anchor(new)!=new:
        raise ValueError("representation anchor mismatch")
    guard()
    moments=bridge.GroupMoments(blocked)
    bags=[]; seen=set(); keys=set(); counts=Counter(); recipe=None; allocated=0
    for h,data in prepared:
        guard()
        if h not in selected or h in seen:raise ValueError("unexpected or repeated record")
        r=selected[h];n,p,f,labels,this_recipe=checked(r,data)
        if recipe is None:recipe=this_recipe
        if recipe!=this_recipe:raise ValueError("mixed feature recipe")
        moments.add(h,r["group_sha"],f);seen.add(h)
        for label in labels:
            if not isinstance(label,list) or len(label)!=10:
                raise ValueError("label schema")
            source,key,ident,h2,group,scope,cls,a,b,status=label
            if h2!=h or group!=r["group_sha"] or status!="awaiting_verified_features" or scope not in ("point","whole","excerpt") or type(a) is not int or type(b) is not int or not 0<=a<=b<=n:
                raise ValueError("label provenance")
            tag=(source,cls)
            if cls not in DOG and cls!="N":
                counts[tag+("retained_not_binary_truth",)]+=1;continue
            if scope=="point":
                if a!=b:raise ValueError("point span")
                if cls=="N":
                    counts[tag+("point_not_negative_interval",)]+=1;continue
                ix=np.flatnonzero((p<=a)&(a<p+WINDOW))
                if len(ix):ix=ix[[int(np.argmin(abs(p[ix]+np.clip(f[ix,62],0,1)*WINDOW-a)))]]
            else:
                if a>=b:raise ValueError("empty label support")
                ix=np.flatnonzero((p>=a)&(p+WINDOW<=b))
            if not len(ix):
                counts[tag+("no_aligned_feature",)]+=1;continue
            pp=p[ix];ff=f[ix].astype(np.float64)
            # T/O never become identity truth in this binary weak-bag fit.
            binary="B" if cls in DOG else "N"
            token=(h,binary,tuple(int(i) for i in pp))
            if token in keys:
                counts[tag+("duplicate_exact_support",)]+=1;continue
            keys.add(token);allocated+=pp.nbytes+ff.nbytes+128
            if allocated>MAX_BAG_BYTES:raise MemoryError("bag memory bound")
            bags.append(dict(identity=h,group=group,label=binary,positions=pp,features=ff,tag=tag,
                             span=(r["start_us"],r["end_us"])))
    if seen!=set(selected):raise ValueError("eligible representation incomplete")
    # Within a recording, use exact support; across alias/episode records,
    # conservatively withhold overlapping negative whole/interval evidence
    # when the clock-bounded recording spans can overlap a positive bag.
    positive={}
    for b in bags:
        if b["label"]=="B":positive.setdefault(b["group"],[]).append(b)
    safe=[]
    for b in bags:
        conflict=False
        if b["label"]=="N":
            for q in positive.get(b["group"],[]):
                if b["identity"]==q["identity"]:
                    if any(np.any((q["positions"]<p+WINDOW)&(q["positions"]+WINDOW>p)) for p in b["positions"]):conflict=True;break
                elif b["span"][0]<q["span"][1] and q["span"][0]<b["span"][1]:
                    conflict=True;break
        if conflict:counts[b["tag"]+("conflicting_negative_withheld",)]+=1
        else:
            safe.append(b);counts[b["tag"]+("used_binary_bag",)]+=1
    guard()
    model=bridge.fit(moments,safe,set())
    if model["member_sha256"]!=digest(sorted(seen)) or model["corpus_count"]!=len(seen):
        raise ValueError("learner membership mismatch")
    used=sorted({b["identity"] for b in safe})
    guard()
    final=ledger.append_batch((("fit",{"sha":h}) for h in used),new)
    if anchor(final)!=final:raise ValueError("fit anchor mismatch")
    guard()
    return final,model,{"represented":len(seen),"supervised":len(used),
                        "counts":[[s,c,d,n] for (s,c,d),n in sorted(counts.items())],
                        "feature_recipe_sha":recipe,"production_ready":False,"frozen":False}
