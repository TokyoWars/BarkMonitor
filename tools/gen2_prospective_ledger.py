"""Off-production local prospective membership ledger.
A future trusted, independently authorized local caller supplies an exclusive
private SQLite connection and verifies actual inventory, clock, audio, label,
group and capture provenance. This code cannot certify those inputs, ensure
complete exposure capture, select a real cutoff, or activate a model.
No network, remote endpoint, audio access or production operations.
"""
import hashlib
import json
import re

SHA = re.compile(r"[0-9a-f]{64}\Z")
ZERO = "0" * 64
LIMIT = 500000
BATCH_LIMIT = 50000
FIELDS = {
    "boundary": {"cutoff_us", "fence_sha", "clock_sha", "inventory_sha", "quarantine_sha"},
    "record": {"sha", "group_sha", "feature_sha", "label_sha", "scope", "start_us",
               "end_us", "disposition"},
    "fit": {"sha"},
    "representation": {"sha"},
    "freeze": {"artifact_sha", "recipe_sha", "membership_sha", "frozen_at_us"},
    "reserve": {"sha"},
    "evaluate": {"sha", "artifact_sha", "assessment_sha"},
}


def digest(x):
    return hashlib.sha256(json.dumps(x,sort_keys=True,separators=(",",":"),
                                    allow_nan=False).encode()).hexdigest()


def valid_sha(x):
    return isinstance(x,str) and SHA.fullmatch(x) is not None


def integer(x):
    return type(x) is int and x >= 0


def payload_ok(kind,p):
    if kind not in FIELDS or not isinstance(p,dict) or set(p)!=FIELDS[kind]:
        raise ValueError("event schema")
    for k,v in p.items():
        if (k=="sha" or k.endswith("_sha")) and not valid_sha(v) and not (kind=="record" and k in ("feature_sha","label_sha") and v is None):
            raise ValueError("digest schema")
        if k.endswith("_us") and not integer(v):
            raise ValueError("time schema")


class Ledger:
    """Append transaction checks and private membership commitments.

    The caller must independently anchor the expected head, protect the
    database directory and invoke this API for ALL actual model exposures.
    Self-contained hash chains do not prove against full database replacement.
    """
    def __init__(self,conn):
        self.conn=conn
        conn.execute("CREATE TABLE IF NOT EXISTS gen2_events (seq INTEGER PRIMARY KEY, kind TEXT NOT NULL, payload TEXT NOT NULL, previous TEXT NOT NULL, head TEXT NOT NULL UNIQUE)")
        conn.commit()

    def _read(self):
        rows=list(self.conn.execute("SELECT seq,kind,payload,previous,head FROM gen2_events ORDER BY seq LIMIT ?",(LIMIT+1,)))
        if len(rows)>LIMIT:
            raise ValueError("ledger bound")
        head=ZERO
        state={"boundary":None,"records":{},"fit":set(),"representation":set(),"freeze":None,"reserve":set(),"eval":set(),
               "blocked_groups":set(),"fit_groups":set(),"group_first":{}}
        for i,(seq,kind,raw,previous,next_head) in enumerate(rows,1):
            p=json.loads(raw)
            if seq!=i or previous!=head or next_head!=digest([seq,kind,p,previous]):
                raise ValueError("ledger integrity")
            self._apply(state,kind,p)
            head=next_head
        return head,len(rows),state

    @staticmethod
    def _bad(state,group):
        return group in state["blocked_groups"]

    @staticmethod
    def _membership(s):
        if not s["representation"]:
            # Preserve the exact legacy commitment for archived test ledgers.
            return digest([s["records"][h] for h in sorted(s["fit"])])
        return digest({"schema":2,
                       "representation":[s["records"][h] for h in sorted(s["representation"])],
                       "supervised":[s["records"][h] for h in sorted(s["fit"])]})

    def _apply(self,s,kind,p):
        payload_ok(kind,p)
        b=s["boundary"];f=s["freeze"];r=s["records"]
        if kind=="boundary":
            if b is not None:
                raise ValueError("boundary already recorded")
            s["boundary"]=p
            return
        if b is None:
            raise ValueError("boundary missing")
        if kind=="record":
            if p["scope"] not in ("historical","fresh","bridge") or p["disposition"] not in ("eligible","protected","quarantine") or not p["start_us"]<p["end_us"]:
                raise ValueError("record scope")
            cutoff=b["cutoff_us"]
            expected="historical" if p["end_us"]<=cutoff else "fresh" if p["start_us"]>=cutoff else "bridge"
            if p["scope"]!=expected or (expected=="bridge" and p["disposition"]=="eligible"):
                raise ValueError("boundary scope")
            if p["sha"] in r:
                raise ValueError("duplicate recording hash")
            r[p["sha"]]=p
            group=p["group_sha"]
            if p["disposition"]!="eligible":
                s["blocked_groups"].add(group)
            # Historical and bridge rows necessarily predate any valid freeze.
            s["group_first"][group]=min(s["group_first"].get(group,p["start_us"]),p["start_us"])
            return
        if kind=="freeze":
            if f is not None or not s["fit"] or p["membership_sha"]!=self._membership(s) or p["frozen_at_us"]<b["cutoff_us"]:
                raise ValueError("invalid freeze")
            if s["representation"]:
                expected={h for h,x in r.items() if x["disposition"]=="eligible"
                          and not self._bad(s,x["group_sha"]) and x["end_us"]<=p["frozen_at_us"]}
                if not s["fit"] <= s["representation"] or expected!=s["representation"]:
                    raise ValueError("representation membership incomplete or changed")
            if any(r[h]["end_us"]>p["frozen_at_us"] or self._bad(s,r[h]["group_sha"]) for h in s["fit"]|s["representation"]):
                raise ValueError("fit exposed or protected")
            s["freeze"]=p
            return
        h=p["sha"]
        if h not in r:
            raise ValueError("record missing")
        x=r[h];g=x["group_sha"]
        fit_groups=s["fit_groups"]
        if x["disposition"]!="eligible" or self._bad(s,g):
            raise ValueError("protected group")
        if kind=="representation":
            # Conservative exposure reservation BEFORE moments are consumed.
            # A failed/interrupted fit leaves this group ineligible for testing.
            if f is not None or h in s["representation"] or h in s["reserve"] or not valid_sha(x["feature_sha"]):
                raise ValueError("representation exposure immutable")
            if s["fit"]:
                raise ValueError("representation must precede supervised fit")
            s["representation"].add(h)
            fit_groups.add(g)
        elif kind=="fit":
            if s["representation"] and h not in s["representation"]:
                raise ValueError("unreserved representation exposure")
            if f is not None or h in s["fit"] or h in s["reserve"] or not valid_sha(x["feature_sha"]) or not valid_sha(x["label_sha"]):
                raise ValueError("fit immutable")
            s["fit"].add(h)
            fit_groups.add(g)
        elif kind=="reserve":
            if (f is None or x["scope"]!="fresh" or x["start_us"]<f["frozen_at_us"]
                or g in fit_groups or h in s["reserve"]
                or s["group_first"][g]<f["frozen_at_us"]):
                raise ValueError("prior exposure or not prospective")
            s["reserve"].add(h)
        elif kind=="evaluate":
            if f is None or p["artifact_sha"]!=f["artifact_sha"] or h not in s["reserve"] or h in s["eval"] or g in fit_groups or s["group_first"][g]<f["frozen_at_us"]:
                raise ValueError("invalid evaluation")
            s["eval"].add(h)

    def append(self,kind,payload,expected_head):
        return self.append_batch(((kind,payload),),expected_head)

    def append_batch(self,events,expected_head):
        """Import a bounded batch all-or-nothing, verifying the anchored prefix once.

        Trusted local caller supplies private, independently verified events;
        atomically commit the returned head to its independently maintained
        anchoring protocol before relying on the batch. No local attestation
        or production authorization is implied by a successful transaction.
        """
        if not valid_sha(expected_head):
            raise ValueError("external head required")
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            head,n,s=self._read()
            if expected_head!=head:
                raise ValueError("stale or replaced ledger")
            count=0
            for kind,payload in events:
                if count>=BATCH_LIMIT or n>=LIMIT:
                    raise ValueError("ledger or batch bound")
                # Canonicalize each event once and never retain a caller-owned
                # mutable object in the replay state.
                raw=json.dumps(payload,sort_keys=True,separators=(",",":"),allow_nan=False)
                p=json.loads(raw)
                self._apply(s,kind,p)
                new=digest([n+1,kind,p,head])
                self.conn.execute("INSERT INTO gen2_events VALUES (?,?,?,?,?)",
                    (n+1,kind,raw,head,new))
                n+=1
                count+=1
                head=new
            if count==0:
                raise ValueError("empty batch")
            self.conn.commit()
            return head
        except BaseException:
            self.conn.rollback()
            raise

    def aggregate(self,expected_head):
        head,n,s=self._read()
        if not valid_sha(expected_head) or head!=expected_head:
            raise ValueError("external head mismatch")
        r=s["records"]
        active=s["fit"]|s["representation"]|s["reserve"]
        bad_groups={r[h]["group_sha"] for h in active if self._bad(s,r[h]["group_sha"])}
        if s["freeze"] is not None:
            freeze_at=s["freeze"]["frozen_at_us"]
            reserve_groups={r[h]["group_sha"] for h in s["reserve"]}
            bad_groups.update(x["group_sha"] for x in r.values()
                if x["group_sha"] in reserve_groups and
                (x["scope"]!="fresh" or x["start_us"]<freeze_at))
        return dict(events=n,records=len(r),fit_records=len(s["fit"]),representation_exposure_records=len(s["representation"]),
                    reserved_records=len(s["reserve"]),evaluated_records=len(s["eval"]),
                    conflicting_groups=len(bad_groups),boundary_recorded=s["boundary"] is not None,
                    candidate_recorded=s["freeze"] is not None,
                    actual_boundary_verified=False,training_membership_verified=False,
                    independent_validation_verified=False,production_ready=False)

    def membership_commitment(self,expected_head):
        head,_,s=self._read()
        if head!=expected_head or not valid_sha(expected_head):
            raise ValueError("external head mismatch")
        return self._membership(s)

    def staging_plan(self, expected_head):
        """Private staging preflight; an empty eligible prefix is allowed."""
        head,_,s=self._read()
        if not valid_sha(expected_head) or head!=expected_head or s["boundary"] is None:
            raise ValueError("external head or boundary missing")
        if s["fit"] or s["representation"] or s["freeze"] or s["reserve"] or s["eval"]:
            raise ValueError("prior fit exposure or freeze")
        selected={h:r for h,r in s["records"].items()
                  if r["disposition"]=="eligible" and not self._bad(s,r["group_sha"])}
        if any(not valid_sha(r["feature_sha"]) for r in selected.values()):
            raise ValueError("eligible feature inventory incomplete")
        return selected,frozenset(s["blocked_groups"])

    def representation_plan(self, expected_head):
        """Private pre-fit snapshot; no protected or unavailable inputs.

        All eligible rows in unblocked components must have verified features.
        A previous reservation means a prior attempt may have exposed records:
        refuse a second automatic fit until a trusted local lifecycle resolves it.
        The caller must independently anchor the ledger and guard current inventory.
        """
        selected,blocked=self.staging_plan(expected_head)
        if not selected:
            raise ValueError("eligible feature inventory incomplete")
        return selected,blocked

    def reserve_representation(self, expected_head, exact_members):
        """Reserve the entire current eligible set before any learner consumes it."""
        selected,_=self.representation_plan(expected_head)
        members=tuple(exact_members)
        if len(members)!=len(set(members)) or set(members)!=set(selected):
            raise ValueError("representation membership incomplete or duplicate")
        return self.append_batch((("representation",{"sha":h}) for h in sorted(members)), expected_head)
