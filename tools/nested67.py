"""Research-only nested group CV for a recording-balanced acoustic representation.
No recorder, evidence, ordinance scorer, threshold or active model changes.
Inputs must be independently verified, eligible development-only records;
the caller is responsible for building certified alias/proximity components.
"""
import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass
import numpy as np

RECIPE = "nested67-whitened-group-ridge-any-bark-v1"
THRESHOLDS = tuple(np.arange(-0.5, 1.51, 0.05).round(6))
RIDGE = 0.25
COV_FLOOR = 1e-4

@dataclass(frozen=True)
class Corpus:
    identity: str
    group: str
    mean: np.ndarray
    second: np.ndarray
    windows: int
    protected: bool = False

@dataclass(frozen=True)
class Label:
    identity: str
    group: str
    label: str  # T/O (bark), N (non-bark); exact reviewed feature intervals only
    start_frame: int
    end_frame: int
    features: np.ndarray
    baseline: np.ndarray  # boolean flags from frozen current any-bark scorer

def moment(identity, group, features, protected=False):
    f = np.asarray(features, dtype=np.float64)
    if f.ndim != 2 or f.shape[1] != 64 or not len(f) or not np.isfinite(f).all():
        raise ValueError("invalid feature windows")
    return Corpus(identity, group, f.mean(0), f.T @ f / len(f), len(f), protected)

def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()

def preflight(corpus, labels, forbidden_groups):
    # Fail closed on protected aliases, group mismatch, missing source or invalid input.
    by_id = {}
    protected_groups = set(forbidden_groups)
    for r in corpus:
        if not r.identity or not r.group or r.windows <= 0 or r.mean.shape != (64,) or r.second.shape != (64,64) or not np.isfinite(r.mean).all() or not np.isfinite(r.second).all():
            raise ValueError("invalid corpus record")
        if r.protected:
            protected_groups.add(r.group)
        if r.identity in by_id:
            p = by_id[r.identity]
            if p.group != r.group or p.windows != r.windows or not np.array_equal(p.mean,r.mean) or not np.array_equal(p.second,r.second):
                raise ValueError("inconsistent exact identity")
        else:
            by_id[r.identity] = r
    intervals = defaultdict(list)
    for row in labels:
        r = by_id.get(row.identity)
        if r is None or row.group != r.group or row.group in protected_groups:
            raise ValueError("missing or protected label source")
        f, b = np.asarray(row.features), np.asarray(row.baseline)
        if row.label not in ("T","O","N") or f.ndim != 2 or f.shape[1] != 64 or not len(f) or not np.isfinite(f).all() or b.dtype != bool or b.shape != (len(f),):
            raise ValueError("invalid development label")
        if not isinstance(row.start_frame,int) or not isinstance(row.end_frame,int) or not 0 <= row.start_frame < row.end_frame:
            raise ValueError("invalid reviewed interval")
        intervals[row.identity].append((row.start_frame,row.end_frame))
    for ranges in intervals.values():
        ranges.sort()
        if any(b[0] < a[1] for a,b in zip(ranges,ranges[1:])):
            raise ValueError("duplicate or overlapping reviewed intervals require prior reconciliation")
    return by_id, protected_groups

def fit(corpus_by_id, labels, excluded):
    # Every inner and outer fitting call receives union of all excluded groups.
    # The full-corpus RC65 moments must never be reused in cross-validation.
    rows = sorted((r for r in corpus_by_id.values() if r.group not in excluded), key=lambda r:r.identity)
    if not rows:
        raise ValueError("no eligible acoustic moments")
    mu = np.mean([r.mean for r in rows], axis=0)
    cov = np.mean([r.second for r in rows], axis=0) - np.outer(mu,mu)
    eigen, basis = np.linalg.eigh((cov+cov.T)/2)
    scale = max(float(np.max(eigen)), 1e-8)
    transform = (basis * (np.maximum(eigen, scale*COV_FLOOR)**-0.5)) @ basis.T
    grouped = defaultdict(list)
    for row in sorted(labels,key=lambda r:(r.identity,r.start_frame,r.end_frame)):
        if row.group not in excluded:
            grouped[(row.group, row.label != "N")].append(np.asarray(row.features))
    class_counts = {c:sum(k[1] == c for k in grouped) for c in (False,True)}
    if min(class_counts.values()) == 0:
        raise ValueError("fold missing bark or noise")
    # Equal class mass, then equal group/class mass, then equal feature-window mass.
    # Accumulate weighted normal equations, avoiding a corpus-sized design matrix.
    xx = np.zeros((65,65)); xy = np.zeros(65)
    for (_, positive), arrays in sorted(grouped.items()):
        f = np.concatenate(arrays)
        z = np.column_stack((np.ones(len(f)), (f-mu) @ transform))
        w = 0.5 / (class_counts[positive]*len(f))
        xx += w * (z.T @ z); xy += w * z.sum(0)*positive
    penalty = np.eye(65)*RIDGE; penalty[0,0] = 0
    coef = np.linalg.solve(xx+penalty,xy)
    model = dict(recipe=RECIPE, mean=mu.tolist(), whiten=transform.tolist(), coefficient=coef.tolist(),
                 member_sha256=digest([r.identity for r in rows]), corpus_count=len(rows),
                 class_groups={str(k):v for k,v in class_counts.items()}, ridge=RIDGE, cov_floor=COV_FLOOR)
    model["fingerprint"] = digest(model)
    return model

def group_scores(model, rows, eval_groups):
    mu, w, c = (np.asarray(model[k]) for k in ("mean","whiten","coefficient"))
    out = {}
    for row in rows:
        if row.group not in eval_groups:
            continue
        score = float(np.max(c[0] + ((row.features-mu) @ w) @ c[1:]))
        key = (row.group,row.label)
        old = out.get(key,(-np.inf,False))
        out[key] = (max(old[0],score),old[1] or bool(np.any(row.baseline)))
    return out

def metrics(scores, threshold, rescue=False):
    report = {}
    for label in ("T","O","N"):
        values = [v for k,v in scores.items() if k[1]==label]
        report[label] = {"groups":len(values), "baseline_positive":sum(b for _,b in values),
                         "candidate_positive":sum(s>=threshold or (rescue and b) for s,b in values)}
    return report

def choose_threshold(scores, rescue):
    # Development-only noise budget; maximize target group recall, then other bark group recall,
    # then minimize noise flags, then select stricter cutoff. No independent data.
    if not all(any(k[1]==c for k in scores) for c in ("T","N")):
        raise ValueError("inner calibration lacks target/noise groups")
    feasible = []
    for t in (float("inf"),)+THRESHOLDS:
        m=metrics(scores,t,rescue)
        if m["N"]["candidate_positive"] <= m["N"]["baseline_positive"]:
            feasible.append((m["T"]["candidate_positive"],m["O"]["candidate_positive"],
                             -m["N"]["candidate_positive"],t))
    return max(feasible)[3]

def split_groups(groups, k):
    ordered=sorted(groups, key=lambda g:(hashlib.sha256(("nested67|"+g).encode()).hexdigest(),g))
    if len(ordered)<k:
        raise ValueError("insufficient groups")
    return [set(ordered[i::k]) for i in range(k)]

def nested_cv(corpus, labels, forbidden_groups, outer_k=5, inner_k=4):
    if outer_k<2 or inner_k<2:
        raise ValueError("nested folds required")
    if not forbidden_groups:
        raise ValueError("explicit reserved-group set required")
    by_id, protected = preflight(corpus,labels,forbidden_groups)
    groups={r.group for r in labels}
    totals={rule:{c:{"groups":0,"baseline_positive":0,"candidate_positive":0} for c in ("T","O","N")}
            for rule in ("candidate_only","baseline_rescue")}
    folds=[]
    for outer in split_groups(groups,outer_k):
        inner_scores={}
        fingerprints=[]
        for inner in split_groups(groups-outer,inner_k):
            model=fit(by_id,labels,protected|outer|inner)
            fingerprints.append(model["fingerprint"])
            inner_scores.update(group_scores(model,labels,inner))
        if set(k[0] for k in inner_scores)!=groups-outer:
            raise ValueError("inner held-out coverage mismatch")
        thresholds={r:choose_threshold(inner_scores,r=="baseline_rescue") for r in totals}
        model=fit(by_id,labels,protected|outer)
        scores=group_scores(model,labels,outer)
        for rule,t in thresholds.items():
            m=metrics(scores,t,rule=="baseline_rescue")
            for c in m:
                for field in m[c]:
                    totals[rule][c][field]+=m[c][field]
        folds.append({"outer_group_count":len(outer),"fit_fingerprint":model["fingerprint"],
                      "inner_fit_fingerprints":fingerprints,
                      "thresholds":{r:t if np.isfinite(t) else "disabled" for r,t in thresholds.items()},
                      "eligible_fit_corpus_identities":model["corpus_count"]})
    return {"recipe":RECIPE,"scope":"development nested CV only", "production_ready":False,
            "outer_folds":folds,"metrics":totals,"groups":len(groups)}
