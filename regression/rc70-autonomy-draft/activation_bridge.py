"""Source-only dashboard selection and rollback adapter.

Uses the archived updater's real release manager operations and dashboard-only
stop/start controls, not its unverified version-string success check. The
outer lifecycle owns the update lock and durable attempt ledger. Its trusted
local runtime/capture/grant verifiers must be supplied by the actual
installation; no downloaded predicates or arbitrary remote execution.
"""
from lifecycle import Attempt,Staged,matches
from pinned_package import sha
from eligibility import SHA,has
from local_trust import read_grant

class ActivationBridge:
    def __init__(self,release,controls,lock,backup,*,clock,runtime_proof,capture_protected):
        self.release=release;self.controls=controls;self.lock=lock;self.backup=backup
        self.clock=clock;self.runtime_proof=runtime_proof;self.capture_protected=capture_protected
    def _release(self,ident,source,rc):
        if not has(SHA,ident) or not has(SHA,source):raise ValueError('unverified local identity')
        with self.release.db() as db:r=self.release.verified(db,ident)
        m=r['manifest']
        if m.get('sha256')!=source or m.get('version')!=f'2.2.0-rc{rc}' or m.get('component')!='dashboard':
            raise ValueError('incorrect local release manifest')
        if sha(self.release.regular(self.release.payload_path(ident)))!=source:raise ValueError('local payload changed')
        return m
    def _both(self,a,selected):
        if not isinstance(a,Attempt) or a.target_release_id==a.previous_release_id:raise ValueError('invalid attempt')
        status=self.release.status()
        if status['selected_for_next_start']!=selected:raise ValueError('release selected externally')
        self._release(a.previous_release_id,a.base_sha,a.rc-1)
        self._release(a.target_release_id,a.source_sha,a.rc)
        self.release.verify_backup(self.backup)
        self.release.m.check_protection(self.release.m.ROOT)
        if self.capture_protected(a) is not True:raise ValueError('recorder/evidence continuity not verified')
        self.lock.assert_held()
        return status
    def activate(self,a,s):
        # The lifecycle reserved this exact attempt before calling the bridge.
        if not isinstance(s,Staged) or (s.commit,s.package_sha,s.source_sha,s.base_sha,s.target_release_id,s.previous_release_id)!=(a.commit,a.package_sha,a.source_sha,a.base_sha,a.target_release_id,a.previous_release_id):
            raise ValueError('attempt/stage mismatch')
        self.lock.assert_update()
        stopped=False
        try:
            with self.lock.training_phase():
                self._both(a,a.previous_release_id)
                read_grant(self.lock.grant_root)  # no absent/revoked local grant
                if not matches(self.runtime_proof(),a.base_sha,a.rc-1,a,self.clock()):
                    raise ValueError('running predecessor not independently verified')
                self.lock.assert_held()
                req=self.release.propose('activate',a.target_release_id)
                # Recheck owner grant immediately before the critical action.
                read_grant(self.lock.grant_root)
                stopped=True;self.controls.stop()
                self.release.decide(req['id'],req['digest'],True,self.backup)
                if self.release.status()['selected_for_next_start']!=a.target_release_id:
                    raise ValueError('exact target not selected')
            # The new dashboard's startup probe uses the same training lock.
            self.lock.assert_before_start()
            self.controls.start()
            # The outer lifecycle, NOT this function or selection status,
            # independently proves the actual running source and recorder.
        except Exception:
            # Don't leave the unchanged predecessor stopped when a selection
            # fails. Only restart if its exact selected identity is known;
            # if target was selected the lifecycle owns rollback.
            if stopped:
                try:
                    with self.lock.training_phase():
                        self._both(a,a.previous_release_id)
                    self.lock.assert_before_start();self.controls.start()
                except Exception:pass
            raise
    def rollback_eligible(self,a):
        try:
            self.lock.assert_update()
            with self.lock.training_phase():
                st=self._both(a,a.target_release_id)
                return st.get('previous')==a.previous_release_id
        except Exception:return False
    def rollback(self,a):
        self.lock.assert_update()
        with self.lock.training_phase():
            st=self._both(a,a.target_release_id)
            if st.get('previous')!=a.previous_release_id:raise ValueError('rollback predecessor changed')
            req=self.release.propose('rollback')
            self.controls.stop()
            self.release.decide(req['id'],req['digest'],True)
            if self.release.status()['selected_for_next_start']!=a.previous_release_id:
                raise ValueError('exact predecessor not selected')
        self.lock.assert_before_start();self.controls.start()
