# RC70 maintenance-only source acceptance

The [integrated source bundle](../regression/gen2-rc70-integrated-audit-source.json) supersedes the earlier source-only RC70 draft. The [exact integrated package and retained regression workflow](https://github.com/TokyoWars/BarkMonitor/actions/runs/52650762930) passed both jobs, including real desktop/mobile browser navigation. [Canonical source integrity](https://github.com/TokyoWars/BarkMonitor/actions/runs/52650762517) passed. The source bundle records exact predecessor, successor and reversible package fingerprints. Existing updater tested-trailer validation, embedded worker and existing dependency fingerprints are preserved.

The corrected local observation is read-only and aggregate-only. It does not modify production scoring, capture, evidence, labels, hold/retention, or activate Gen2. No new connector installation or remote execution is part of this package.

After a permitted release, the existing trusted dashboard **Software updates** workflow stages and installs software, then **AI development → Gen2 evidence preflight → Authorize one fixed Gen2 audit** requires the existing trusted local confirmation exactly once. The connector is read-only; package selection is not process attestation. Report completion and live installation must be verified separately. The local approval remains an autonomy gap. No automatic audit retry, cutover or model promotion. Functional release freeze remains unchanged.

No live recorder or user data is included in this source acceptance.
