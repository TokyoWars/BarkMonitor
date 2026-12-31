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
