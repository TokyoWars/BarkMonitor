"""Source-only reconciliation of two RC72-era persisted membership commitments.

No I/O, CLI, connector, training, fit, evidence mutation or audit invocation.
Trusted local caller must supply the fixed existing replay/corpus file bytes,
actual retained member witnesses (if available) and the exact private audit
context. Missing witnesses are never reconstructed from current eligibility.
All outputs are anonymous aggregate observations; no protected predictions.
"""
import ast
from collections import Counter, defaultdict
import hashlib
import json
import math
import re

RC72 = "ace16d3ab068c269fe495bc2a6ba94fc0fd3ef4b069e56ad7ed2ebc431a05a5c"
WORKER = "c5a22ce5b89fed58ea17d22c3bcf2e43f22ca91a48d472205d0a256ccf0c874a"
ADAPTER = "48b7826021fdca8a29841c4408ec491f9e227735b185056cc7366b611191c8b4"
SHA = re.compile(r"[a-f0-9]{64}\Z")
MAX_RECORDS = 250_000
# Existing archive writer exact fixed files (not new read capabilities).
REPORT_FILE = "rc36-report.json"
CORPUS_FILE = "rc65-corpus-research.json"
LIMITS = {REPORT_FILE: 8 * 1024**2, CORPUS_FILE: 2 * 1024**2}
# Exposure inventory is much larger than these *two* latest replay commitments.
# The present worker does not supply persisted exact member witness for the
# following scopes. Keep these gaps explicit and never treat them as empty.
UNRESOLVED = (
    "prior_replay_corpus_and_reference_generations",
    "rc47_and_earlier_reference_members",
    "fit54_and_earlier_supervised_members",
    "standalone_and_apple_model_members",
    "development_selection_and_tuning_exposure",
    "previous_human_and_ai_assessment_exposure",
    "historical_validation_and_import_provenance",
    "research67_actual_frozen_feature_and_training_members",
)


def _sha(b):
    return hashlib.sha256(b).hexdigest()


def _valid_sha(s):
    return isinstance(s, str) and SHA.fullmatch(s) is not None


def _digest(obj):
    return _sha(json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode())


def _int(x):
    return type(x) is int and x >= 0


def _one(items):
    seq = list(items)
    if len(seq) != 1:
        raise ValueError("source anchor")
    return seq[0]


def _sources(raw):
    if type(raw) is not bytes or _sha(raw) != RC72:
        raise ValueError("exact RC72 required")
    tree = ast.parse(raw)
    result = []
    for name, pin in (("RC33_CODE", WORKER), ("M67_ADAPTER_SOURCE", ADAPTER)):
        node = _one(n for n in tree.body if isinstance(n, ast.Assign) and
                    any(isinstance(t, ast.Name) and t.id == name for t in n.targets))
        source = ast.literal_eval(node.value)
        if not isinstance(source, str) or _sha(source.encode()) != pin:
            raise ValueError("embedded source changed")
        result.append(ast.parse(source))
    return result


def _closure(adapter_tree):
    # Load only the exact pure adapter closure + digest on trusted pinned bytes.
    # Never import the dashboard/recorder or run an operational adapter function.
    nodes = [_one(n for n in adapter_tree.body if isinstance(n, ast.FunctionDef) and n.name == k)
             for k in ("digest", "certified_groups")]
    scope = dict(SHA=SHA, math=math, defaultdict=defaultdict, hashlib=hashlib, json=json)
    exec(compile(ast.Module(body=nodes,type_ignores=[]), "<exact pure RC72 closure>", "exec"),scope)
    return scope["certified_groups"]


def _pairs(pairs):
    d = {}
    for k, v in pairs:
        if k in d:
            raise ValueError("duplicate JSON key")
        d[k] = v
    return d


def _bad_constant(_):
    raise ValueError("nonfinite")


def _object(raw, limit):
    if type(raw) is not bytes or len(raw)>limit:
        raise ValueError("invalid bounded private reader bytes")
    doc = json.loads(raw,object_pairs_hook=_pairs,parse_constant=_bad_constant)
    if not isinstance(doc,dict):
        raise ValueError("expected object")
    return doc


def _validated_catalog(catalog,direct,closure):
    if not isinstance(catalog,dict) or not 0 < len(catalog) <= MAX_RECORDS:
        raise ValueError("catalog coverage")
    if not isinstance(direct,dict) or set(direct)!=set(catalog):
        raise ValueError("direct hold coverage")
    for k,v in catalog.items():
        if not isinstance(k,str) or not k or not isinstance(v,dict) or v.get("id")!=k or not _valid_sha(v.get("sha256")):
            raise ValueError("catalog identity")
        for t in ("start","end"):
            if type(v.get(t)) not in (int,float) or not math.isfinite(v[t]):
                raise ValueError("span")
        if v["end"]<=v["start"]:
            raise ValueError("invalid span")
        if not isinstance(direct[k],(list,tuple)) or any(not isinstance(r,str) or not r for r in direct[k]):
            raise ValueError("hold reason coverage")
    member,protected,_=closure(catalog,direct)
    if set(member)!=set(catalog):
        raise ValueError("component coverage")
    return member,protected


def _verify_corpus(report, artifact, artifact_raw, witness):
    """Exact RC65 CorpusLearning.finish serialization and artifact binding."""
    stats=report["stats"]
    coverage=stats["corpus65"]
    if not _int(stats.get("inventory")) or stats["inventory"]!=coverage.get("inventory") or stats.get("scored")!=stats["inventory"] or any(type(stats.get(k)) is not int or stats[k]!=0 for k in ("failed","warnings","short")):
        raise ValueError("completed replay coverage mismatch")
    if coverage.get("state")!="complete_research_fit" or artifact.get("recipe")!="all-eligible-recording-balanced-64d-moments-v1" or artifact.get("production_ready") is not False:
        raise ValueError("not a complete research-only artifact")
    if _sha(artifact_raw)!=coverage.get("artifact_sha256"):
        raise ValueError("artifact file no longer matches report")
    fingerprint=artifact.get("fingerprint")
    if not _valid_sha(fingerprint) or _digest({k:v for k,v in artifact.items() if k!="fingerprint"})!=fingerprint or coverage.get("research_feature_model_sha256")!=fingerprint:
        raise ValueError("artifact fingerprint")
    for k in ("review_snapshot_sha256","pool_snapshot_sha256","members_sha256"):
        if not _valid_sha(artifact.get(k)) or coverage.get(k)!=artifact[k]:
            raise ValueError("snapshot/member commitment mismatch")
    for a,b in (("unique_audio","unique_audio_learned"),("feature_windows","feature_windows_learned")):
        if not _int(artifact.get(a)) or artifact[a]<=0 or coverage.get(b)!=artifact[a]:
            raise ValueError("membership counts")
    counts=coverage.get("dispositions")
    allowed={"learned_unique_audio","duplicate_audio_represented","failed_verification","too_short_or_no_features","independent_or_proximity_hold","historical_validation_hold"}
    if not isinstance(counts,dict) or not set(counts)<=allowed or any(not _int(v) for v in counts.values()) or sum(counts.values())!=coverage.get("inventory") or counts.get("learned_unique_audio")!=artifact["unique_audio"]:
        raise ValueError("corpus conservation")
    represented=counts.get("learned_unique_audio",0)+counts.get("duplicate_audio_represented",0)
    if coverage.get("represented_recordings")!=represented or coverage.get("eligible_verified_recordings")!=represented:
        raise ValueError("corpus coverage")
    if witness is None:
        return None
    # Exact worker uses newline-joined lexically sorted distinct hashes (not
    # JSON; no trailing newline). Do not reconstruct a preimage by filtering
    # today's catalog or reading cached/held audio.
    if not isinstance(witness,list) or not 0<len(witness)<=MAX_RECORDS or any(not _valid_sha(h) for h in witness) or len(set(witness))!=len(witness):
        raise ValueError("invalid retained corpus witness")
    if len(witness)!=artifact["unique_audio"] or _sha("\n".join(sorted(witness)).encode())!=artifact["members_sha256"]:
        raise ValueError("corpus membership preimage mismatch")
    return set(witness)


def _verify_reference(report,witness):
    """Exact RC65 fit_reference_groups used-list serialization.

    Used = ordered list of (label, sources); sources are ordered
    (sha256, exact marked times) pairs. Order matters in canonical JSON.
    """
    t=report["stats"]["target65"]
    if t.get("recipe")!="target65-marked-group-balanced-v1" or t.get("production_ready") is not False:
        raise ValueError("reference recipe")
    if not _valid_sha(t.get("review_snapshot_sha256")) or not _valid_sha(t.get("training_members_sha256")):
        raise ValueError("reference member commitment")
    gc=t.get("reference_groups")
    if not isinstance(gc,dict) or set(gc)!={"T","O"} or any(not _int(n) for n in gc.values()):
        raise ValueError("reference group counts")
    if t.get("state") not in ("retrospective_candidate_fitted","insufficient_reference_groups"):
        raise ValueError("unknown reference fit")
    # Insufficient groups still may have had feature/reference exposure.
    if t["state"]=="retrospective_candidate_fitted" and (min(gc.values())<2 or not _valid_sha(t.get("reference_sha256"))):
        raise ValueError("missing fitted fingerprint")
    if witness is None:
        return None
    if not isinstance(witness,list) or len(witness)>MAX_RECORDS:
        raise ValueError("reference witness")
    seen=set()
    groups=Counter()
    mark_count=0
    for g in witness:
        if not isinstance(g,(list,tuple)) or len(g)!=2 or g[0] not in ("T","O") or not isinstance(g[1],(list,tuple)) or not g[1]:
            raise ValueError("reference group")
        groups[g[0]]+=1
        for item in g[1]:
            if not isinstance(item,(tuple,list)) or len(item)!=2 or not _valid_sha(item[0]) or item[0] in seen or not isinstance(item[1],(list,tuple)) or not item[1]:
                raise ValueError("reference member")
            marks=item[1]
            mark_count+=len(marks)
            if mark_count>2_000_000 or len(seen)>=MAX_RECORDS or any(type(x) not in (int,float) or not math.isfinite(x) or x<0 for x in marks) or list(marks)!=sorted(set(marks)):
                raise ValueError("reference marks")
            seen.add(item[0])
    if dict(T=groups["T"],O=groups["O"])!=gc or _digest(witness)!=t["training_members_sha256"]:
        raise ValueError("reference witness commitment mismatch")
    return seen


def observe(dashboard_bytes, report_bytes, corpus_bytes, catalog, direct_hold_reasons,
            corpus_witness=None, reference_witness=None, guard=None):
    """Get anonymous *partial* commitment/hold intersection observation.

    Fixed report/corpus bytes and a private actual adapter catalog/direct-hold
    snapshot must be read through a future trusted local authorized path.
    Guard must attest that snapshot and protection are stable; absence fails
    closed. Present helper verifies pure mechanics, not runtime provenance.
    Witness preimages, if independently retained, remain local. No private
    rows/digests or input errors are returned. No scope is certified.
    """
    reasons=Counter()
    out={}
    known={}
    member=protected=None
    phase="source_or_guard_unverified"
    try:
        if not callable(guard):
            raise ValueError("local guard required")
        guard()
        _, adapter=_sources(dashboard_bytes)
        phase="catalog_or_hold_metadata_unverified"
        member,protected=_validated_catalog(catalog,direct_hold_reasons,_closure(adapter))
        out.update(catalog_records=len(catalog), distinct_catalog_hashes=len({x["sha256"] for x in catalog.values()}),
                   protected_component_records=sum(member[k] in protected for k in catalog),
                   protected_components=len(protected))
        guard()
        phase="replay_commitment_unverified"
        report=_object(report_bytes,LIMITS[REPORT_FILE])
        if report.get("state")!="completed" or report.get("production_ready") is not False or not _valid_sha(report.get("algorithm")) or not isinstance(report.get("stats"),dict):
            raise ValueError("complete private replay required")
        # No report timestamp or actual artifact source provenance is inferred
        # from bytes. Exact dashboard pin establishes only serialization.
        for name, fn in (("corpus65",lambda:_verify_corpus(report,_object(corpus_bytes,LIMITS[CORPUS_FILE]),corpus_bytes,corpus_witness)),
                         ("target65",lambda:_verify_reference(report,reference_witness))):
            phase=name+"_commitment_or_witness_unverified"
            try:
                result=fn()
                if result is None:
                    reasons[name+"_retained_preimage_missing"]+=1
                else:
                    known[name]=result
            except (ValueError,TypeError,KeyError,AttributeError,OverflowError):
                reasons[phase]+=1
        guard()
        phase="membership_intersection_unverified"
        covered=set().union(*known.values())
        byhash=defaultdict(list)
        for k,x in catalog.items():
            byhash[x["sha256"]].append(k)
        allmatched=covered&set(byhash)
        protectedhashes={h for h,ks in byhash.items() if any(member[k] in protected for k in ks)}
        protectedmatched=allmatched&protectedhashes
        exposedgroups={member[k] for h in allmatched for k in byhash[h]}
        out.update(commitment_witnesses_matched=len(known), distinct_known_exposed_hashes=len(covered),
                   known_exposed_hashes_missing_catalog=len(covered-allmatched),
                   known_exposed_alias_records=sum(len(byhash[h]) for h in allmatched),
                   known_exposed_episode_groups=len(exposedgroups),
                   known_exposed_held_hashes=len(protectedmatched),
                   known_exposed_held_alias_records=sum(len(byhash[h]) for h in protectedmatched),
                   known_exposed_held_groups=len(exposedgroups&protected),
                   by_commitment={name: len(known[name]) for name in sorted(known)},
                   known_cross_commitment_hashes=len(known.get("corpus65",set())&known.get("target65",set())))
        # Intersection is a blocker, not authority to remove holds.
        if protectedmatched:
            reasons["previously_exposed_now_component_held"]+=len(protectedmatched)
        if covered-allmatched:
            reasons["known_exposure_missing_catalog"]+=len(covered-allmatched)
        phase="guard_failed"
        guard()
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError, OSError, RuntimeError):
        reasons[phase]+=1
    return dict(counts=out, blockers=dict(sorted(reasons.items())),
                unresolved_required_exposure_scopes=list(UNRESOLVED),
                complete_exposure_registry_verified=False, training_membership_verified=False,
                independent_cohort_verified=False, inventory_fence_verified=False,
                clock_mapping_verified=False, cutover_authorized=False, production_ready=False)
