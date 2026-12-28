# BarkMonitor canonical development history

**Read this file before any development work or scheduled task.** The canonical code, tests, release records, exact recovery and research are stored here, not in chat messages or user ZIP attachments.

<!-- CURRENT-STATE:BEGIN -->
## Current status — verified snapshot, 2026-12-28 (Central)

- **Dashboard:** RC67, published manifest commit `e63766593830cfab2fda1f1a1dbf192542c37411`. Mac runtime verification pending; replay finished 2026-12-28 08:55:35 Central.
- **Replay:** 15,199/15,199 scored; 0 failures, 0 warnings.
- **Active ordinance scorer:** RC47 / decide07, provisional; 28 target and 2 other-dog reference groups.
- **Acoustic learning:** 10,100/10,100 eligible unique recordings; 4,875 independent/proximity holds and 224 historical holds. unsupervised acoustic feature model; not activated.
- **Research:** Research prototype 67 — actual RC66 schema/feature adapter implemented, 17 source-bound synthetic checks passed in CI; real private row reconciliation, weak-bag fit bridge and prospective validation pending.
- **Production release:** FROZEN — [mandatory gate](history/NEXT-PRODUCTION-RELEASE-GATE.md) takes precedence.

Open issues: CRITICAL: confirmed RC62–RC66 mutable protection-span closure; visible ordinance totals and fit54 membership untrusted until corrected private replay/audit (capture intact); Complete actual row-level human-label reconciliation; one exact-marker scope discrepancy, quick O recheck scope, two missing import batches and four long-recording traces; RC67 maintenance code tested/published; user reports RC67 running, remote staged/selected SHA verified. Independent process verification, fixed local audit and aggregate diagnostic result remain unverified; Research 67 feature preparation/model fit remain blocked.; Weak-bag/generic B bridge and streaming group moments before real fit; standalone AI without Apple/YAMNet normal production dependencies; Audit direct vs connected holds, preserve historical cohorts; real prospective identity/environment/duration and capture safety; Verify corrected live graph and incident contributor conservation; Autonomy gap: eliminate avoidable user intervention where approved/supported; verify exact navigation and disclose unavoidable local approval before future releases (permanent mandatory gate section 6)..

Snapshot source: [current-state.json](history/current-state.json). Verify live before reporting newer facts.
<!-- CURRENT-STATE:END -->

RC67 is maintenance-only; the replay and learning numbers above are the last verified RC66 replay, not new RC67 results. Golan reported RC67 running and remote package selection matches the tested hash; actual audit/readback still pending.

## Dataset reconciliation

[December 28 aggregate audit and outstanding row-level gates](history/DATASET-RECONCILIATION-2026-12-28.md). The recording totals balance, but human-label reconciliation remains incomplete. [Approved maintenance-only exception and source findings](history/REMOTE-AUDIT-MAINTENANCE.md): fixed read-only aggregate audit only; no AI or functional release permitted.


## Permanent engineering principles — never forget

Golan requires autonomous routine operations with minimal manual intervention. Prefer the existing tested GitHub-to-Mac delivery and supported fixed remote maintenance/readback; exhaust practical alternatives before asking for local GUI action, Terminal, uploads, or downloads. Never bypass applicable security/approval boundaries. Explicitly disclose and test any unavoidable local step, with the exact visible UI labels, before publication; track autonomy gaps until resolved. See [mandatory autonomy and user-workflow gate](history/NEXT-PRODUCTION-RELEASE-GATE.md#6-permanent-engineering-requirement--autonomy-and-minimal-user-intervention-golan-december-28-2026). This is a standing requirement for every future task, not only RC67.

## Start here for every task

1. Read the [branch register](history/BRANCH-REGISTER.md), [mandatory next-production-release gate](history/NEXT-PRODUCTION-RELEASE-GATE.md), [general release contract](BarkMonitor-Release-Gates.md), [release history](history/RELEASE-HISTORY.md) and [machine-readable source index](history/release-index.json).
2. Verify the live [production manifest](https://github.com/TokyoWars/BarkMonitor/blob/dashboard-releases/releases/dashboard-release.json) and actual Mac runtime/replay independently. This document describes a dated snapshot, not a guarantee of current deployment. A dashboard release is not an AI model version.
3. Reconstruct the exact published dashboard using the matching version in the source index. Use `python tools/reconstruct_dashboard.py --output reconstructed/dashboard.py` to reconstruct the latest indexed published release; use `--version` to select a historical version. Use `--verify-all` on a full Git checkout (not shallow) to reconstruct and verify every indexed SHA-256. Source-only fixture and successor deltas are in `regression/`; earlier exact releases also recover from Git blobs and historical manifests.
4. Use the source-only GitHub Actions regression environment and `regression/bundle.part*` fixture. Existing workflows document pinned dependencies, reconstruction, regressions and browser tests. No external downloads of project source or user ZIP attachments are necessary.
5. Update the source index and current status, with the [release record](history/RELEASE-RECORD-TEMPLATE.md), verified CI and explicit open discrepancies. Historical records describe their status at the time; do not interpret them as current claims. No production publication while the mandatory gate is open, except the specifically authorized tested diagnostics-only maintenance successor.
6. Keep audio/evidence, user listening history, credentials, and individually protected model predictions private to the Mac. Source-only repository history is not an evidence backup.

Source coverage: **60 exact reconstructible source records** (59 published manifest revisions, one initial unpublished RC65 research draft). RC7–RC43 and RC47–RC67 are recoverable, including both published RC39 revisions and both RC65 source revisions. Four early production manifests (RC3–RC6) are cataloged but their original exact base/source was not recovered from reachable Git history; RC1/RC2 publication is not established. These are explicit historical gaps, not a blocker for reconstructing the current release. See [full production manifest lineage](history/production-manifest-history.json), [exact index](history/release-index.json) and [branch audit](history/BRANCH-REGISTER.md). Never request a ZIP for recoverable code. The [continuity workflow](.github/workflows/history-integrity.yml) checks every published manifest, all recoverable source hashes, the current-state snapshot, production release, and rendered documentation. No model promotion or release is authorized by source recovery.
