# BarkMonitor canonical development history

**Read this file before any development work or scheduled task.** The canonical code, tests, release records, exact recovery and research are stored here, not in chat messages or user ZIP attachments.

## Current status — verified snapshot, December 28, 2026

- **Production dashboard RC66** (`2.2.0-rc66`), [published release commit](https://github.com/TokyoWars/BarkMonitor/commit/97b73a20fbabcd193eb3dc1d722bcf4e0c32cd32). The Mac runtime fingerprint and fresh overnight replay match RC66; completed December 28 at 02:39:27 Central, 15,111/15,111 scored, no scoring failures/warnings.
- **Active ordinance scorer RC47 / decide07** remains provisional. RC65 (published predecessor) introduced research-only acoustic learning; RC66 is the UI overhaul, not an AI model promotion. The research 65 candidate demonstrated identical independent whole-recording decisions and was not activated.
- **Learning coverage:** 10,044/10,044 eligible unique recordings participated in acoustic feature learning; 4,843 independent/proximity and 224 historical holds. These are replay-snapshot counts, not live counts. Human-label reconciliation, exact temporal accuracy and independent live graph conservation remain unverified.
- **Research prototype 67:** source-only, synthetic tests passed, not a production dashboard release or an activated model.
- **Production-release freeze:** [mandatory user-directed next-release gate](history/NEXT-PRODUCTION-RELEASE-GATE.md) supersedes previous authorization for routine releases. Do not publish a successor until full label reconciliation, standalone AI replacing Apple/YAMNet dependence, real-data independent validation and evidence/dashboard verification pass.

## Start here for every task

1. Read the [mandatory next-production-release gate](history/NEXT-PRODUCTION-RELEASE-GATE.md), [general release contract](BarkMonitor-Release-Gates.md), [release history](history/RELEASE-HISTORY.md) and [machine-readable source index](history/release-index.json).
2. Verify the live [production manifest](https://github.com/TokyoWars/BarkMonitor/blob/dashboard-releases/releases/dashboard-release.json) and actual Mac runtime/replay independently. This document describes a dated snapshot, not a guarantee of current deployment. A dashboard release is not an AI model version.
3. Reconstruct the exact published dashboard using the matching version in the source index. Example for the snapshot above: `python tools/reconstruct_dashboard.py --version 66 --output reconstructed/dashboard-rc66.py`. Use `--verify-all` to reconstruct and verify every indexed SHA-256. Source-only historical fixture and successor deltas are in `regression/`, including RC66 and both RC65 revisions.
4. Use the source-only GitHub Actions regression environment and `regression/bundle.part*` fixture. Existing workflows document pinned dependencies, reconstruction, regressions and browser tests. No external downloads of project source or user ZIP attachments are necessary.
5. Update the source index and current status, with the [release record](history/RELEASE-RECORD-TEMPLATE.md), verified CI and explicit open discrepancies. Historical records describe their status at the time; do not interpret them as current claims. No production publication while the mandatory gate is open.
6. Keep audio/evidence, user listening history, credentials, and individually protected model predictions private to the Mac. Source-only repository history is not an evidence backup.

Source coverage: exact recovered RC27–RC62 snapshots and RC63–RC66 successor deltas, including original and revised RC65 candidates. Earlier versions and gaps must be recovered from actual Git history if needed; do not invent unavailable history. Repository-only recovery checks are in GitHub Actions (including [source integrity run 52220519036](https://github.com/TokyoWars/BarkMonitor/actions/runs/52220519036)).
