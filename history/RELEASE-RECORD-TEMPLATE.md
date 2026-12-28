# RCxx — short feature name

- Date / status: draft, CI-passed, published, actual runtime verified, completed replay verified (record separately).
- Scope: UI-only / replay-report / research-only / model promotion.
- Why: user requirement or observed issue; evidence.
- What changed: concrete code/function/behavior changes and affected data paths.
- What did not change: recorder, evidence, production model, ordinance scorer or training cutoff (state each explicitly).
- Exact source SHA-256 / base SHA-256 / source location / build and delta reconstruction commands.
- GitHub validation branch, tested commit, CI run, result, retained and feature tests, real browser checks, release-gate outcomes.
- Model provenance: active software version, actual scorer recipe, model and reference hashes, cutoff, group counts, label snapshot, eligibility/exclusions, independent/retrospective/prospective distinction; explain any unchanged older scoring pipeline.
- Live verification: production commit/manifest, actual Mac fingerprint and replay digest/cutoff/coverage, recording continuity and evidence hold; if not verified, label pending.
- Known limitations, open discrepancies, rollback base, next action and user input genuinely needed.

Update `history/release-index.json`, this release ledger and current state before publishing. Commit source, build instructions, tests and exact manifest into `development-history` before publishing the software release. Afterward update the actual deployment/replay state. Do not put recordings, label histories or credentials in GitHub. History is append-only; correct prior claims by adding dated revisions, not silently rewriting them.
