"""Local, off-production RC72 feature-to-ledger bridge.

Only a trusted local shadow worker may call this module with a separately
verified, private eligibility plan and an already reconciled RC72 catalog.
No remote endpoint, installer, model fit, evidence mutation or authorization.
No old-audit execution. Returned feature arrays and events stay on the Mac.
"""
import ast
import hashlib
import io
import json
import wave

import numpy as np
from scipy import signal

from gen2_prospective_ledger import valid_sha, digest

DASHBOARD_SHA = "ace16d3ab068c269fe495bc2a6ba94fc0fd3ef4b069e56ad7ed2ebc431a05a5c"
CORE_SHA = "345ad23ce55618b8f049e3a03f07463eab3789efae05c697a177817b3d565d56"
CV_SHA = "da1a6ce23fb51024296c3de6ee397ca48ede3bb3a9b82385a47ce6362fa026d5"
RATE = 48000
WINDOW = 24000
MAX_RAW = 32 * 1024 * 1024
MAX_ALIASES = 1024


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _literal(tree, name, expected):
    vals = [n.value.value for n in tree.body if isinstance(n, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == name for t in n.targets)
            and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str)]
    if len(vals) != 1 or sha(vals[0].encode()) != expected:
        raise ValueError("source pin")
    return vals[0]


def _function(source, name, namespace):
    # Execute only the pinned pure function, not module initialization or CLI.
    nodes = [n for n in ast.parse(source).body
             if isinstance(n, ast.FunctionDef) and n.name == name]
    if len(nodes) != 1 or nodes[0].decorator_list:
        raise ValueError("function pin")
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "<pinned RC72>", "exec"), namespace)
    return namespace[name]


class FeatureEngine:
    def __init__(self, dashboard_bytes):
        if type(dashboard_bytes) is not bytes or sha(dashboard_bytes) != DASHBOARD_SHA:
            raise ValueError("dashboard pin")
        tree = ast.parse(dashboard_bytes)
        core = _literal(tree, "STANDALONE_V05_CODE", CORE_SHA)
        cv = _literal(tree, "RC23_WORKER_CODE", CV_SHA)
        self.extract = _function(core, "extract", {"np": np, "signal": signal,
            "RATE":16000, "FEATURE_WINDOW":.5, "FEATURE_HOP":.25, "DIM":64})
        self.windows = _function(cv, "extract_windows", {"RATE":RATE})
        # Platform numerical libraries are part of the recipe, not incidental.
        import scipy
        self.recipe_sha = digest([DASHBOARD_SHA, CORE_SHA, CV_SHA,
                                  np.__version__, scipy.__version__])

    def features(self, raw, expected):
        if type(raw) is not bytes or not 0 < len(raw) <= MAX_RAW or sha(raw) != expected:
            raise ValueError("unverified raw")
        with wave.open(io.BytesIO(raw), "rb") as w:
            if (w.getnchannels(),w.getsampwidth(),w.getframerate(),w.getcomptype()) != (1,2,RATE,"NONE"):
                raise ValueError("WAV format")
            n = w.getnframes()
            pcm_bytes = w.readframes(n)
            if n < 4*RATE or len(pcm_bytes) != 2*n:
                raise ValueError("incomplete PCM")
        pos, matrix, _ = self.windows(np.frombuffer(pcm_bytes, "<i2"), self.extract)
        pos = np.ascontiguousarray(pos, dtype="<i8")
        matrix = np.ascontiguousarray(matrix, dtype="<f4")
        if (not len(pos) or matrix.shape != (len(pos),64) or not np.isfinite(matrix).all()
                or np.any(pos < 0) or np.any(pos + WINDOW > n) or np.any(np.diff(pos) <= 0)):
            raise ValueError("invalid feature support")
        commitment = digest([self.recipe_sha, expected, n, len(pos),
                              sha(pos.tobytes()), sha(matrix.tobytes())])
        pos.flags.writeable = False
        matrix.flags.writeable = False
        return n, pos, matrix, commitment


def context_commitment(context):
    """Private binding to the exact resolved catalog and hold/label rows."""
    return digest([context["catalog"],context["groups"],sorted(context["protected"]),
                   context["direct"], sorted(context["extra"]),context["rows"]])


def prepare_one(engine, context, plan, guard, read_verified, *, committed=False):
    """Prepare one exact recording identity for a private prospective ledger.

    The plan is supplied by the separately verified local boundary/protection
    collector, never by remote callers. Its record IDs cover ALL known aliases.
    The reconciled context is from RC72's existing private adapter. No fit event
    is emitted: membership is committed only by the learner after actual use.
    """
    fields = {"sha","group_sha","record_ids","start_us","end_us","cutoff_us",
              "snapshot_sha","pool_sha","context_sha","disposition"}
    if not isinstance(plan,dict) or set(plan) != fields:
        raise ValueError("plan schema")
    h,g = plan["sha"], plan["group_sha"]
    if not all(valid_sha(v) for v in (h,g,plan["snapshot_sha"],plan["pool_sha"],plan["context_sha"])):
        raise ValueError("plan pin")
    if plan["disposition"] != "eligible" or any(type(plan[k]) is not int or plan[k] < 0
            for k in ("start_us","end_us","cutoff_us")):
        raise ValueError("not eligible")
    start,end,cutoff = (plan[k] for k in ("start_us","end_us","cutoff_us"))
    if not start < end or start < cutoff < end:
        raise ValueError("invalid or bridge span")
    guard()
    snap, pool = context["snapshot"], context["pool"]
    if digest(snap) != plan["snapshot_sha"] or digest(pool) != plan["pool_sha"]:
        raise ValueError("review or hold snapshot drift")
    if context_commitment(context) != plan["context_sha"]:
        raise ValueError("catalog or reconciliation drift")
    catalog,groups = context["catalog"],context["groups"]
    ids = sorted(k for k,v in catalog.items() if v["sha256"] == h)
    if not 0 < len(ids) <= MAX_ALIASES or ids != plan["record_ids"]:
        raise ValueError("alias inventory changed")
    if g in context["protected"] or any(groups[k] != g or context["direct"][k]
                                       or k in context["extra"] for k in ids):
        raise ValueError("held or unresolved identity")
    # Only effective reconciled metadata is accepted; labels remain weak/point/
    # interval evidence. Never infer identity or frame duration from whole tags.
    rows = [r for r in context["rows"] if r.get("sha") == h
            and r.get("group") == g and r.get("disposition") == "awaiting_verified_features"]
    if any(r.get("id") not in ids for r in rows):
        raise ValueError("label identity mismatch")
    label_keys = ("source","key","id","sha","group","scope","label","a","b","disposition")
    labels = sorted(([r.get(k) for k in label_keys] for r in rows),
                    key=lambda x: json.dumps(x, sort_keys=True, allow_nan=False))
    # No cached features and no protected audio: every alias must pass actual
    # original verification plus the same raw digest. Extract once per identity.
    first = None
    for k in ids:
        guard()
        raw = read_verified(catalog[k])
        if type(raw) is not bytes or len(raw)>MAX_RAW or sha(raw) != h:
            raise ValueError("alias bytes mismatch")
        if first is None:
            first = raw
    n,pos,matrix,feature_sha = engine.features(first,h)
    # Bounds are conservative: cannot be shorter than the actual PCM duration.
    if (end-start)*RATE < n*1_000_000:
        raise ValueError("clock bounds too short")
    for label in labels:
        a,b = label[7:9]
        if type(a) is not int or type(b) is not int or not 0<=a<=b<=n:
            raise ValueError("label outside verified PCM")
        if label[5]=="point" and a!=b or label[5]!="point" and a>=b:
            raise ValueError("invalid label support")
    label_sha = digest(labels) if labels else None
    guard()
    if context_commitment(context) != plan["context_sha"]:
        raise ValueError("catalog or reconciliation drift")
    if digest(context["snapshot"]) != plan["snapshot_sha"] or digest(context["pool"]) != plan["pool_sha"]:
        raise ValueError("review or hold snapshot drift")
    event = {"sha":h,"group_sha":g,"feature_sha":feature_sha,"label_sha":label_sha,
             "scope":"historical" if end<=cutoff else "fresh","start_us":start,
             "end_us":end,"disposition":"eligible"}
    if committed:
        # The learner can rederive both exact feature and label commitments;
        # never prove features by trusting copied digest strings alone.
        return event, dict(frame_count=n, positions=pos, matrix=matrix,
                           labels=labels, recipe_sha=engine.recipe_sha)
    return event, (pos,matrix,labels)
