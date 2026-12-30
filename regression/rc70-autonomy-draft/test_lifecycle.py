import pathlib,tempfile,unittest,os
from contextlib import contextmanager
from dataclasses import replace
from eligibility import Candidate,Live,LocalGrant,CHANNEL,SCOPE
from lifecycle import *

BASE='3'*64;TARGET='2'*64;COMMIT_ID='b'*40;PACKAGE='1'*64;OLD_ID='4'*64;NEW_ID='5'*64
NOW=1000
class Crash(BaseException):pass
class Fixture:
    def __init__(self):
        self.grant=LocalGrant(True,True,CHANNEL,SCOPE,False)
        self.c=Candidate(COMMIT_ID,PACKAGE,TARGET,BASE,CHANNEL,SCOPE,73,NOW+300,True,True,True,True,True,True)
        self.p=RuntimeProof(BASE,BASE,72,True,True,True,True,NOW,'6'*64,'7'*64,'8'*64)
        self.selected_id=OLD_ID;self.locked=False;self.audit_clear=True;self.backup=True;self.stage_calls=0;self.activate_calls=0;self.rollback_calls=0;self.fetches=0
        self.after_stage=lambda:None;self.activation='ok';self.rollback='ok';self.staged_verified=True;self.events=[]
    @contextmanager
    def exclusive_local_update(self):
        if self.locked:raise BlockingIOError
        self.locked=True
        try:yield
        finally:self.locked=False
    def verified_owner_grant(self):assert self.locked;return self.grant
    def verified_candidate(self):assert self.locked;self.fetches+=1;return self.c
    def verified_live(self):
        assert self.locked
        return Live(self.p.rc,self.p.selected_source_sha,self.p.running_source_sha,self.p.process_attested,self.p.recorder_healthy,self.p.evidence_hold,self.backup,self.locked,self.audit_clear,frozenset(),frozenset())
    def runtime_proof(self):assert self.locked;return self.p
    def stage_exact_dashboard(self,c):
        assert self.locked;self.stage_calls+=1
        s=Staged(c.commit,c.package_sha,c.source_sha,c.base_sha,NEW_ID,OLD_ID)
        self.after_stage()
        return s
    def verified_staged_identity(self,s):assert self.locked;return self.staged_verified
    def activate_exact_dashboard(self,a,s):
        assert self.locked and a.phase=='activating'
        # Fixture simulates trusted local adapter's grant and identity recheck.
        assert self.grant.enabled and self.grant.owner_record_verified and not self.grant.revoked
        assert (a.commit,a.source_sha,a.target_release_id)==(s.commit,s.source_sha,s.target_release_id)
        assert self.selected_id==a.previous_release_id
        self.activate_calls+=1;self.events.append(('activate',a.phase))
        if self.activation=='crash_before':raise Crash()
        if self.activation=='pre_fail':raise RuntimeError('simulated')
        self.selected_id=NEW_ID
        self.p=replace(self.p,selected_source_sha=TARGET,running_source_sha=TARGET,rc=73)
        if self.activation=='crash_after':raise Crash()
        if self.activation=='error_after_selection':raise RuntimeError('simulated')
        if self.activation=='unhealthy':self.p=replace(self.p,dashboard_healthy=False)
        if self.activation=='selected_only':self.p=replace(self.p,running_source_sha=BASE,rc=72)
        if self.activation=='uncertain':self.p=replace(self.p,running_source_sha='9'*64,dashboard_healthy=False);self.selected_id='9'*64
        if self.activation=='recorder_changed':self.p=replace(self.p,capture_identity='9'*64)
        if self.activation=='stale_attestation':self.p=replace(self.p,observed_epoch=NOW-31)
    def verified_exact_rollback_eligible(self,a):
        assert self.locked
        return self.selected_id==a.target_release_id and self.backup and self.p.evidence_hold and self.p.recorder_healthy and self.p.capture_identity==a.capture_identity and self.p.recorder_source_sha==a.recorder_source_sha and self.p.scorer_sha==a.scorer_sha
    def rollback_exact_dashboard(self,a):
        assert self.locked and a.phase=='rollback_pending' and self.selected_id==a.target_release_id
        self.rollback_calls+=1;self.events.append(('rollback',a.phase))
        if self.rollback=='error':raise RuntimeError('simulated')
        self.selected_id=OLD_ID;self.p=replace(self.p,selected_source_sha=BASE,running_source_sha=BASE,rc=72,dashboard_healthy=True,observed_epoch=NOW)
        if self.rollback=='no_attest':self.p=replace(self.p,process_attested=False)

class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=pathlib.Path(self.tmp.name);self.l=Ledger(self.root);self.f=Fixture()
    def run_it(self):return run_once(self.f,self.l,clock=lambda:NOW)
    def state(self):return self.l.rows()[0].phase
    def test_success_durable_reservation_before_activation(self):
        original=self.f.activate_exact_dashboard
        def check(a,s):
            self.assertEqual(self.state(),'activating')
            return original(a,s)
        self.f.activate_exact_dashboard=check
        self.assertEqual(self.run_it()['status'],Outcome.INSTALLED)
        self.assertEqual(self.state(),'installed_verified');self.assertEqual(self.f.activate_calls,1);self.assertEqual(self.f.rollback_calls,0)
        self.assertEqual(Ledger(self.root).rows()[0].source_sha,TARGET)
        self.assertEqual(self.run_it()['status'],Outcome.BLOCKED);self.assertEqual(self.f.activate_calls,1)
    def test_disabled_owner_grant_never_fetches_or_stages(self):
        self.f.grant=replace(self.f.grant,enabled=False)
        self.assertEqual(self.run_it()['reason'],'owner_opt_in_missing_or_invalid');self.assertEqual(self.f.fetches,0);self.assertEqual(self.f.stage_calls,0)
    def test_revocation_during_staging(self):
        self.f.after_stage=lambda:setattr(self.f,'grant',replace(self.f.grant,revoked=True))
        self.assertEqual(self.run_it()['reason'],'owner_opt_in_missing_or_invalid')
        self.assertEqual(self.f.activate_calls,0);self.assertEqual(self.l.rows(),())
    def test_candidate_changes_during_staging(self):
        self.f.after_stage=lambda:setattr(self.f,'c',replace(self.f.c,commit='a'*40))
        self.assertEqual(self.run_it()['reason'],'candidate_changed');self.assertEqual(self.f.activate_calls,0)
    def test_audit_starts_during_staging(self):
        self.f.after_stage=lambda:setattr(self.f,'audit_clear',False)
        self.assertEqual(self.run_it()['reason'],'local_safety_gate_not_verified');self.assertEqual(self.f.activate_calls,0)
    def test_mismatched_staged_identity(self):
        self.f.staged_verified=False
        self.assertEqual(self.run_it()['reason'],'staged_or_runtime_changed');self.assertEqual(self.f.activate_calls,0)
    def test_stale_or_selected_only_baseline(self):
        for p in (replace(self.f.p,observed_epoch=NOW-31),replace(self.f.p,running_source_sha='9'*64)):
            old=self.f.p;self.f.p=p
            self.assertEqual(self.run_it()['status'],Outcome.BLOCKED);self.assertEqual(self.f.activate_calls,0)
            self.f.p=old
    def test_failure_after_selection_restores(self):
        self.f.activation='error_after_selection'
        self.assertEqual(self.run_it()['status'],Outcome.RESTORED);self.assertEqual(self.f.rollback_calls,1);self.assertEqual(self.state(),'previous_dashboard_verified')
        self.assertEqual(self.run_it()['status'],Outcome.BLOCKED);self.assertEqual(self.f.activate_calls,1)
    def test_already_restored_after_failure_no_duplicate_rollback(self):
        self.f.activation='pre_fail'
        self.assertEqual(self.run_it()['status'],Outcome.RESTORED);self.assertEqual(self.f.rollback_calls,0)
    def test_bad_health_rollback(self):
        self.f.activation='unhealthy'
        self.assertEqual(self.run_it()['status'],Outcome.RESTORED);self.assertEqual(self.f.rollback_calls,1)
    def test_selected_version_not_running_source_rolls_back(self):
        self.f.activation='selected_only'
        self.assertEqual(self.run_it()['status'],Outcome.RESTORED);self.assertEqual(self.f.rollback_calls,1)
    def test_unrelated_selection_never_blind_rollback(self):
        self.f.activation='uncertain'
        self.assertEqual(self.run_it()['status'],Outcome.RECOVERY);self.assertEqual(self.f.rollback_calls,0)
        self.assertEqual(self.run_it()['status'],Outcome.RECOVERY);self.assertEqual(self.f.activate_calls,1)
    def test_recorder_identity_changes_block_rollback_and_success(self):
        self.f.activation='recorder_changed'
        self.assertEqual(self.run_it()['status'],Outcome.RECOVERY);self.assertEqual(self.f.rollback_calls,0)
    def test_stale_runtime_proof_not_success(self):
        self.f.activation='stale_attestation'
        self.assertEqual(self.run_it()['status'],Outcome.RESTORED);self.assertEqual(self.f.rollback_calls,1)
    def test_rollback_failure_blocks_every_later_attempt(self):
        self.f.activation='unhealthy';self.f.rollback='error'
        self.assertEqual(self.run_it()['status'],Outcome.RECOVERY);self.assertEqual(self.state(),'recovery_required')
        self.f.c=replace(self.f.c,commit='a'*40)
        self.assertEqual(self.run_it()['status'],Outcome.RECOVERY);self.assertEqual(self.f.activate_calls,1);self.assertEqual(self.f.rollback_calls,1)
    def test_rollback_without_attestation_not_success(self):
        self.f.activation='unhealthy';self.f.rollback='no_attest'
        self.assertEqual(self.run_it()['status'],Outcome.RECOVERY)
    def test_crash_before_effect_resolves_without_second_activation(self):
        self.f.activation='crash_before'
        with self.assertRaises(Crash):self.run_it()
        self.assertEqual(self.state(),'activating')
        self.l=Ledger(self.root)
        self.assertEqual(self.run_it()['status'],Outcome.RESTORED);self.assertEqual(self.f.activate_calls,1)
        self.assertEqual(self.run_it()['status'],Outcome.BLOCKED);self.assertEqual(self.f.activate_calls,1)
    def test_crash_after_effect_attests_without_reinstall(self):
        self.f.activation='crash_after'
        with self.assertRaises(Crash):self.run_it()
        self.l=Ledger(self.root)
        self.assertEqual(self.run_it()['status'],Outcome.INSTALLED);self.assertEqual(self.f.activate_calls,1)
    def test_unsafe_ledger_symlink(self):
        self.l.path.unlink();other=self.root/'untrusted';other.write_text('fake');self.l.path.symlink_to(other)
        with self.assertRaises(ValueError):Ledger(self.root)
    def test_unsafe_ledger_mode(self):
        self.l.path.chmod(0o644)
        with self.assertRaises(ValueError):Ledger(self.root)
    def test_duplicate_source_with_other_commit_rejected(self):
        self.run_it();a=self.l.rows()[0]
        with self.assertRaises(sqlite3.IntegrityError):self.l.reserve(replace(a,commit='a'*40,phase='reserved'))
    def test_attempt_identity_mutation_refuses_transition(self):
        self.f.activation='crash_before'
        with self.assertRaises(Crash):self.run_it()
        a=self.l.rows()[0]
        with self.l._db() as c:c.execute("UPDATE attempts SET target_id=? WHERE commit_id=?",('9'*64,a.commit))
        with self.assertRaisesRegex(ValueError,'attempt identity changed'):self.l.advance(a,'verifying')
    def test_no_lock_no_actions(self):
        self.f.locked=True
        self.assertEqual(self.run_it()['status'],Outcome.BLOCKED);self.assertEqual(self.f.activate_calls,0)
if __name__=='__main__':unittest.main()
