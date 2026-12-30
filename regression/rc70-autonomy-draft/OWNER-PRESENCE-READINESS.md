# Native owner-presence/readiness binding — source-only

## Scope

No production deployment, Mac installation, native authorization request, local
owner grant, trust pin, local security setting, approval or permission was
created or changed. Existing loopback updater and manual approvals are untouched.
This is an additional **inert** callback binding candidate against the existing
`owner_ui.OwnerMode`, not an operational browser login or updater.

The exact existing loopback Host/Origin and CSRF gate protects browser requests
but cannot identify the OS owner. Any process permitted to open local TCP can
connect. No TCP-local or chat approval is elevated to persistent unattended
mode consent.

## Proposed owner-initiated native flow

1. The Mac owner deliberately opens a future locally installed, authenticated
   native BarkMonitor owner settings application. No web route, scheduled task,
   downloaded release, dashboard or connector can launch a system prompt.
2. The trusted **local native application/bridge** must create a private one-use
   challenge through `PresenceBinding.begin_native` only from its authenticated
   local process channel, not a browser handler. Its private channel must prove
   the expected native peer and signed immutable helper/source identities
   independently of claims in the helper response. As one possible implementation,
   a locally authorized application can launch the fixed signed native helper,
   validate its exact immutable executable identity and read a private inherited
   pipe; a narrowly scoped authenticated XPC channel would also require peer code
   identity verification using OS audit token/code-signing APIs. Neither bridge
   exists yet. Never trust a JSON blob or process path alone.
3. `OwnerPresence.swift` is an **uncompiled source prototype** for the fixed
   native helper. It checks real/effective and active console UID, takes one
   bounded ASCII challenge through standard input, requests fresh `LAContext`
   device-owner authentication using a fixed reason and no reuse, checks the
   console again, and emits bounded proof data via its private output pipe.
   It has no command/network/install/settings APIs. An arbitrary stdout string
   or helper run alone is not a trusted observation. Darwin compile, signing,
   code identity, authenticated IPC and actual OS prompt behavior are unverified.
4. The local trusted channel verifier constructs a fresh `NativeProof` only
   after the independently verified native code identity, active OS owner,
   challenge and actual successful interactive OS authentication match.
   `complete_native` consumes the one-use pending challenge, rejects stale,
   mismatched or missing facts, then returns a short-lived high-entropy session
   secret **only** to the verified private native channel. A future nonpersistent
   isolated native webview should install it as an HttpOnly host-only session
   cookie for the *exact existing updater origin*, restrict navigation and
   network requests to that exact origin, prohibit cross-origin subresources
   and custom script injection, not share the cookie jar with other browser
   contexts, and clear it and explicitly close the native binding on exit.
   Never put this secret in a URL, browser history, HTML form body, log,
   downloaded file, shared persistent browser profile or diagnostic.
   Cookie port-scope is not browser isolation; those native webview guarantees
   are mandatory and unimplemented.
5. The existing `OwnerMode` uses the new `check_owner` callback at page
   rendering and repeated mutation admission under lock. It rejects ordinary
   loopback sessions without the secret, duplicate cookies, wrong origin and
   stale or changed active console identity. The existing explicit confirmation,
   separate publisher fingerprint entry, single-use challenge, exact form
   checks and persistent shared lock/owner-grant readback remain required.
   Native authentication alone never enables unattended installation.

## Readiness binding

`ReadinessBinding` reads the actual secure local publisher pin and root,
requires a fresh (<=30 seconds), typed local observation matching the
independently pinned exact installed updater, helper and publisher identities,
and rechecks pin and root after the observation. Mandatory readiness facts:
durable lifecycle, authenticated signer and exact CI/release-gate receipt,
strict installer scope, independent running-process attestation and rollback,
actual shared-lock integration, verified local opt-out, recorder and evidence
hold, and mandatory release freeze. Each must be literal verified True.
A browser submission, manifest flag, source test or untrusted JSON object
cannot provide this observation. The real trusted local observation generator
is absent; **default is not ready**. No candidate-triggered permission granted.
Revocation remains permitted with valid native owner presence despite a false
readiness result, subject to the existing shared update lock.

The binder cannot establish trust merely because a Python `NativeProof` or
`LocalDeploymentProof` is supplied by a caller. They are typed contracts that
must come exclusively from trusted local verifiers. Source-only tests use
explicitly fake fixture channels and evidence, so no live proof is inferred.

## Exact tests

28 isolated Python 3.12.16 tests passed locally:
`PYTHONPATH=../late-auto python -m unittest -v test_owner_presence.py` from
`now-auto`; on the branch place the new files beside existing `owner_ui.py`
and run `python -B -m unittest -v test_owner_presence`. Tests cover absent,
forged, replayed, expired/mismatched native session/proof, console changes,
loopback versus owner authentication, malformed cookies, all readiness gates,
stale and identity-mismatched readiness, bad/replaced local pin, exact existing
owner-mode callback grant/revoke (isolated fixture only), and incomplete binding.

Before integration must implement and independently verify the actual private
channel/OS code identity, native helper build/signing, ephemeral webview/secret
transport, local owner settings application, real installed proof observers,
authenticated publisher infrastructure and exact end-to-end lifecycle/rollback
on the Mac via supported local owner opt-in. No functional release, new remote
action, per-release authorization bypass, Gen2 activation or audit repeat.
