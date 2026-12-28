# BarkMonitor canonical development history

**Read this file before any development work or scheduled task.** The canonical code, tests, release records, exact recovery and research are stored here, not in chat messages or user ZIP attachments.

<!-- CURRENT-STATE:BEGIN -->
## Current status — verified snapshot, 2026-12-28 (Central)

- **Dashboard:** RC66, published manifest commit `97b73a20fbabcd193eb3dc1d722bcf4e0c32cd32`. Mac runtime verified; replay finished 2026-12-28 02:39:27 Central.
- **Replay:** 15,111/15,111 scored; 0 failures, 0 warnings.
- **Active ordinance scorer:** RC47 / decide07, provisional; 28 target and 2 other-dog reference groups.
- **Acoustic learning:** 10,044/10,044 eligible unique recordings; 4,843 independent/proximity holds and 224 historical holds. unsupervised acoustic feature model; not activated.
- **Research:** Research prototype 67 — source-only synthetic tests passed; real-data adapter/fit and prospective validation pending.
- **Production release:** FROZEN — [mandatory gate](history/NEXT-PRODUCTION-RELEASE-GATE.md) takes precedence.

Open issues: Complete class-by-class human-label reconciliation; Standalone AI without Apple/YAMNet normal production dependencies; Investigate excessive held recordings; Real-data temporal barking duration and identity validation; Verify live graph conservation.

Snapshot source: [current-state.json](history/current-state.json). Verify live before reporting newer facts.
<!-- CURRENT-STATE:END -->

## Start here for every task

1. Read the [branch register](history/BRANCH-REGISTER.md), [mandatory next-production-release gate](history/NEXT-PRODUCTION-RELEASE-GATE.md), [general release contract](BarkMonitor-Release-Gates.md), [release history](history/RELEASE-HISTORY.md) and [machine-readable source index](history/release-index.json).
2. Verify the live [production manifest](https://github.com/TokyoWars/BarkMonitor/blob/dashboard-releases/releases/dashboard-release.json) and actual Mac runtime/replay independently. This document describes a dated snapshot, not a guarantee of current deployment. A dashboard release is not an AI model version.
3. Reconstruct the exact published dashboard using the matching version in the source index. Use `python tools/reconstruct_dashboard.py --output reconstructed/dashboard.py` to reconstruct the latest indexed published release; use `--version` to select a historical version. Use `--verify-all` to reconstruct and verify every indexed SHA-256. Source-only historical fixture and successor deltas are in `regression/`, including RC66 and both RC65 revisions.
4. Use the source-only GitHub Actions regression environment and `regression/bundle.part*` fixture. Existing workflows document pinned dependencies, reconstruction, regressions and browser tests. No external downloads of project source or user ZIP attachments are necessary.
5. Update the source index and current status, with the [release record](history/RELEASE-RECORD-TEMPLATE.md), verified CI and explicit open discrepancies. Historical records describe their status at the time; do not interpret them as current claims. No production publication while the mandatory gate is open.
6. Keep audio/evidence, user listening history, credentials, and individually protected model predictions private to the Mac. Source-only repository history is not an evidence backup.

Source coverage: exact recovered RC27–RC62 snapshots and RC63–RC66 successor deltas, including original and revised RC65 candidates. Earlier versions and gaps must be recovered from actual Git history if needed; do not invent unavailable history. Repository-only recovery checks are in GitHub Actions (including [source integrity run 52220519036](https://github.com/TokyoWars/BarkMonitor/actions/runs/52220519036)).
