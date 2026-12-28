# Repository branch register and audit

Audit snapshot December 28, 2026: [all-branch inventory CI 52302399635](https://github.com/TokyoWars/BarkMonitor/actions/runs/52302399635). The audit enumerated every tracked path at the head of all ten pre-existing branches plus the audit branch, and identified 27 distinct documentation/workflow/index blobs. This is a branch-head inventory, not a claim that every historical commit or source line was manually re-reviewed. Historic source and version-specific READMEs are preserved verbatim to keep tests and release hashes reproducible. Historical timestamps and "pending"/"draft" claims describe that historical snapshot, NOT the current application.

**Current authoritative state:** [DEVELOPMENT.md](../DEVELOPMENT.md), [release index](release-index.json), [mandatory next production gate](NEXT-PRODUCTION-RELEASE-GATE.md). Do not start new development from a frozen validation branch, early main files, historical source README, or old task handoff.

| Branch | Audited head (abbrev) | Tracked entries | Role |
|---|---|---:|---|
| `dashboard-releases` | 97b73a20fbab | 153 | Production update channel; manifest and tested trailer select software; older source snapshots are historical. |
| `development-history` | f602a5e0e1a8 | 58 | Canonical development, exact source index, release records, verified state and release gate. |
| `main` | ea00494f36f2 | 19 | Project entry point and early source; not the deployed dashboard source. |
| `rc61-review-workflow-draft` | 2dc3261430c9 | 157 | Frozen historical RC61 draft; superseded. Its old ZIP/runtime instructions are historical. |
| `rc62-regression-validation` | 94949a155218 | 39 | Frozen RC62 regression fixture and tests. |
| `rc63-regression-validation` | 7b176eb154fd | 41 | Frozen RC63 target-AI chart regression. |
| `rc64-regression-validation` | c1f3880cf7a2 | 43 | Frozen RC64 graph/provenance regression. |
| `rc65-corpus-learning` | 8d5b07068a80 | 48 | Frozen revised RC65 research CI; tested source published as RC65, no promotion. |
| `rc65-target-model-research` | 8dd2d0a0bd55 | 46 | Frozen initial RC65 draft; superseded by revised RC65 published source. |
| `rc66-dashboard-overhaul` | 9bbafec162a3 | 50 | Frozen RC66 CI; exact tested source published and running. |
| `repository-consistency-audit` | 62eee45007a8 | 59 | Read-only repository tree/document inventory workflow; not a production branch. |

The audit identified outdated statements in DEVELOPMENT.md (RC65 unreleased and RC66 pending), general release contract (RC65 draft), old ROADMAP.md and AGENTS.md, and the hard-coded RC64 recovery default. These are corrected in the canonical active documentation or clearly scoped as historical (see release ledger for precise corrections). Version-specific builder filenames containing “draft” or “unpublished” are intentionally retained as exact historical source/manifest keys; they are not the publication status. Use the machine-readable release index and actual production manifest for that.

The private production manifest is the only release selection mechanism. Do not alter source hashes or historical code to cosmetically substitute version numbers. No production successor to RC66 until the mandatory gate passes.
