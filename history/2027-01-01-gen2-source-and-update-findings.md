# BarkMonitor Gen2 source and updater findings — January 1, 2027

This supplement records aggregate observations and source-only development from the Dec 30–Jan 1 investigation. The repository is **public**; no recordings, label contents, credentials or signing keys belong here. The owner chose to keep the repository public. The canonical release gate and current-state.json remain authoritative for deployment; nothing in this note authorizes release or deletion.

## Owner direction and observed data

- Owner approved a fresh Gen2 direction while preserving existing recordings, backups and recoverable past validation work. Missing historical evidence should not be silently claimed recovered.
- Owner-run, read-only Mac inventory observed 16,849 WAV files and 20,158,437,356 bytes under BarkPrint-Live, zero directory-access errors and no traversal truncation. This was metadata observation, not verification of payload, uniqueness, temporal coverage, training eligibility or a stable point-in-time snapshot. Capture continued while inspected.
- The inventory observed 99 WAVs under the current original-recorder root. It found 318 WAV files in one December 9 backup and 355 in another; these counts may overlap and must not be added as unique audio. The Documents archive contained 16 WAV files and software ZIPs. No destructive recovery was performed.
- The current original-recorder root was reported created December 31 at 15:26 local time. One session is visible versus the prior historical report of 29. Current settings and label files previously in that root were missing; no cause or proof of deletion was established. The initial inventory did not search every BarkPrint development-label filename and does not prove those stores absent.
- After a missing retention configuration blocked staging, the owner restored the validated December 9 retention file with global hold on, cleanup disabled and no cleanup categories. A subsequent diagnostic readback reported hold true and cleanup disabled. These settings do not establish the historical inventory or labels.
- Historical integrity audit was completed once; do not rerun it based on these findings. The latest original-dependent replay reported incomplete original inventory. Existing historical clock, protection, exposure and membership gaps remain unresolved.

### Owner-reported surviving feedback stores

A subsequent read-only Mac check found `historical-active-labels-v1.json` with 394 saved entries and `rc33-excerpt-reviews.json` with 226 saved entries under BarkPrint-Development. The check counted dictionary entries only; it did not validate individual labels, audio links, deduplicate overlaps, establish training membership, or prove that every historical decision survived. Preserve both files. The earlier missing original-recorder label stores and 16,849 observed BarkPrint-Live WAV files remain separate observations.

A source-only, bounded read-only matcher was added to compare the two surviving feedback stores with actual audio file hashes and the saved dev1 model manifest. Local synthetic tests passed; the matcher has not yet been run on the Mac. A matching audio hash in the manifest is an association only, not proof that a particular later label was used in training or changed the model. [Matcher source](https://github.com/TokyoWars/BarkMonitor/blob/gen2-rc72-feature-integration-20261230/tools/gen2_feedback_audio_match.py).

### First owner-run feedback/audio matching result

Owner ran the fingerprint-checked read-only matcher twice; aggregate results were identical. Both feedback stores remained stable during each observation. The historical-active store contained 394 entries: 144 matched actual audio bytes in the checked December 9 backups and 5 matched BarkPrint-Live; 134 were not found at the exact checked paths and 111 were unprocessed due to the 1 GiB read budget. The excerpt store contained 226 entries: 95 were not found at exact checked paths and 131 were unprocessed due to the shared budget. Exact-path misses do not prove an audio hash is absent elsewhere. The saved dev1 model and its dataset-manifest fingerprint matched the separately reported values. None of the 620 feedback audio hashes appeared in that specific dev1 manifest; that is not proof of whether a label was used by another model or changed any model. Counts across stores may overlap. No recording or label was modified. More complete matching and an independently supported training-membership assessment remain pending.

## Source-only Gen2 work

- The local collector now exposes an aggregate read-only input preview joining Bark-prefixed root metadata, observed label-file presence, and a bounded BarkPrint WAV-header sample. It does not read label content, authenticate full audio payloads, certify clock/fence/exposure or activate training.
- The inventory and header observers are development-only and report unstable or partial observations honestly. Collector execution and fit remain disabled. Local tests: 12 focused source tests passed; macOS CI for the exact preview commit must be checked independently.
- The user's fresh-start direction supports a new prospective boundary, not treating old unverified material as validated or requiring deletion. Actual capture continuity, verified source paths, dataset and label reconciliation, training, and independent validation remain future work.
- Feature source: [integration branch](https://github.com/TokyoWars/BarkMonitor/tree/gen2-rc72-feature-integration-20261230), [preview integration commit](https://github.com/TokyoWars/BarkMonitor/commit/57d8f6bc3b3116850d705a3b7582da023094c83f).

## Updater and signing

- The owner demonstrated local updater HTTP 200 and non-interactive read access to dashboard-releases. This does not establish administrative permission, signer identity or a running-source proof.
- Uploaded installed updater and release-manager files matched their separately reported Mac fingerprints. The updater differed from the prior test copy only in its referrer policy. Its existing health check uses service and version-page evidence and does not independently attest loaded bytes.
- Source-only RC73 candidate, signed-receipt staging prototype, pinned workflow policy, fixed receipt transport and isolated tests exist in the feature branch. A temporary-key test used the actual candidate and exact release-manager source in an isolated filesystem with simulated Mac controls. No signing key was enrolled and no real install or rollback was performed.
- Owner chose GitHub Actions secret for future signing. The dashboard-attestations branch and a barkmonitor-signing environment restricted to main were created. At review, GitHub showed no repository rulesets or classic branch-protection rules; the signing environment had no secret. Its branch restriction alone does not protect main, authenticate a publisher, or establish a live signer.
- The secret, independently pinned publisher, protected trusted workflow, receipt publication, Mac updater integration and exact running-process verification remain unimplemented or unverified. Do not activate the prototype or store a signing key until those gates are complete.

### Updated owner direction: prospective retraining

The owner directed the project to stop pursuing exhaustive historical feedback-to-audio matching and proceed with Gen2 and RC73, retraining using available and new recordings. Preserve existing recordings, backups, and surviving feedback. Historical membership remains unknown; the owner’s choice does not establish it. Use eligible, verified labeled material and keep independent evaluation separate from training. The previously completed integrity audit is not to be repeated. As of this entry, collector execution and fit remain disabled, RC73 is a source-only candidate, and authenticated deployment plus real installation and rollback have not been verified. Do not represent the new model or RC73 as deployed until actual evidence establishes it.

### Training implementation discovery

An owner-run filename search under BarkPrint-Development and BarkMonitor-Source returned no matching Python filenames. Review of the existing RC72 dashboard source nevertheless found embedded training and evaluation code, including `training_examples`, `forest_fit`, and the embedded `RC33_CODE` functions `fit54` and `fit_reference_groups`. These serve different model and label pipelines; the latter uses NumPy. Their presence does not show that either fits the current BarkPrint labels, works with the available Mac runtime, or produced a fresh model. The prospective adapter, training and independent evaluation remain to be implemented and run.

### Fresh excerpt research adapter

A source-only offline experimental adapter reuses RC72 acoustic18 features and the binary forest. It reads the two available excerpt feedback stores, verifies exact-path audio hashes, validates 48 kHz mono PCM excerpt bounds, excludes exact conflicting labels and cross-session hash aliases, and splits complete run/session groups into training and development holdout. It fits a target-vs-other experimental model in a new private directory only when both partitions contain both binary classes; it does not install or enable a model. The grouped historical holdout is not independent prospective validation: historical exposure and near-duplicate cross-group audio remain unknown. Four synthetic tests passed locally; no actual Mac run or independent validation has occurred. [Source and tests](https://github.com/TokyoWars/BarkMonitor/tree/0d8719df3e665d9c72c0e478118443bcc4c9dbe6/tools).
