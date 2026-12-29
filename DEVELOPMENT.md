# BarkMonitor canonical development history

**Read this file before any development work or scheduled task.** The canonical code, tests, release records, exact recovery and research are stored here, not in chat messages or user ZIP attachments.

<!-- CURRENT-STATE:BEGIN -->
## Current status — verified snapshot, 2026-12-28 (Central)

- **Dashboard:** RC68, published manifest commit `1242159fc1599c17f7623ace56c97f90e7eee1e3`. Mac runtime verification pending; last recorded replay date 2026-12-28 Central.
- **Replay:** 15,199/15,199 scored; 0 failures, 0 warnings.
- **Active ordinance scorer:** RC47 / decide07, provisional; 28 target and 2 other-dog reference groups.
- **Acoustic learning:** 10,100/10,100 eligible unique recordings; 4,875 independent/proximity holds and 224 historical holds. unsupervised acoustic feature model; not activated.
- **Research:** Research prototype 67 — RC68 maintenance candidate published; local audit, Gen2 certification and standalone model evaluation pending..
- **Production release:** FROZEN — [mandatory gate](history/NEXT-PRODUCTION-RELEASE-GATE.md) takes precedence.

Open issues: CRITICAL: confirmed RC62–RC66 mutable protection-span closure; RC67 metadata audit found 2317 extra component bridge holds; visible ordinance totals and prior fit54 membership untrusted until corrected private replay/audit (capture intact); Historical scope reconciliation: 32 previously checksum-verified import decisions (20+12), three verified sample-labelled long originals/60 windows and historically one whole-only long original explain counts; current batch access/overlap and exact fourth unmatched record checksum still unverified; keep explicit exclusions; RC67 maintenance audit and aggregate readback verified; exact independently retrieved running process fingerprint still pending; no fit or new model activation; Weak-bag/generic B bridge and streaming group moments before real fit; standalone AI without Apple/YAMNet normal production dependencies; Corrected component-hold closure metadata reconciled; preserve historical cohorts and verify actual audio/features, training membership, prospective identity/environment/duration and capture safety; Verify corrected live graph and incident contributor conservation; Autonomy gap: eliminate avoidable user intervention where approved/supported; verify exact navigation and disclose unavoidable local approval before future releases (permanent mandatory gate section 6)..

Snapshot source: [current-state.json](history/current-state.json); release pointer: [publication-state.json](history/publication-state.json). Verify live before reporting newer facts.
<!-- CURRENT-STATE:END -->

RC68 is a tested maintenance-only release, not installed or run as of this publication. [Acceptance and unavoidable local approval workflow](history/RC68-ACCEPTANCE-2026-12-28.md). RC67 was maintenance-only; the replay and learning numbers above are the last verified RC66 replay, not new RC67 results. Golan reported RC67 running; remote package selection matches the tested hash and the actual RC67 maintenance audit/readback completed. [Exact verified aggregate report](history/rc67-reconciliation-2026-12-28.json). No feature/membership or process-file checksum claim. A later archive job was reported complete (15,493/15,493; 0 failures/warnings, 15,199 cached); its protection partition remains uncorrected and its process-file fingerprint unverified. See [Gen2 cycle checkpoint](history/GENERATION-2-COLLECTOR-2026-12-28.md).

## Dataset reconciliation

[Historical discrepancy follow-up](history/HISTORICAL-DISCREPANCY-FOLLOWUP-2026-12-28.md) reconciles the two prior export counts, three sample-labelled versus four historical long originals, marker duplicates and short-review scope. Current archive accessibility and exact unmatched legacy checksum remain open; supplemental diagnostic source only.

[December 28 aggregate audit and outstanding row-level gates](history/DATASET-RECONCILIATION-2026-12-28.md). The recording totals balance, but human-label reconciliation remains incomplete. [Approved maintenance-only exception and source findings](history/REMOTE-AUDIT-MAINTENANCE.md): fixed read-only aggregate audit only; no AI or functional release permitted.


## Generation 2

[Golan-approved Generation 2 architecture and staged implementation](history/GENERATION-2-ARCHITECTURE.md): logical historical archive with retained human learning, future operational epoch, cross-generation protection and interval conservation. Source-only partition prototype and synthetic regression tests; no cutoff, deletion, training, or production changes. Golan approved Gen2 as default view with Gen1 and all history preserved. [Read-only preflight and blockers](history/GENERATION-2-PREFLIGHT-2026-12-28.md): all 28 log sessions structurally balanced, latest session 18/18 verified hashes, reported clock discontinuity and full private snapshot still unresolved. Read this before any dataset reset or Gen2 work. [Expanded real-data integrity and clock preflight](history/GENERATION-2-INTEGRITY-CLOCK-2026-12-28.md): 1,408 original hash matches; first 10 of 15 capture runs show five affected by clock discontinuities. No actual cutoff yet. Current development schedule is every five hours.

## Permanent engineering principles — never forget

Golan requires autonomous routine operations with minimal manual intervention. Prefer the existing tested GitHub-to-Mac delivery and supported fixed remote maintenance/readback; exhaust practical alternatives before asking for local GUI action, Terminal, uploads, or downloads. Never bypass applicable security/approval boundaries. Explicitly disclose and test any unavoidable local step, with the exact visible UI labels, before publication; track autonomy gaps until resolved. See [mandatory autonomy and user-workflow gate](history/NEXT-PRODUCTION-RELEASE-GATE.md#6-permanent-engineering-requirement--autonomy-and-minimal-user-intervention-golan-december-28-2026). This is a standing requirement for every future task, not only RC67.

## Start here for every task

1. Read the [branch register](history/BRANCH-REGISTER.md), [mandatory next-production-release gate](history/NEXT-PRODUCTION-RELEASE-GATE.md), [general release contract](BarkMonitor-Release-Gates.md), [release history](history/RELEASE-HISTORY.md) and [machine-readable source index](history/release-index.json).
2. Verify the live [production manifest](https://github.com/TokyoWars/BarkMonitor/blob/dashboard-releases/releases/dashboard-release.json) and actual Mac runtime/replay independently. This document describes a dated snapshot, not a guarantee of current deployment. A dashboard release is not an AI model version.
3. Reconstruct the exact published dashboard using the matching version in the source index. Use `python tools/reconstruct_dashboard.py --output reconstructed/dashboard.py` to reconstruct the latest indexed published release; use `--version` to select a historical version. Use `--verify-all` on a full Git checkout (not shallow) to reconstruct and verify every indexed SHA-256. Source-only fixture and successor deltas are in `regression/`; earlier exact releases also recover from Git blobs and historical manifests.
4. Use the source-only GitHub Actions regression environment and `regression/bundle.part*` fixture. Existing workflows document pinned dependencies, reconstruction, regressions and browser tests. No external downloads of project source or user ZIP attachments are necessary.
5. Update the source index and current status, with the [release record](history/RELEASE-RECORD-TEMPLATE.md), verified CI and explicit open discrepancies. Historical records describe their status at the time; do not interpret them as current claims. No production publication while the mandatory gate is open, except the specifically authorized tested diagnostics-only maintenance successor.
6. Keep audio/evidence, user listening history, credentials, and individually protected model predictions private to the Mac. Source-only repository history is not an evidence backup.

Source coverage: **61 exact reconstructible source records** (60 published manifest revisions, one initial unpublished RC65 research draft). RC7–RC43 and RC47–RC68 are recoverable, including both published RC39 revisions and both RC65 source revisions. Four early production manifests (RC3–RC6) are cataloged but their original exact base/source was not recovered from reachable Git history; RC1/RC2 publication is not established. These are explicit historical gaps, not a blocker for reconstructing the current release. See [full production manifest lineage](history/production-manifest-history.json), [exact index](history/release-index.json) and [branch audit](history/BRANCH-REGISTER.md). Never request a ZIP for recoverable code. The [continuity workflow](.github/workflows/history-integrity.yml) checks every published manifest, all recoverable source hashes, the current-state snapshot, production release, and rendered documentation. No model promotion or release is authorized by source recovery.


