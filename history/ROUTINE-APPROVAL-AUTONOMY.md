# Routine maintenance autonomy — requested by Golan

## Verified blocker
RC68 is staged and selected with verified package integrity, but the authorized dashboard diagnostics explicitly do not prove the running dashboard process and require local approval/manual stop-start for release selection. The Gen2 readback key is still absent; this is not evidence of a completed audit. Existing execution safeguards cannot be disabled or bypassed by releasing dashboard code. Recorder status is healthy and evidence hold is unchanged. No new production release or deployment is asserted.

## Required behavior for a future narrowly scoped technical successor
- Routine read-only status, health, audit progress and anonymized aggregate report retrieval must require no per-release or per-read interaction. Make status observable while an audit runs, fails, or has no report, not only after a successful connector reload.
- Investigate a supported, locally owner-enrolled, narrowly scoped policy for fixed read-only maintenance tasks, if the existing authorization architecture supports it. Policy must be explicit, revocable, scope-bound and persistent across routine releases; installing or using a release must not silently broaden it. No automatic execution of operations that currently require mandatory local authorization unless a supported policy explicitly provides that authorization.
- Keep evidence, recording, retention, model activation, scorer and cutoff changes outside routine maintenance scope. Preserve the installed trusted updater, integrity verification, rollback and applicable local approval boundaries. No general remote command capability.
- Gate any new maintenance candidate on full navigation tests, role and authorization tests (including untrusted origin and revoked policy), missing/running/failed/completed aggregate states, exact source/hash verification, recorder continuity, and actual running process/readback verification. A synthetic test or staged package alone is not deployment proof.

## Release decision
No publish/install while a candidate would merely remove mandatory local approval or while these checks cannot be verified. The requested outcome is zero avoidable approvals, not weakened authorization. Keep the five-hour development task and mandatory Gen2/production gates unchanged.
