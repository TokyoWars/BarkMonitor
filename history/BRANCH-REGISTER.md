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

## Follow-up audit results and exact source recovery

- [Full tree/object/syntax/manifest audit 52303978754](https://github.com/TokyoWars/BarkMonitor/actions/runs/52303978754): all 11 branch heads, 719 tracked entries (including repeated entries across branches), 219 unique blobs, 35 distinct documentation/configuration blobs at that audit snapshot. Git object integrity passed; zero Python/JSON/JavaScript syntax findings from tracked source blobs. No historical code executed.
- [Exact historical recovery 52304335028](https://github.com/TokyoWars/BarkMonitor/actions/runs/52304335028): all 62 historical production-manifest-changing commits identified; 58 exact published source revisions recovered, including RC7–26, initial RC39 and RC40 previously absent from the canonical index. RC3–RC6 remain explicit unrecovered source gaps; archived manifests are available, but the original exact early base was not found in reachable Git objects. One additional unpublished RC65 draft is indexed. Source recovery is not runtime validation.
- [Manifest history](production-manifest-history.json) records all actual publication commits and hashes. Historical absence of modern tested trailer is not proof that tests were absent. Current selected manifest's original publication commit remains RC66 commit `97b73a20fbabcd193eb3dc1d722bcf4e0c32cd32`; documentation-only production-branch commits preserve the same manifest byte-for-byte and same previously tested SHA trailer, including latest continuity workflow commit `67b6a99957851b32e6fe04e544de2260da5532d2`. This is not RC67 or a production-model activation.
- Current operating docs on main, development-history and dashboard-releases refreshed and cross-linked; historical validation branches untouched. [Current-state JSON](current-state.json) is the sole dated operating snapshot used to generate DEVELOPMENT.md; history CI verifies the production manifest, publication commit, latest source index, actual recorded runtime state, exact rendered status, historical lineage and entry links. Cross-branch CI also runs on main and dashboard-releases updates. Existing scheduled development prompt replaced with current canonical instructions (no stale handoff accumulation).


## RC67 maintenance publication and lineage update (Dec 28)

- `rc67-maintenance-audit` tested head `fd38179fa87ccd0ce52f12e87c9a8ba283327666` is the isolated maintenance source/test branch. Full regression and browser CI [52346976179](https://github.com/TokyoWars/BarkMonitor/actions/runs/52346976179) passed.
- Production manifest publication commit `e63766593830cfab2fda1f1a1dbf192542c37411`, exact SHA `afe2cea7b35d75c0ec236e025cbe2b9dc364405ef910b805874557e5946c2c64`; RC67 maintenance only, no AI promotion. Current canonical source history now contains 63 actual manifest-changing commits, 59 exact published source revisions and four unrecovered early manifests; one additional unpublished draft is indexed. Previous audited table and counts above remain historical snapshots.


## Dec 29 current-state and research-only integration

- `research67-bridge-continuity-20261229` is a temporary source/documentation staging lineage for the canonical continuity update; never a production updater branch. Source-only weak-bag/streamed moment draft; user/recording data omitted. RC68 exact maintenance-only production head remains `1242159fc1599c17f7623ace56c97f90e7eee1e3`; startup source verified, prior RC67 replay kept separate, no Gen2 activation. Current state consolidated into one snapshot; no archived branch/snapshot modified.


- `research67-prospective-continuity-20261229`: temporary source/documentation staging lineage for Dec 29 morning. Source-only prospective metrics and synthetic tests, verified actual RC68 replay, no production publication, no private rows. Earlier snapshots unchanged.

- `research67-prospective-merged-20261229` integrates the independently staged status-first draft CI observations with morning replay and research updates without overwriting concurrent canonical history. No maintenance or production release.


- `rc69-bound-provision-continuity-20261229`: temporary canonical staging for Dec 29 midday vetted source-only anchored status-first fix/transaction tests, latest actual RC68 replay and conditional maintenance authority. No production update, no new execution capability, no private data, archived source/validation snapshots unchanged.


- `gen2-precise-integrity-continuity-20261229`: temporary staging for verified RC69 startup probe, latest pre-publication replay separate from last source-attested replay, fixed precise integrity observation source/test draft and continuity guard. No production publication or audit execution; archived branches unchanged.


- `rc72-fresh-replay-continuity-20261229`: temporary canonical source-only staging for Dec 29 evening fresh RC72 replay, exact source-bound closed-rollover observer and ledger continuity. No private rows, no production update or audit re-run.
- `rc72-owner-mode-ui-staging-20261229`: source-only staging for inert owner-mode UI and exact archived updater fixture; fast-forwarded to `rc70-followup-autonomy-draft` at `2420cf797e9e7192951efa1b254dda5a70abf5dc`; CI 52682682433 passed. Never a production updater channel.


- `rc72-protection-continuity-20261230`: temporary Dec 30 source-only canonical staging for actual health and unchanged source-attested replay, exact RC72 hold-scope proof, adjacent rollover, and automatic deployment documentation. No production update or replay/audit execution.
- `rc72-owner-presence-staging-20261230`: source-only owner presence/readiness fixture staging, fast-forward to `rc70-followup-autonomy-draft` at `bbc3f968c84217bd6dda76ddd91782c3b51d7937`; CI 52726562069 success, including native typecheck only. Never an updater channel.

- `rc72-morning-ci-ledger-20261230`: documentation-only canonical CI ledger recording independent source-only success on `f69685a7be45d798b719967475e7dc22a5483e1d`; no production change.


- `gen2-live-exposure-continuity-20261230`: Dec 30 source-only Gen2 exposure, incremental live screening and simplified presentation fixture, new functional release acceptance criteria and fresh RC72 diagnostics. No production change, no private data, no re-audit.
- `rc72-native-peer-staging-20261230`: source-only native peer-signature contract staging; fast-forwarded `rc70-followup-autonomy-draft` at `e4d88c9b7692e7d8d2277f40570316e906192e26`; CI 52775100866 passed. Not an updater channel.

- `gen2-clean-transition-draft-20261230`: clean transition, durable ledger and bounded import source-only branch; head `10eec4adeb774bc1b88f530ace81ecf67a8fe227` CI 52835443680 passed. No actual prospective boundary/fit/activation.
- `gen2-rc72-feature-integration-20261230`: RC72 feature adapter and current-run checkpoint draft, updated to `b50dd17d4989241e478d01ddc0495c03ef25268e` via `gen2-checkpoint-v2-staging-20261230`; CI 52905825494 passed exact writer source and 110 cases. No complete installer; source-only, never production updater channel.
- `continuity-20261230-2305-gen2-checkpoint`: documentation-only canonical snapshot staging; no private rows, no maintenance or production publication.

- `gen2-rc72-feature-integration-20261230`: advanced to `c6521a6e65d197eb0a11dad49ddf3d2e05650bca` via `gen2-research67-exposure-fit-staging-20261231`; CI 52920689147 success, 119 local/CI cases. Source-only canonical Research67 fit bridge and fail-closed representation-exposure membership; no Mac installation, production manifest or certified model change.
- `continuity-20261231-0105-research67-exposure`: documentation-only canonical snapshot staging, no production release.

- `gen2-rc72-feature-integration-20261230`: `b86518d58126a8d7a7de6032096ca211dc711abb`, via `gen2-private-feature-spool-staging-20261231`, CI 52928580917 (132 independent and local tests). Source-only private feature staging; no installed component, exposure certification or production manifest change.
- `continuity-20261231-0205-private-feature-spool`: documentation-only canonical staging; no private rows or production publication.

- `gen2-rc72-feature-integration-20261230`: `2d5849a67da0627e92b4c1cdeb78f003b9c31aec`, via `gen2-sample-clock-binding-staging-20261231`, CI 52937043911 success (157 local/independent tests). Source-only sample-position and reset-segment hardening; no capture/model/install or production manifest change.
- `continuity-20261231-0310-sample-clock-binding`: documentation-only canonical staging, no private rows or production publication.

- `gen2-rc72-feature-integration-20261230`: `52d5c57aa4be4e2250e0f603422c2871e1e41b6e` via `gen2-witness-stage-20261231-0405`, CI 52944964542 success, 165 local tests. Fixed local process and disk observation source only; actual native execution/loaded source proof, trusted clock, inventory, model and package remain unverified.
- `continuity-20261231-0407-mac-recorder-witness`: documentation-only canonical staging; no production publication or operational rows.

- `gen2-rc72-feature-integration-20261230`: `2bedef964ada490c7877c57c3fe882d93e92a954` via `gen2-prefix-catalog-stage-20261231-0508`, CI 52953814745 success, 175 local tests. Exact standalone private prefix-to-record link catalog (metadata only), not actual source/clock/inventory certification, installation or production change.
- `continuity-20261231-0510-prefix-catalog`: documentation-only canonical staging; no production publication or operational rows.

- `gen2-rc72-feature-integration-20261230`: `810c34a11bc2c3576b7a173817f2a41910b74d92` via `gen2-pcm-spool-stage-20261231-0606`, CI 52961608014 success, 187 tests. Source-only bounded decoded original PCM shadow spool and independent closed-session verifier; not a native installation, full waveform coverage certification or production change.
- `continuity-20261231-0608-pcm-spool`: documentation-only canonical staging, no private operational rows or production release.

- 2026-12-31 07:06 Central: `gen2-rc72-feature-integration-20261230` `be23c3945d057b56174c3173c68477fc57dc8a8d`: private process-bound v2 checkpoint verification/catalog composition, preserves concurrent fixed preflight draft. Source only; actual Mac/clock/inventory/fit/installer gates open. CI 52970756279 succeeded.

- 2026-12-31: `gen2-rc72-feature-integration-20261230` `d85afa8c86aa5fbfaa62f3c1b3b554d9aed95e02`, full-run bounded prefix stream and exact offline preflight dashboard draft; CI 52979024812 success. No actual installation, external anchor, real fit, production change. Current archive/protection readback anomaly blocks local admission.

- 2027-01-01 08:03 Central: `gen2-rc72-feature-integration-20261230` observed at `be647269114dcf219b844ca265c37c2a8af13593`; offline candidate/package and exact updater staging prototypes. CI 53148686648 success in existing integration scope only, new test coverage unverified, no artifact/installation/production change.

- 2027-01-01 09:03 Central: feature integration observed at `7ada985c453a08af9e6f07acf2b4c3c5597a11c5`; CI receipt/signature/transport and local-trust staging source, run 53153045670 success (328 observed cases), 72 targeted locally rerun. Exact real-manager chain not exercised in this development copy, no distributable artifact, no production change.

- 2027-01-01 11:08 Central: `gen2-rc72-feature-integration-20261230` `2628e751371c8a3017e162b49e3dc20ece035a69` (via `gen2-active-root-probe-20270101-1108`), bounded fixed direct root exposure manifest metadata probe independent of recursive traversal, 8 local fixture cases, CI 53171016755 and macOS source CI 53171016740 success. No actual Mac action or certification.
