# Gen2 existing Mac update path — investigation and fixed preflight draft

The recovered updater source (SHA-256
`3e62f20b9adea80925238de1566d211cd5af431f802cf8b4d5b65cd0b5c7410e`)
fetches the private GitHub `dashboard-releases` branch and reconstructs one
dashboard payload. It stages a ZIP with a dashboard manifest and dashboard.py;
activation requires its local approval flow and restarts the dashboard, not
the recorder. Current installed-updater source and its live credentials have
not been independently attested by this note. A selected version is not proof
of loaded process bytes.

The RC72 dashboard has fixed, locally authorized maintenance actions and the
diagnostics connector returns bounded aggregate status. The completed one-time
Gen2 integrity audit must not be re-executed. The existing connector does not
provide arbitrary shell, file installation, or a remote runner. The user's
noninteractive Git operation in SSH could not obtain a GitHub username; the
GUI updater may have a different credential environment, which is unverified.

`tools/gen2_fixed_shadow_preflight.py` is a source-only draft of one additional
bounded action. It calls the existing fixed macOS process/disk witness, creates
the separately named four-log v2 private checkpoint, rechecks it, and calls the
witness again. It never reruns the completed integrity audit, accepts a command
or user path, exposes individual observations, or changes capture/scoring. It
requires an isolated reader limited to at most 8 MiB per log. A failure after
checkpoint creation leaves it in place and must not be silently retried.

This draft **does not implement authorization, a lock, a dashboard button,
connector readback, a scheduler, installation, or automatic execution**. It is
not connected to the Mac. Before any deployment, integrate a fixed action with
the existing trusted local approval and shared update/audit lock, prove exact
source and rollback, test the actual GitHub updater credential context, and
verify aggregate readback. Do not publish a dashboard-first or production
release outside the existing gate. The action's separate witness observations
do not prove they share the checkpoint's process identity, loaded bytes, an
externally anchored boundary, a complete inventory, or a correct clock. All
of those remain unverified. This fixed preflight is not model training or Gen2
production activation.


## Subsequent source-only integration

The fixed draft now uses the later private process/checkpoint binding and exact recorder-prefix metadata preflight. It compares the private reported identity across discrete OS observations and checkpoint inputs, and returns aggregate counts only; it still does not attest loaded process bytes, UTC, an external anchor, complete inventory, or training membership. The earlier statement that the draft lacks any identity comparison is superseded by this narrower source-only check. No actual Mac execution or installation has occurred.

A source-only fixed-job adapter accepts only a host-held authorization sentinel, holds the existing AI job lock, checks the supplied protection guard, runs the fixed worker, and writes a closed-schema aggregate status. Existing/malformed prior status blocks retry. The host must still implement trusted origin/token checks, a user-visible local consent route, safe embedded module loading, actual connector readback and provisioning, and the tested updater/rollback path. The adapter alone is not an authorization boundary or remote endpoint. A local source-bound contract test exercised the exact RC72 lock, atomic JSON writer and safe reader against exact-recorder-writer fixture logs; OS process observations and health guard were simulated. No production action was performed.
