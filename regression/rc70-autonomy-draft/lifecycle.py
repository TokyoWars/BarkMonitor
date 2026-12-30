"""Development-only transaction lifecycle for the existing dashboard updater.

Not a CLI, scheduler, remote endpoint, local grant issuer, or installed updater.
Only a future verified local adapter may implement the Port contract. Hashes and
boolean assertions from a manifest or remote caller are not trusted evidence.
The fixture exercises the transaction; it never invokes launchctl or the Mac.
"""
from dataclasses import dataclass, replace
from enum import Enum
from pathlib import Path
from contextlib import contextmanager
import os, re, sqlite3, stat, time
from eligibility import Candidate, LocalGrant, Live, Reason, evaluate, SHA, COMMIT, has

class Outcome(str,Enum):
    INSTALLED='installed_verified'
    RESTORED='previous_dashboard_verified'
    BLOCKED='blocked'
    RECOVERY='recovery_required'
    INTERRUPTED='interrupted_no_install'
    NO_CANDIDATE='no_candidate'

@dataclass(frozen=True)
class RuntimeProof:
    selected_source_sha:str
    running_source_sha:str
    rc:int
    process_attested:bool
    dashboard_healthy:bool
    recorder_healthy:bool
    evidence_hold:bool
    observed_epoch:int
    capture_identity:str  # local verifier's stable recorder process identity
    recorder_source_sha:str
    scorer_sha:str

@dataclass(frozen=True)
class Staged:
    commit:str
    package_sha:str
    source_sha:str
    base_sha:str
    target_release_id:str
    previous_release_id:str

@dataclass(frozen=True)
class Attempt:
    commit:str
    package_sha:str
    source_sha:str
    base_sha:str
    target_release_id:str
    previous_release_id:str
    rc:int
    started_epoch:int
    capture_identity:str
    recorder_source_sha:str
    scorer_sha:str
    phase:str

PENDING=('reserved','activating','verifying','rollback_pending','recovery_required')
TERMINAL=('installed_verified','previous_dashboard_verified','interrupted_no_install')
PHASES=PENDING+TERMINAL

class Ledger:
    """Bounded local SQLite journal. Fixed filename, owner-only directory.

    A future updater must hold its shared exclusive lock across every lifecycle
    operation, including manual install, opt-out and dashboard rollback. Unique
    commit/source constraints additionally prevent double reserve after crashes.
    """
    def __init__(self,root):
        self.root=Path(root)
        s=self.root.lstat()
        if not stat.S_ISDIR(s.st_mode) or s.st_uid!=os.getuid() or s.st_mode&0o077:
            raise ValueError('unsafe ledger directory')
        self.path=self.root/'auto-dashboard-attempts.sqlite3'
        try:
            fd=os.open(self.path,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600)
        except FileExistsError: pass
        else: os.close(fd)
        self._check()
        with self._db() as c:
            c.execute('CREATE TABLE IF NOT EXISTS attempts (commit_id TEXT PRIMARY KEY, package_sha TEXT NOT NULL, source_sha TEXT NOT NULL UNIQUE, base_sha TEXT NOT NULL, target_id TEXT NOT NULL, previous_id TEXT NOT NULL, rc INTEGER NOT NULL, started INTEGER NOT NULL, capture_identity TEXT NOT NULL, recorder_source_sha TEXT NOT NULL, scorer_sha TEXT NOT NULL, phase TEXT NOT NULL)')
    def _check(self):
        s=self.path.lstat()
        if not stat.S_ISREG(s.st_mode) or s.st_uid!=os.getuid() or s.st_mode&0o077 or s.st_nlink!=1:
            raise ValueError('unsafe ledger file')
    @contextmanager
    def _db(self):
        self._check(); c=sqlite3.connect(self.path,timeout=3,isolation_level=None)
        try:
            c.execute('PRAGMA synchronous=FULL')
            c.execute('BEGIN IMMEDIATE')
            yield c
            c.execute('COMMIT')
        except BaseException:
            if c.in_transaction:c.execute('ROLLBACK')
            raise
        finally:c.close()
    @staticmethod
    def _row(row):
        a=Attempt(*row)
        if not has(COMMIT,a.commit) or not all(has(SHA,x) for x in (a.package_sha,a.source_sha,a.base_sha,a.target_release_id,a.previous_release_id,a.capture_identity,a.recorder_source_sha,a.scorer_sha)) or type(a.rc) is not int or a.rc<1 or type(a.started_epoch) is not int or a.started_epoch<1 or a.phase not in PHASES:raise ValueError('invalid ledger record')
        return a
    def rows(self):
        with self._db() as c:
            rows=c.execute('SELECT * FROM attempts LIMIT 10001').fetchall()
        if len(rows)>10000:raise ValueError('ledger bound')
        return tuple(self._row(r) for r in rows)
    def reserve(self,a):
        if a.phase!='reserved':raise ValueError('invalid initial phase')
        self._row(tuple(vars(a).values()))
        with self._db() as c:
            if c.execute("SELECT 1 FROM attempts WHERE phase IN ('reserved','activating','verifying','rollback_pending','recovery_required') LIMIT 1").fetchone():raise ValueError('unfinished attempt')
            c.execute('INSERT INTO attempts VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',tuple(vars(a).values()))
    def advance(self,a,phase):
        edges={'reserved':{'activating','interrupted_no_install','recovery_required'},'activating':{'verifying','previous_dashboard_verified','rollback_pending','recovery_required','installed_verified'},'verifying':{'installed_verified','previous_dashboard_verified','rollback_pending','recovery_required'},'rollback_pending':{'previous_dashboard_verified','recovery_required'},'recovery_required':{'previous_dashboard_verified'}}
        if phase not in edges.get(a.phase,()):raise ValueError('invalid phase transition')
        with self._db() as c:
            old=c.execute('SELECT * FROM attempts WHERE commit_id=?',(a.commit,)).fetchone()
            if old is None or self._row(old)!=a:raise ValueError('attempt identity changed')
            n=c.execute('UPDATE attempts SET phase=? WHERE commit_id=? AND source_sha=? AND phase=?',(phase,a.commit,a.source_sha,a.phase)).rowcount
            if n!=1:raise ValueError('attempt record changed')
        return replace(a,phase=phase)

def fresh(proof,now):
    return isinstance(proof,RuntimeProof) and type(proof.observed_epoch) is int and type(now) is int and 0<=now-proof.observed_epoch<=30 and all(has(SHA,x) for x in (proof.selected_source_sha,proof.running_source_sha,proof.capture_identity,proof.recorder_source_sha,proof.scorer_sha)) and type(proof.rc) is int and all(x is True for x in (proof.process_attested,proof.dashboard_healthy,proof.recorder_healthy,proof.evidence_hold))

def matches(p,source,rc,baseline,now):
    return fresh(p,now) and p.selected_source_sha==p.running_source_sha==source and p.rc==rc and (p.capture_identity,p.recorder_source_sha,p.scorer_sha)==(baseline.capture_identity,baseline.recorder_source_sha,baseline.scorer_sha)

def staged_matches(s,c):
    return isinstance(s,Staged) and (s.commit,s.package_sha,s.source_sha,s.base_sha)==(c.commit,c.package_sha,c.source_sha,c.base_sha) and has(SHA,s.target_release_id) and has(SHA,s.previous_release_id) and s.target_release_id!=s.previous_release_id

def evaluate_local(port,c,ledger,now):
    # The port is a trusted local implementation, not a remote-supplied callable.
    rows=ledger.rows()
    if any(a.phase in PENDING for a in rows):return Reason.SAFETY
    live=port.verified_live()
    live=replace(live,attempted_commits=frozenset(x.commit for x in rows),attempted_source_hashes=frozenset(x.source_sha for x in rows))
    return evaluate(port.verified_owner_grant(),c,live,now=now)

def outcome(status,reason=''):
    return {'status':status.value,'reason':reason}

def reconcile(port,ledger,a,now):
    """Recognize a verified prior/target runtime; never install again.

    An ambiguous or unrelated selection remains recovery_required. No blind
    rollback after a process crash: the trusted adapter must first reconcile
    actual dashboard selection and safe rollback authorization.
    """
    try:p=port.runtime_proof()
    except Exception:p=None
    if matches(p,a.base_sha,a.rc-1,a,now):
        state='interrupted_no_install' if a.phase=='reserved' else 'previous_dashboard_verified'
        ledger.advance(a,state)
        return outcome(Outcome.INTERRUPTED if state=='interrupted_no_install' else Outcome.RESTORED)
    if a.phase in ('activating','verifying') and matches(p,a.source_sha,a.rc,a,now):
        ledger.advance(a,'installed_verified');return outcome(Outcome.INSTALLED)
    if a.phase!='recovery_required':ledger.advance(a,'recovery_required')
    return outcome(Outcome.RECOVERY,'unresolved_prior_attempt')

def finish_or_restore(port,ledger,a,now,*,activation_succeeded):
    """Verify actual process. Roll back only the exact known target release.

    The adapter's rollback condition verifies selected local release identity,
    backup, capture and evidence protection; it may restore only a.previous_id
    while holding the same lock. It is never a general-purpose execution hook.
    """
    try:p=port.runtime_proof()
    except Exception:p=None
    t=now()
    if activation_succeeded is True and matches(p,a.source_sha,a.rc,a,t):
        ledger.advance(a,'installed_verified');return outcome(Outcome.INSTALLED)
    if matches(p,a.base_sha,a.rc-1,a,t):
        ledger.advance(a,'previous_dashboard_verified');return outcome(Outcome.RESTORED)
    try:
        # Must be an independently validated exact selected target and safe
        # rollback, not a value copied from the candidate or selected-version UI.
        safe=port.verified_exact_rollback_eligible(a) is True
    except Exception:safe=False
    if not safe:
        ledger.advance(a,'recovery_required');return outcome(Outcome.RECOVERY,'rollback_not_verified')
    a=ledger.advance(a,'rollback_pending')
    try:
        port.rollback_exact_dashboard(a)
        p=port.runtime_proof()
        if matches(p,a.base_sha,a.rc-1,a,now()):
            ledger.advance(a,'previous_dashboard_verified');return outcome(Outcome.RESTORED)
    except Exception:pass
    ledger.advance(a,'recovery_required');return outcome(Outcome.RECOVERY,'rollback_not_attested')

def run_once(port,ledger,clock=lambda:int(time.time())):
    """One transaction using only a locally trusted, fail-closed port.

    Port methods are internal contract placeholders. The real owner grant
    verifier, authenticated release/CI proof provider, common Mac lock, exact
    staging and local updater integration are not implemented here. The adapter
    must atomically recheck local grant and pinned staged identity before its
    existing dashboard-only activation transaction. No HTTP endpoint or token.
    """
    attempt_started=False
    try:
        with port.exclusive_local_update():
            pending=[x for x in ledger.rows() if x.phase in PENDING]
            if len(pending)>1:return outcome(Outcome.RECOVERY,'invalid_pending_ledger')
            if pending:return reconcile(port,ledger,pending[0],clock())
            grant=port.verified_owner_grant()
            if not isinstance(grant,LocalGrant) or grant.enabled is not True or grant.owner_record_verified is not True or grant.revoked is not False:return outcome(Outcome.BLOCKED,Reason.OPT_IN.value)
            c=port.verified_candidate()
            if c is None:return outcome(Outcome.NO_CANDIDATE)
            decision=evaluate_local(port,c,ledger,clock())
            if decision!=Reason.READY:return outcome(Outcome.BLOCKED,decision.value)
            p=port.runtime_proof()
            if not matches(p,c.base_sha,c.rc-1,p,clock()):return outcome(Outcome.BLOCKED,'baseline_not_attested')
            s=port.stage_exact_dashboard(c)
            if not staged_matches(s,c):return outcome(Outcome.BLOCKED,'staged_identity_mismatch')
            # A changed branch, expired grant, changed running version, busy
            # audit or invalid local backup cannot ride through staging.
            fresh_candidate=port.verified_candidate()
            if fresh_candidate!=c:return outcome(Outcome.BLOCKED,'candidate_changed')
            decision=evaluate_local(port,c,ledger,clock())
            if decision!=Reason.READY:return outcome(Outcome.BLOCKED,decision.value)
            if not matches(port.runtime_proof(),c.base_sha,c.rc-1,p,clock()) or port.verified_staged_identity(s) is not True:return outcome(Outcome.BLOCKED,'staged_or_runtime_changed')
            a=Attempt(s.commit,s.package_sha,s.source_sha,s.base_sha,s.target_release_id,s.previous_release_id,c.rc,clock(),p.capture_identity,p.recorder_source_sha,p.scorer_sha,'reserved')
            ledger.reserve(a)  # durable attempt before any activation
            attempt_started=True
            a=ledger.advance(a,'activating')
            try:
                # Exact built-in local adapter only, grant and stage rechecked
                # there under the same lock. No ability to call via MCP/HTTP.
                port.activate_exact_dashboard(a,s)
            except Exception:
                return finish_or_restore(port,ledger,a,clock,activation_succeeded=False)
            a=ledger.advance(a,'verifying')
            return finish_or_restore(port,ledger,a,clock,activation_succeeded=True)
    except Exception:
        # Ledger or gate uncertainty is never success and never a second try.
        return outcome(Outcome.RECOVERY if attempt_started else Outcome.BLOCKED,'local_verification_or_transaction_unavailable')
