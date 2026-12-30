# Owner-mode UI integration candidate (source-only)

No installed service, production publication, owner grant, local trust enrollment,
signer enrollment or authorization change was made. This fixture is not
a complete automatic deployment implementation.

- Pinned input: archived updater seed SHA-256
  `3e62f20b9adea80925238de1566d211cd5af431f802cf8b4d5b65cd0b5c7410e`
  from the existing GitHub updater seed. This is not installed-source proof.
- `owner_ui_compose.py` composes above the prior exact raw-fetch adapter and
  preserves the original manual stage/activate body, existing loopback GET and
  Host/Origin/forwarding policy, old process CSRF token, HTTP security headers,
  Git credential helper and all functions. Two fixed owner-setting form routes
  are dormant (`OWNER_MODE=None`) by default and return 403.
- `owner_ui.py` requires a separate independently trusted **local OS-owner
  authentication** check, not just loopback or a browser token, and a readiness
  verifier that returns literal True. Neither is implemented or provisioned
  here. No route or manifest can supply these bindings, keys, arbitrary code,
  commands or readiness claims. GET does not create or write grant/lock files.
- Requests require the original local guard plus exact Host, exact Origin,
  existing process CSRF token, same-origin request metadata if present,
  bounded unique Content-Length and strict form content type, no transfer
  encoding, known fields and a five-minute single-use challenge. A newer
  page invalidates older challenges. Opt-in requires explicit confirmation
  and the typed fingerprint of the preprovisioned publisher pin. Revocation
  works without a ready installer, but cannot claim success while a transaction
  owns the shared update lock. An unverified state is never described as a
  successful operation. Form status records only enrollment, not actual
  unattended operation.
- The original exact Handler.local method is extracted from the source seed
  for fixture requests; updater import, startup, network and actual dashboard
  execution are never invoked. Existing grant and lock helpers are exercised
  using isolated temporary directories and ephemeral test keys. 33 tests pass
  locally, including wrong/duplicate/malformed metadata, wrong pin, pin change,
  stale/replayed/expired challenges, missing owner/readiness proof, lock busy,
  fail-closed revoke and AST preservation of existing manual logic. This does
  not prove production/browser integration, signer distribution, independent
  actual loaded-process proof, recorder/hold health, rollback, or the locally
  owner-authorized automatic updater.
- Run from regression/rc70-autonomy-draft with
  `BARKMONITOR_UPDATER_SEED=/path/to/exact/seed.py python -m unittest -v test_owner_ui.py`.
  Verify all retained tests and CI on the latest source-only branch.

Before any local integration: implement real local owner-authentication and
readiness verifier, complete actual guarded activation and rollback adapters,
bind trust to the installed exact updater and signed immutable release proof,
verify all lifecycle and release gates in full harmless fixture and real browser,
and retain locally owner-authorized opt-in and opt-out. No local install or
automatic execution can be claimed from this source.
