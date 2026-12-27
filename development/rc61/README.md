# RC61 review workflow draft — development only

**Do not deploy or mark as tested.** This branch does not modify `releases/dashboard-release.json` and is not a release branch. It contains a deterministic builder and new regression checks, not a production candidate.

## Verified starting point

- GitHub RC60 commit: 884e3d7a790bb4669bccf71aa750da79128d4886
- RC60 dashboard SHA256: 75d7aa9c4993eeca0702f1a0ce0021f652b9c1368d17358ed9f497534798c13d
- Generated draft SHA256: 5d03e32f1a838a8269e8512655aa2307405b253dc3282daceab67c1ed21b019b
- RC60 checkpoint: Library libfile_4059e93245b0819197f4f112aca8b7ec. Read CHECKPOINT.txt and recover the full regression suites. The Windows development workspace could not materialize the ZIP due to DNS failure; do not interpret targeted checks as the full suite.

## Build and validate

Use a fresh working directory with the exact verified RC60 source at `rc59-inspection/dashboard-rc60.py`. Copy this directory's three Python/JS files into `work/`. Run:

```
python3 work/rc61-build.py
python3 work/test_rc61.py
node --test work/test_rc61_menu.js
```

The builder asserts the exact RC60 source hash, creates `work/dashboard-rc61-draft.py` and verifies that no top-level function/class other than read-only status53 and the successor version gate changes. It adds one aggregate-only availability helper. It does not change detector, fitting, queue selection, ticket provenance, label saving, undo, evidence integrity or recorder code. Existing code blobs must remain unchanged.

Local tests: 18 Python checks (including whole-script JS syntax) and 12 JavaScript behavior tests passed. All 14 original mode identifiers remain present; three visible choices default to independent blind validation. Advanced choices only appear explicitly, never auto-selected on first visit. Development and independent reviews retain their original server modes; current batch purpose is shown. Availability is a last-checked, all-date development probe, not an exact selected-range count. Stale, malformed and changed-review results show unavailable. No blind prediction is exposed. Existing recorder/evidence controls remain.

Run the previous 294 Python tests and 23 JavaScript suites plus new tests on the actual checkpoint, including installed-to-successor release reconstruction, actual browser behavior, and cross-version safety. Resolve failures; do not publish to `dashboard-releases` until full tests pass and current branch head is rechecked. Generate the normal RC60→RC61 release delta and manifest; publish with the correct tested trailer only after validation. Verify the Mac running hash and recorder continuity. If another release superseded RC60, integrate/rebase the changes safely rather than replacing its work.

## AI development — separate experimental work

Golan approved the UI simplification and improved weak-bark detection on December 27. Nine new focus excerpts were classified N, increasing the short-sound total from 200 to 209, and 209 = 13 T + 7 O + 188 N + 1 U. Independent dataset stays 136 (56 T, 4 O, 75 N, 1 U). Last completed replay ended 02:43 Central, scored 14,062/14,062, zero warnings/failures. Its fit is stale for the nine new labels (snapshot53 = reviews changed). Do not present it as a refreshed fit. Baseline target 54/56, candidate 53/56; baseline noise 3/75, candidate 0/75; other dog any-bark baseline 0/4, candidate 1/4. Same fit hash as RC60 previously: 637a83a768a4cf61a7cc6b96c50a32e1890112682de4498f6fa1cd4d0d844856. Preserve the existing candidate and production model. Do not tune on these independent results.

Wait for or request only one permitted cached replay; don't duplicate an active job or interrupt capture. Verify the nine new labels by actual training dispositions, group counts and fit fingerprint. Retain protected/recheck/export holds; report counts and exclusions. No more human listening or aircraft examples now.

If additional research is warranted, pre-register a development-only recall-first experiment using the same strictly eligible grouped episodes, out-of-fold feature fitting, nested development-fold calibration, and noise burden no worse than the live baseline on development folds. Compare candidate and baseline against a transparent combined safety-gate alternative (e.g. independent thresholds for high-confidence live detections and candidate rescue, selected only on development folds), recording error tradeoffs and uncertainty. Do not select thresholds, model features, candidate variants, or training samples using independent outcomes. Freeze the selected candidate and fingerprint before prospective evaluation of new blind recordings; do not count overlapping files as independent incidents. Identity needs distinct other-dog evidence; the Other Dog Review queue currently had zero eligible playable items. No automatic promotion.

User requests GPT-6.2 Sol High for work, including scheduled work. Use actual supported runtime configuration; do not claim model configuration solely because it appears in a task prompt.
