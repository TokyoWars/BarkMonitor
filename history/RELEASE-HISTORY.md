# BarkMonitor development and release ledger

Canonical project record: private `TokyoWars/BarkMonitor`, branch `development-history`. Production updater channel: `dashboard-releases`. Research and CI branches contain source-only experiments. A release is not a model promotion unless explicitly declared and proven.

## RC65 — research candidate, NOT released (Dec 27, 2026)

- Purpose: fit a new group-balanced target/other-dog reference bank using eligible marked historical development recordings up to the new cutoff; reject protected aliases, independent/suggested reviews, conflicting/mixed marks; group same audio and 120-second-nearby references. Evaluate old/new masks on existing independent aggregate only as retrospective diagnostic. Existing RC47 ordinance report, evidence review, capture, and production model are unchanged. No real-recording fit yet, no prospective validation or promotion.
- Exact candidate: `1a1dba7a23fc22040086dc7d159389b0ee093561f26c24767b4527bc20d7f92b`; base RC64 `34cbc54fec73876b58a7b90d2ac557e19f8af9288ab8797bc6b216e260af74f9`.
- Source and tests: `regression/rc65-source.json`; [CI run 52201448037](https://github.com/TokyoWars/BarkMonitor/actions/runs/52201448037) passed on commit `8dd2d0a0bd5537580cfc019603cbbb858fbd0ac0`. No release manifest published to production.
- Next: first verify actual RC64 process and fresh completed replay, then publish tested RC65 as research-only direct successor if exact current base still matches. Verify actual fit/exclusion counts and paired aggregate. Freeze an exact complete candidate and validate fresh prospective independent episode groups before considering promotion. Advance separate any-bark nested development research, no independent tuning. Minimum other-dog evidence currently inadequate.

## RC64 — dashboard/replay observability correction (Dec 27, 2026)

- Problem: a legacy Apple/YAMNet hourly chart was visually compared with the RC47 target-like replay card. Different models, partitions, and cutoffs made the apparent totals inconsistent. Graph now defaults to exact positive target-AI hourly amounts; all 24 bars reconcile to the card in integer frames, and rolling peaks are explicitly separate. Legacy graphs labeled; actual scoring method, reference cutoff, reference group counts and fitted reference fingerprint displayed. No change to active scoring recipe, capture, or production model.
- Exact source `34cbc54fec73876b58a7b90d2ac557e19f8af9288ab8797bc6b216e260af74f9`; source/tests `regression/rc64-source.json`.
- [CI 52200619133](https://github.com/TokyoWars/BarkMonitor/actions/runs/52200619133) passed full retained behavioral checks, exact reconstruction, and real Chromium graph/provenance tests. Production commit `be4e379e5e9421fed1cfe0a46f0ea78d7005739b` in `dashboard-releases`, manifest blob `8f394bc15f1d06616c56ea78b34c66d2767c21fd`.
- **Published, but latest actual Mac runtime and replay still RC63 at last check.** Do not claim fresh RC64 metrics until process and completed replay are independently verified.

## RC63 — explicit target-like AI metrics and accumulated graph (Dec 27, 2026)

- Adds longest 30-minute continuous span with allowed gap, last rolling 24-hour positive-window amount, and exact maximum across historical rolling 24-hour windows including subthreshold cases. Adds rolling peak graph and 60-minute line. Apple trigger card moved to legacy diagnostics. Target scorer RC47 unchanged.
- Source/tests `regression/rc63-source.json`; exact source `fbd830262e2ecf67742daf8bccc68a7a4e0e6a00440d67de7dfe2c654b256660`. [CI 52185055147](https://github.com/TokyoWars/BarkMonitor/actions/runs/52185055147) passed; production commit `2424f37f82f49126fb6678420293c735611357b8`.
- Actual Mac runtime verified (source hash above), replay finished Dec 27 17:29:13 Central: 14,919/14,919 scored, 10,361 available for ordinance, 4,558 protected or outside partition, 1,213 sealed, no failures/warnings. Visible positive union 6,499.303 seconds across all reviewable history, not within one 24-hour window. RC47 historical independent retrospective 64/68 T, 0/4 other dog flagged, 1/87 noise flags; insufficient other-dog validation. Actual reference groups 28 T, 2 O, reference cutoff Dec 22 09:00 Central. User's card 16:14 rolling, no qualifying candidate in reviewable replay. Legacy vs target-AI graph distinction led to RC64 correction.

## RC62 — AI-only historical ordinance screening and incident validation (Dec 27, 2026)

- Main dashboard AI-only screening over historical reviewable recordings: continuous span with no gap over 30 seconds; intermittent is union of positive windows in any rolling 24h, excludes pauses and duplicate overlaps. Exact contributing original review requested only after AI finds a qualifying incident; digest and protection checks; no legal finding. Legacy grouped-span counters moved under diagnostics. No model change or evidence deletion.
- Exact source `48dcbd2f9a29bfbce74e5e89c77b9ec6c3d8ce68d905f7bdc1a63a9ed553d291`. Baseline and candidate source/test fixture in `regression/bundle.part*`; [CI 52157777035](https://github.com/TokyoWars/BarkMonitor/actions/runs/52157777035) passed; production commit `8b3335c1597d086c6daffa3cadc0a1a19c14f67d`.
- Actual runtime and first replay verified at Dec 27 13:37:11 Central: 14,381/14,381 scored, 9,956 available, 4,425 protected/outside partition, 1,117 sealed, 5,967.409 seconds visible positive union, no qualifying candidate. Prior RC61 14,343 scored, 4,034 sealed, 3,184.229 seconds visible positive union; only 38 additional recordings, same 510 whole labels and 160 independent reviews. Protection rule in worker unchanged; cause of partition count shift not established. Keep unresolved; do not loosen protection or infer full-corpus absence.

## RC61 — dashboard review workflow (Dec 27, 2026)

- Three primary review modes, 11 advanced options collapsed; conservative playback availability and unsaved-batch protection. Dashboard-only: no changes to recorder/model/replay algorithm, training eligibility or label persistence. Full recovered 316 Python and 23 legacy JS suites, 12 new menu checks, exact reconstruction and browser fixture passed.
- Exact source `baef09ad126c2e4d8f250abcd1e1b3ec3a007c07b5446856aa5ceddf32fbf2d7`, production commit `68885cea5e1982f5b2c92ff926baef4e1e2cc304`. Source `dashboard.py` and complete source-only test fixtures in repository `regression/bundle.part*`. Actual Mac runtime verified before RC62.

## RC60, RC59, RC58 — recovered release summaries

- **RC60:** historical reconciliation and paired offline any-bark comparison with distinct prospective/later-review cohorts. Production model unchanged; offline candidate reduced noise flags but lost a target example; no promotion. Exact source and manifest in fixture, production commit `884e3d7a790bb4669bccf71aa750da79128d4886` verified as prior RC61 base.
- **RC59:** historical log/store reconciliation, classification revisions, daily source and grouped/excerpt coverage. Recovered notes confirm 26 readable original session logs, no surviving December 2 entries, and explicit limitations about acoustic independence. Code and manifest verified; no retroactive runtime or CI claims beyond recovered records.
- **RC58:** retrospective any-bark comparison and historical audit; offline candidate detected additional target and fewer noise examples but also another dog. No fresh independent validation or production promotion. Source and manifest verified.

## Earlier source history

See [HISTORICAL-SOURCE-INDEX.md](HISTORICAL-SOURCE-INDEX.md) for machine-derived exact source snapshots and changed symbols for RC27–RC60; [release-index.json](release-index.json) for full hashes and source paths. Historical release assertions should be verified against original Git commits and surviving tests, not invented. RC numbers missing from recovered data are not claimed. Versions before RC27 are not yet indexed here.

## Standing safety and continuity

- See [BarkMonitor-Release-Gates.md](../BarkMonitor-Release-Gates.md). Each release must have a scope declaration, exact source/test record, why and what changed, active model and training cutoff, validation results, known limitations and deployment confirmation.
- GitHub source and current live diagnostics are authoritative; chat and Library checkpoints are secondary. Never ask the user to transfer source files that can be retrieved from GitHub. No recordings, listening history, personal credentials or private model banks are uploaded; only approved source/test files and aggregate project state.
- Retain evidence; no recorder interruption, no duplicate replay jobs, no unvalidated model activation. Independent holdouts protected. 12-hour development cadence; user requests GPT-6.2 Sol Medium, actual task setting not independently verified.

## RC65 revised research candidate — all-eligible corpus learning (Dec 27 evening)

Golan directed priority on AI and dashboard, with 100% recordings used for learning (interpreted from "10p%"). Requirements: score/account for every catalog recording and every available feature window, use every verified eligible unique audio identity for research learning, deduplicate exact aliases, and preserve independent plus historical validation holds. Unlabelled audio must not be treated as target/noise ground truth. Existing RC47 remains unchanged until prospective validation warrants promotion.

- Revised RC65 candidate SHA `40ed24b0465c68eae927422f406f64ff7ef148ac0c15cecc6c6edc36045511c6`, direct exact base RC64. Initial candidate SHA `1a1dba7a23fc22040086dc7d159389b0ee093561f26c24767b4527bc20d7f92b` remains reconstructible as `65-initial`; its prior passing CI does not apply to the new candidate.
- Repository source/test bundle `regression/rc65-corpus-source.json`. CI commit `8d5b07068a80316fcc51eb291fa4d23bb0e58906` branch `rc65-corpus-learning`; full tests pending. Local seven target research/isolation tests + three corpus learning tests passed, exact delta reconstructed. No real-data new fit yet.
- Research-only corpus learner fits 64-dimensional recording-balanced feature mean, standard deviation and covariance from all eligible verified unique audio feature windows. Aggregate dispositions reconcile with entire verified inventory: learned unique, duplicate represented, independent/proximity hold, historical validation hold, failed verification, short/no features. Nonreserved audit audio may participate if otherwise eligible. Separate local private fitted artifact hash, review/pool snapshot and member-set fingerprint; only aggregate metadata on dashboard. This is unsupervised acoustic feature learning, not target-dog classification or validated production detection. Future candidate training must consume it with leakage-safe pre-registration and prospective validation. The historical export guard now also excludes old validation aliases from target reference fit and retrospective comparison. No production scoring/recording/evidence changes.
- Current Mac RC64 staged and archive replay started Dec 27 19:33:08 Central; verify actual running hash and fresh completed replay before publishing this exact tested direct successor. Do not interrupt or start duplicate jobs. Do not report 100% learning completion until real replay proves it; protected samples are used for validation, not training. No additional user listening unless a specific targeted identity-data gap requires it.

- Verification update: revised RC65 full GitHub Actions run [52203784400](https://github.com/TokyoWars/BarkMonitor/actions/runs/52203784400) succeeded, including exact-source reconstruction, full retained regressions, feature-fit isolation/promotion gate and real Chromium. Mac RC64 replay still running (7,070/15,019 at verification), so RC65 remains unpublished and no new production model is activated. Existing 12-hour development task updated with canonical handoff and 100% corpus accountability requirement.
