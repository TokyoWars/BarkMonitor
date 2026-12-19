# BarkMonitor dashboard 2.2.0-rc16

## Changes

- Adds AI Suggested Target Dog as a separate, default review queue. Existing
  balanced, priority, disagreement, audit and independent review modes remain.
- Rank eligible strong v0.5 windows from verified, same-run recordings; space
  suggestions by 30 seconds and do not include reserved audit recordings.
  The short excerpt is derived from verified original PCM; the full original is
  still available on demand. No source recordings are changed.
- Yes means target recognized within the suggested excerpt; No and Unsure
  remain unclassified for whole-recording purposes. Optional rejection reasons
  are stored separately. Suggested offsets are explicitly model-selected,
  not manually marked bark events. Review responses are idempotent and advance
  only after successful persistence.
- Keep this model-selected development cohort out of primary frozen evaluation.
  No automatic retraining, activation, suppression or identity claims.
- Routine settings and RF18 shadow-rebuild proposals can now be approved on
  the already configured trusted LAN listener, from the directly connected
  192.168.1.0/24 network, using its configured Host, same-origin and existing
  management-token and request-integrity gates. Forwarding headers are rejected.
  Full stopped-data backup is still a local/offline workflow. Loopback remains
  available internally. Do not expose the trusted LAN listener to untrusted
  clients or port-forward it to the Internet.
- Dashboard-only update. Apple and BarkPrint capture engines and files are unchanged.

## Verification

From this source directory:
```sh
python -m py_compile dashboard.py
python -m unittest -v test_rc16_suggested test_rc16_lan
node test_rc16_mobile.js
```

The LAN test requires the exact pinned management_web.py from the installed
application (set BARKMONITOR_APP to that directory). It uses mock requests
and mock execution, never changes live settings. The mobile test runs the
actual card rendering function against a synthetic DOM; real-device playback,
routing, and all review modes must be smoke-tested after user-approved install.
RC16 uses a content-verified delta over the exact RC15 dashboard. The existing
updater reconstructed RC16 byte-for-byte in testing.

## Planned safe retirement of v0.4 (not implemented or enabled by RC16)

A shared audio ingest, clock tracking, buffer and storage pipeline currently
lives inside the v0.4 service; shadow v0.5 is coupled to it. Removing that service
now would also remove v0.5's input. Preserve Apple recording unchanged.

1. Extract reusable capture, timestamp, rolling PCM, writer, audit and heartbeat
   functions. Make v0.5 independent of v0.4 inference; retain compatible
   historical schemas, source identity limitations, audio hashes and original
   bytes, budget/reserve constraints, and diagnostic counters. No evidence
   deletion or suppression. Build against frozen candidate and reference hashes.
2. Replay verified originals and simulated missing callbacks, queue overload,
   timestamp jumps, disk pressure, restart, shutdown and partial writes. Verify
   complete accounting, closure, original checksums, and independently scheduled
   audits, not only model-triggered audio.
3. Stage the next release with an explicit LAN approval, verified dependency
   preflight, preserved prior wrapper and automatic failure rollback. Keep
   v0.4 inference operating as a comparison during the controlled verification
   phase; one BarkPrint input stream, no Apple changes. Verify packet freshness,
   sequence continuity, drops, errors and archive availability. Do not call
   self-reported health proof of independent identity or recall.
4. Establish a separately reviewed, independent validation including
   target, non-target, and other-dog examples where available. Review
   exclusive strong windows as development leads, not independent evidence of
   recall. Agree on cutover gates before switching.
5. Only after operator-approved validation, disable v0.4 inference while
   leaving shared capture, independent audits and v0.5 running. Preserve
   rollback and prior results. Check fresh heartbeat, capture and recording
   integrity immediately after and over an observation period. Keep Apple as
   the unchanged independent recording engine. Suppression remains disabled.
