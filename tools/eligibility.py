"""Pure decision contract for an OWNER-OPT-IN dashboard updater, development only.
No I/O, installation, network, tokens, scheduler, remote entry point or privileged
operation. Every affirmative verification flag must be constructed by the future
trusted LOCAL verifier, never taken directly from a downloaded manifest or MCP.
This module cannot authorize an existing updater or establish publisher identity.
"""
from dataclasses import dataclass
from enum import Enum
import re

class Reason(str, Enum):
    READY = 'eligible_for_further_local_validation'
    OPT_IN = 'owner_opt_in_missing_or_invalid'
    SCOPE = 'release_scope_or_channel_not_allowed'
    IDENTITY = 'release_identity_not_verified'
    GATES = 'release_gates_not_verified'
    STALE = 'candidate_stale_or_invalid'
    BASE = 'baseline_or_runtime_mismatch'
    SAFETY = 'local_safety_gate_not_verified'
    ATTEMPTED = 'candidate_already_attempted'

SHA = re.compile(r'[0-9a-f]{64}\Z')
COMMIT = re.compile(r'[0-9a-f]{40}\Z')
CHANNEL = 'dashboard-releases'
SCOPE = 'dashboard-only'

def has(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None

def flag(*values):
    return all(x is True for x in values)

@dataclass(frozen=True)
class LocalGrant:
    # Placeholder evidence of a local, revocable authorization record validated
    # by the future owner-facing updater. Chat approval does not create it.
    enabled: bool
    owner_record_verified: bool
    channel: str
    scope: str
    revoked: bool

@dataclass(frozen=True)
class Candidate:
    commit: str
    package_sha: str
    source_sha: str
    base_sha: str
    channel: str
    scope: str
    rc: int
    not_after_epoch: int
    publisher_identity_verified: bool
    package_verified: bool
    exact_tests_verified: bool
    release_gate_verified: bool
    current_channel_head_verified: bool
    dependencies_unchanged: bool

@dataclass(frozen=True)
class Live:
    rc: int
    selected_source_sha: str
    running_source_sha: str
    runtime_attested: bool
    recorder_healthy: bool
    evidence_hold_verified: bool
    backup_verified: bool
    exclusive_update_lock_held: bool
    audit_clear: bool
    attempted_commits: frozenset
    attempted_source_hashes: frozenset


def evaluate(grant: LocalGrant, candidate: Candidate, live: Live, *, now: int) -> Reason:
    """Fail closed; READY is not execution authorization or an activation command.
    Full verification, transactional installer and independent runtime/rollback
    verification must still be integrated and tested on the supported Mac updater.
    """
    if not flag(grant.enabled, grant.owner_record_verified) or grant.revoked is not False:
        return Reason.OPT_IN
    if (grant.channel, grant.scope, candidate.channel, candidate.scope) != (CHANNEL,SCOPE,CHANNEL,SCOPE):
        return Reason.SCOPE
    if not has(COMMIT,candidate.commit) or not all(has(SHA,x) for x in (candidate.package_sha,candidate.source_sha,candidate.base_sha)) or not flag(candidate.publisher_identity_verified,candidate.package_verified):
        return Reason.IDENTITY
    if not flag(candidate.exact_tests_verified,candidate.release_gate_verified,candidate.current_channel_head_verified,candidate.dependencies_unchanged):
        return Reason.GATES
    if type(now) is not int or type(candidate.not_after_epoch) is not int or not 0 < candidate.not_after_epoch-now <= 1800 or type(candidate.rc) is not int or type(live.rc) is not int:
        return Reason.STALE
    if candidate.rc!=live.rc+1 or candidate.base_sha!=live.selected_source_sha or candidate.base_sha!=live.running_source_sha or candidate.source_sha==candidate.base_sha or not flag(live.runtime_attested):
        return Reason.BASE
    if not flag(live.recorder_healthy,live.evidence_hold_verified,live.backup_verified,live.exclusive_update_lock_held,live.audit_clear):
        return Reason.SAFETY
    if type(live.attempted_commits) is not frozenset or type(live.attempted_source_hashes) is not frozenset or not all(has(COMMIT,x) for x in live.attempted_commits) or not all(has(SHA,x) for x in live.attempted_source_hashes):
        return Reason.SAFETY
    if candidate.commit in live.attempted_commits or candidate.source_sha in live.attempted_source_hashes:
        return Reason.ATTEMPTED
    return Reason.READY
