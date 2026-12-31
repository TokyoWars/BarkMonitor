"""Research 67 follow-up; draft only, no Mac invocation, persistence or deployment.

Group sufficient statistics and conservative weak-label any-bark learning.
No individual predictions exported. Call only on verified private adapter bags.
"""
from collections import Counter, defaultdict
import numpy as np
import nested67 as n67

RECIPE="research67-group-moments-weak-bag-ridge-v2"
WINDOW=24000
DOG={"T":"T","O":"O","B":"B","target":"T","other_dog":"O"}
ENV={"aircraft","rooster","machinery","vehicles","wind","leaves","birds","water","other"}
POSITIVE_STATES={"aligned_weak_evidence","conflicting_identity_overlap"}
NEGATIVE_STATE="aligned_interval_evidence"
MAX_BYTES=384*1024**2
ROUNDS=3

class GroupMoments:
    """One float64 sum and second-moment sum per group, not per recording.
    Every exact identity has equal weight regardless of clip/window count.
    Source adapter must verify every alias; accept once, fail on duplicates.
    No implicit held-out group eligibility; all protection checked first.
    """
    def __init__(self, forbidden_groups, max_bytes=MAX_BYTES):
        if not forbidden_groups:raise ValueError("explicit reserved groups required")
        self.forbidden=frozenset(forbidden_groups)
        self.max_bytes=max_bytes
        self.groups={}
        self.identities={}
        self.bytes=0
    def add(self, identity, group, f):
        if not identity or not group or group in self.forbidden or identity in self.identities:
            raise ValueError("duplicate, protected or invalid identity")
        m=n67.moment(identity,group,f)
        if group not in self.groups:
            required=64*8+64*64*8+128
            if self.bytes+required>self.max_bytes:raise MemoryError("group moments memory cap")
            self.groups[group]=[0,0,np.zeros(64),np.zeros((64,64))]
            self.bytes+=required
        # Include a bounded allowance for the private member registry.
        required=len(identity.encode())+len(group.encode())+256
        if self.bytes+required>self.max_bytes:raise MemoryError("member registry memory cap")
        v=self.groups[group]
        v[0]+=1;v[1]+=m.windows;v[2]+=m.mean;v[3]+=m.second
        self.identities[identity]=group;self.bytes+=required
    def representation(self, exclude):
        excluded=set(exclude)|self.forbidden
        sums=np.zeros(64);seconds=np.zeros((64,64));count=windows=0
        for g,(num,win,mu,second) in sorted(self.groups.items()):
            if g in excluded:continue
            count+=num;windows+=win;sums+=mu;seconds+=second
        if count<=0:raise ValueError("no eligible acoustic moments")
        members=sorted(k for k,g in self.identities.items() if g not in excluded)
        if len(members)!=count:raise ValueError("corpus count mismatch")
        mu=sums/count;cov=seconds/count-np.outer(mu,mu)
        eig,basis=np.linalg.eigh((cov+cov.T)/2)
        scale=max(float(np.max(eig)),1e-8)
        whitening=(basis*np.maximum(eig,scale*n67.COV_FLOOR)**-.5)@basis.T
        return mu,whitening,count,windows,n67.digest(members)

def bag_bridge(aligned, moments):
    """Preserve weak-bag class semantics. Exact duplicate support once per class.
    Environmental tags are retained for event evidence, NOT inferred negatives.
    Identity conflict is admissible for any-bark only, as generic B.
    Conflicting negative evidence is withheld; no inferred identity from B.
    """
    out=[];seen=set();counts=defaultdict(Counter)
    for b in aligned:
        row=b["row"];label=row["label"];status=row["disposition"]
        key=(row["source"],label)
        def count(s):counts[key][s]+=1
        identity=row["sha"];group=row["group"]
        if moments.identities.get(identity)!=group or group in moments.forbidden:
            raise ValueError("bag missing verified eligible identity")
        if label in ENV:
            count("environment_event_retained_not_binary_truth");continue
        if label in DOG and status in POSITIVE_STATES:
            cls="B" if status=="conflicting_identity_overlap" else DOG[label]
        elif label=="N" and status==NEGATIVE_STATE:cls="N"
        else:count("excluded_"+str(status));continue
        pos=np.asarray(b["positions"]);f=np.asarray(b["features"],dtype=np.float64);base=np.asarray(b["baseline"])
        if pos.dtype.kind!="i" or pos.ndim!=1 or not len(pos) or np.any(pos<0) or np.any(np.diff(pos)<=0) or f.shape!=(len(pos),64) or not np.isfinite(f).all() or base.dtype!=bool or base.shape!=(len(pos),):
            raise ValueError("invalid bag features")
        # Validate exact scope; point nominations remain one candidate window.
        a,z=row["a"],row["b"]
        if row["scope"]=="point":
            if len(pos)!=1 or not pos[0]<=a<pos[0]+WINDOW:raise ValueError("invalid point alignment")
        elif row["scope"] in ("whole","excerpt"):
            if not np.all((a<=pos)&(pos+WINDOW<=z)):raise ValueError("invalid interval alignment")
        else:raise ValueError("unknown supervised scope")
        if cls=="N" and row["scope"]=="point":
            count("point_not_negative_interval");continue
        token=(identity,cls,tuple(int(p) for p in pos))
        if token in seen:
            count("duplicate_exact_feature_support");continue
        seen.add(token);count("weak_bag" if cls!="N" else "negative_interval")
        out.append(dict(identity=identity,group=group,label=cls,positions=pos,features=f,baseline=base,origin=row["absolute_origin"]))
    # Guard against conflict leakage even if a future adapter changes its
    # dispositions. Compare absolute support intervals within each group.
    positives=defaultdict(list);relative=defaultdict(list)
    for b in out:
        if b["label"]!="N":
            positives[b["group"]].extend((int(p)+b["origin"],int(p)+b["origin"]+WINDOW) for p in b["positions"])
            relative[b["identity"]].extend((int(p),int(p)+WINDOW) for p in b["positions"])
    # A disagreement between T and O on an exact feature or absolute
    # acoustic support must already have been adjudicated as generic B.
    # If not, fail closed rather than report conflicting identity strata.
    identity_support=defaultdict(list);absolute_support=defaultdict(list)
    for b in out:
        if b["label"] not in ("T","O"):continue
        for p in b["positions"]:
            p=int(p);a=p+b["origin"];cls=b["label"]
            if any(c!=cls and lo<p+WINDOW and hi>p for lo,hi,c in identity_support[b["identity"]]) or any(c!=cls and lo<a+WINDOW and hi>a for lo,hi,c in absolute_support[b["group"]]):
                raise ValueError("unresolved identity support overlap")
            identity_support[b["identity"]].append((p,p+WINDOW,cls))
            absolute_support[b["group"]].append((a,a+WINDOW,cls))
    safe=[]
    for b in out:
        if b["label"]=="N" and (any(a < int(p)+b["origin"]+WINDOW and z > int(p)+b["origin"] for p in b["positions"] for a,z in positives[b["group"]]) or any(a < int(p)+WINDOW and z > int(p) for p in b["positions"] for a,z in relative[b["identity"]])):
            raise ValueError("unresolved positive/negative support overlap")
        safe.append(b)
    return safe,{source+"/"+label:dict(c) for (source,label),c in counts.items()}

def fit(moment_store,bags,exclude):
    """Fixed multiple-instance witness training; no held-fold data in any step.
    Initialize from one mean vector per positive bag (not per-frame targets).
    Then three rounds select max-score training witnesses, stable tie to earliest
    feature. Exact same witness/negative feature gets weight once per group/class.
    Equal class and group-class weights. No tuning or baseline-derived targets.
    """
    excluded=set(exclude)|moment_store.forbidden
    mu,w,count,windows,members=moment_store.representation(excluded)
    rows=[b for b in bags if b["group"] not in excluded]
    for b in rows:
        if moment_store.identities.get(b["identity"])!=b["group"]:raise ValueError("identity/group mismatch")
    def z(f):return np.column_stack((np.ones(len(f)),(f-mu)@w))
    def solve(coef=None):
        grouped=defaultdict(dict)
        for b in rows:
            positive=b["label"]!="N";g=(b["group"],positive)
            f=b["features"];keys=[(b["identity"],int(p)) for p in b["positions"]]
            if positive and coef is None:
                # One bag mean, counted only once for identical support.
                keys=[(b["identity"],tuple(int(p) for p in b["positions"]))];f=f.mean(0,keepdims=True)
            elif positive:
                i=int(np.argmax(z(f)@coef));keys=[keys[i]];f=f[[i]]
            for k,v in zip(keys,f):
                if k in grouped[g] and not np.array_equal(grouped[g][k],v):raise ValueError("inconsistent exact feature")
                grouped[g][k]=v
        class_counts={c:sum(k[1]==c for k in grouped) for c in (False,True)}
        if min(class_counts.values())==0:raise ValueError("fold missing bark or noise")
        xx=np.zeros((65,65));xy=np.zeros(65)
        for (_,positive),items in sorted(grouped.items()):
            a=z(np.asarray(list(items.values())));weight=.5/(class_counts[positive]*len(a))
            xx+=weight*(a.T@a);xy+=weight*a.sum(0)*positive
        penalty=np.eye(65)*n67.RIDGE;penalty[0,0]=0
        return np.linalg.solve(xx+penalty,xy),class_counts
    coef,_=solve()
    for _ in range(ROUNDS):coef,class_counts=solve(coef)
    model=dict(recipe=RECIPE,mean=mu.tolist(),whiten=w.tolist(),coefficient=coef.tolist(),
               member_sha256=members,corpus_count=count,corpus_windows=windows,
               class_groups={str(k):v for k,v in class_counts.items()},rounds=ROUNDS,
               ridge=n67.RIDGE,cov_floor=n67.COV_FLOOR)
    model["fingerprint"]=n67.digest(model)
    return model

def group_scores(model,bags,groups):
    """Private, weak group detection scores; never duration/identity metrics."""
    mu,w,c=(np.asarray(model[k]) for k in ("mean","whiten","coefficient"))
    out={}
    for b in bags:
        if b["group"] not in groups:continue
        score=float(np.max(c[0]+((b["features"]-mu)@w)@c[1:]))
        k=(b["group"],b["label"]);old=out.get(k,(-np.inf,False))
        out[k]=(max(old[0],score),old[1] or bool(np.any(b["baseline"])))
    return out

CLASSES=("T","O","B","N")
def metrics(scores,t,rescue):
    out={}
    for cls in CLASSES:
        v=[s for k,s in scores.items() if k[1]==cls]
        out[cls]={"groups":len(v),"baseline_positive":sum(b for _,b in v),
                  "candidate_positive":sum(s>=t or rescue and b for s,b in v)}
    return out

def choose(scores,rescue):
    if not all(any(k[1]==c for k in scores) for c in ("T","N")):raise ValueError("inner calibration lacks T/N")
    feasible=[]
    for t in (float("inf"),)+n67.THRESHOLDS:
        m=metrics(scores,t,rescue)
        if m["N"]["candidate_positive"]<=m["N"]["baseline_positive"]:
            feasible.append(tuple(m[c]["candidate_positive"] for c in ("T","O","B"))+(-m["N"]["candidate_positive"],t))
    return max(feasible)[-1]

def nested_cv(moment_store,bags,outer_k=5,inner_k=4):
    groups={b["group"] for b in bags}
    if groups&moment_store.forbidden or outer_k<2 or inner_k<2:raise ValueError("invalid development folds")
    out={r:{c:dict(groups=0,baseline_positive=0,candidate_positive=0) for c in CLASSES} for r in ("candidate_only","baseline_rescue")}
    fold_reports=[]
    for outer in n67.split_groups(groups,outer_k):
        scores={};inner_hashes=[]
        for inner in n67.split_groups(groups-outer,inner_k):
            m=fit(moment_store,bags,outer|inner)
            inner_hashes.append(m["fingerprint"])
            scores.update(group_scores(m,bags,inner))
        if {k[0] for k in scores}!=groups-outer:raise ValueError("inner coverage mismatch")
        thresholds={r:choose(scores,r=="baseline_rescue") for r in out}
        m=fit(moment_store,bags,outer);s=group_scores(m,bags,outer)
        if {k[0] for k in s}!=outer:raise ValueError("outer coverage mismatch")
        for rule,t in thresholds.items():
            mm=metrics(s,t,rule=="baseline_rescue")
            for cls in CLASSES:
                for k,v in mm[cls].items():out[rule][cls][k]+=v
        fold_reports.append(dict(outer_groups=len(outer),fit_fingerprint=m["fingerprint"],
                                 inner_fit_fingerprints=inner_hashes,
                                 corpus_count=m["corpus_count"],
                                 thresholds={r:float(t) if np.isfinite(t) else "disabled" for r,t in thresholds.items()}))
    return dict(recipe=RECIPE,scope="development-only weak-bag group detection",production_ready=False,
                groups=len(groups),metrics=out,folds=fold_reports)

def fence_after(first,after,cutoff):
    """Research-only stable metadata snapshot check; not an atomic clock fence.
    Permit new recent *held* records only, with no loss of old protection or
    change in any eligible component. Existing private labels/pool unchanged.
    """
    if first["snapshot"]!=after["snapshot"] or first["pool"]!=after["pool"]:
        raise ValueError("label or pool changed")
    f=first["catalog"];a=after["catalog"]
    if not set(f)<=set(a):raise ValueError("catalog removal")
    for k,x in f.items():
        if x!=a[k]:raise ValueError("catalog metadata changed")
        before_group=first["groups"][k];after_group=after["groups"][k]
        before_held=before_group in first["protected"];after_held=after_group in after["protected"]
        if before_held:
            if not after_held or not set(first["direct"][k])<=set(after["direct"][k]):
                raise ValueError("old protection weakened")
        elif after_held or before_group!=after_group or first["direct"][k]!=after["direct"][k]:
            raise ValueError("eligible component changed")
    added=set(a)-set(f)
    if any(a[k]["end"]<cutoff-120 or after["groups"][k] not in after["protected"] for k in added):
        raise ValueError("new pre-fence or unprotected record")
    return len(added)

def prepare_streamed(d,worker,home,context,core,baseline,cache_read,guard,max_bytes=MAX_BYTES):
    """Source-bound preparation draft (never invoked remotely).
    Exactly the canonical adapter's verified feature reader and alias groups.
    Private returned moments/bags must never leave the Mac. No artifact writes.
    A second metadata audit detects membership/hold changes without stopping
    the recorder; changing scope fails closed rather than silently intersecting.
    """
    import adapter67 as adapter
    import wave
    import copy
    adapter.check_source(d,worker)
    c=context;rows=copy.deepcopy(c["rows"]);catalog=c["catalog"]
    member=c["groups"];protected=c["protected"]
    store=GroupMoments(protected,max_bytes=max_bytes)
    wanted={r["sha"] for r in rows if r["disposition"]=="awaiting_verified_features"}
    by_hash=defaultdict(list)
    for x in catalog.values():by_hash[x["sha256"]].append(x)
    features={};dispositions=Counter();by_source=defaultdict(Counter);used=0
    def count(x,status):dispositions[status]+=1;by_source[x["source"]][status]+=1
    for h,aliases in sorted(by_hash.items()):
        guard()
        if len({member[x["id"]] for x in aliases})!=1:raise ValueError("alias group split")
        group=member[aliases[0]["id"]]
        if group in protected:
            for x in aliases:count(x,"protected_component")
            continue
        first=None
        for x in sorted(aliases,key=lambda x:x["id"]):
            guard()
            if x["id"] in c["extra"]:
                count(x,"long_recording_unresolved");continue
            try:
                data=adapter.verified_features(c["inventory"],x,cache_read,c["cv"],core,baseline)
            except (OSError,ValueError,EOFError,wave.Error):
                count(x,"failed_verification");continue
            n,pos,f,b=data
            if not len(pos):count(x,"no_complete_features");continue
            if first is not None:
                if n!=first[0] or any(not np.array_equal(v,q) for v,q in zip(data[1:],first[1:])):
                    raise ValueError("verified alias feature mismatch")
                count(x,"duplicate_represented");continue
            first=data
            store.add(h,group,f)
            if h in wanted:
                features[h]=data;used+=pos.nbytes+f.nbytes+b.nbytes
            if store.bytes+used>max_bytes:raise MemoryError("private preparation memory cap")
            count(x,"learned_unique_moments")
    if sum(dispositions.values())!=len(catalog) or len(store.identities)!=dispositions["learned_unique_moments"]:
        raise ValueError("corpus dispositions mismatch")
    aligned=adapter.align_rows(rows,features)
    # Bag arrays copied by advanced indexing: include them in peak budget.
    bag_bytes=sum(b["positions"].nbytes+b["features"].nbytes+b["baseline"].nbytes for b in aligned)
    if store.bytes+used+bag_bytes>max_bytes:raise MemoryError("private aligned bag memory cap")
    bags,support=bag_bridge(aligned,store)
    guard()
    _,after=adapter.audit(d,worker,home,guard,c["report"]["cutoff"])
    added=fence_after(c,after,c["report"]["cutoff"])
    report=dict(recipe=RECIPE,state="verified_feature_preparation_only",production_ready=False,
                corpus_dispositions=dict(dispositions),corpus_dispositions_by_source={k:dict(v) for k,v in by_source.items()},
                moment_identities=len(store.identities),moment_groups=len(store.groups),
                moment_windows=sum(v[1] for v in store.groups.values()),weak_support_by_source_class=support,
                estimated_retained_private_bytes=store.bytes+used+bag_bytes,
                snapshot_sha256=c["report"]["snapshot_sha256"],pool_sha256=c["report"]["pool_sha256"],
                cutoff=c["report"]["cutoff"],recent_held_additions_outside_snapshot=added,
                atomic_fence_verified=False)
    return report,(store,bags,rows)
