# Dataset and label reconciliation — December 28, 2026

Status: **in progress; aggregate inventory reconciled, row-level label gate OPEN**. User authorized priorities 1 and 2 (human classification and all-recording reconciliation); RC66 release and RC47 scorer unchanged. No new fit/promotion performed by this audit. Source: actual Mac training diagnostics, completed job 2026-12-28 08:55:35 Central (14:55:35 UTC); the recorder heartbeat was fresh at read time. Derived numbers and exact source report aggregate fields are preserved in [machine-readable snapshot](dataset-reconciliation-2026-12-28.json). No recording IDs, listening notes, private audio, blind per-sample predictions or credentials recorded here.

## 1. Corpus disposition

| Source | Research acoustic fit | Independent/proximity hold | Historical validation hold | Total |
|---|---:|---:|---:|---:|
| original | 882 | 605 | 16 | 1,503 |
| live | 5,630 | 1,108 | 183 | 6,921 |
| audit | 3,116 | 984 | 25 | 4,125 |
| shadow | 472 | 2,178 | 0 | 2,650 |
| Total | 10,100 | 4,875 | 224 | 15,199 |

All 15,199 inventory records scored, zero failures/warnings reported. All 10,100 eligible verified recordings represented in the research acoustic feature fit (721,878 feature windows); **not** a claim that every recording was independently labeled or supervised, that all physical files have been enumerated externally, or that the model is deployed. 4,875+224=5,099 held records remain protected until prospective split review. Replay visibility/sealing and training eligibility are different measures. 1,249 original research-partition recording entries were exposed by the separate restricted list endpoint, not the whole corpus. The archive report balances its own aggregate inventory; new captures continue to arrive.

## 2. Human classification sources

| Store | Raw/current figures | Scope |
|---|---:|---|
| Whole review | 528 history, 510 effective, 18 superseded | 182 T, 7 O, 313 N, 8 U |
| Whole review timestamp marks | 1,449 inventory53; 1,448 source59 | One target mark discrepancy (independent 121 vs 120); unresolved |
| Whole suggested rejection reasons | 5 | 3 aircraft, 2 vehicles; not separate recordings |
| Active excerpts | 394 | 210 T, 1 O, 180 N, 3 U |
| Short/quick/focus | 226 raw, 220 reportable, 6 blind withheld | 18 T, 7 O, 194 N, 1 U among reportable actions |
| Legacy binary | 533 raw, 528 effective, 5 superseded | 191 confirmed, 337 false positive; not target identity |
| Legacy window | 982 | 666 bark, 293 other, 23 unsure |

No grand total of listening actions, audio identities, event marks and intervals: these overlap and use different units. 28/28 session logs were read by source59, zero bad rows/recovered headers, 2 classification revisions and 16 note revisions, zero latest mismatch/history-only rows reported. 614 excerpt entries across active and reportable short stores, 614 distinct file identifiers per report, zero conflicting/cross-store file IDs; do not infer 614 independently verified audio identities.

### Timestamped environmental/dog evidence (source59 raw marks)

| Class | Development/non-independent | Independent | Total raw marks |
|---|---:|---:|---:|
| aircraft | 263 | 74 | 337 |
| birds | 176 | 22 | 198 |
| leaves | 114 | 43 | 157 |
| machinery | 0 | 17 | 17 |
| other | 75 | 24 | 99 |
| other_dog | 28 | 24 | 52 |
| rooster | 39 | 21 | 60 |
| target | 269 | 120 | 389 |
| unsure_dog | 1 | 0 | 1 |
| vehicles | 14 | 0 | 14 |
| water | 118 | 1 | 119 |
| wind | 5 | 0 | 5 |

One independent target mark differs from the earlier inventory53 count; therefore these are 1,448 source59 markers, not presumed corrected 1,449. A zero means absent from this aggregate report, not absence in audio.

### Other dog

The dedicated dogs42 audit reports 18 distinct audio hash identities, 7 whole O labels (3 development and 4 independent), 52 marks across 10 clips, 9 quick O and 1 active O according to its scope. These figures overlap; compare with 7 reportable short/weak O and do not count 9 quick O as additional distinct files. The live target-identity reference bank has only 2 O groups, not 2 human labels. Direct per-hash membership and exclusion reconciliation is required before replacing that bank.

## 3. Existing supervised research fit54 disposition

The research fit already reported the following input-unit outcomes. These are not distinct audio counts and are not the production RC47 training manifest.

| Store | Input units | Used | Other outcomes |
|---|---:|---:|---|
| whole | 350 | 172 | unsure: 1; use_marks: 30; recheck_hold: 115; suggestion: 29; recent_hold: 3 |
| dog_marks | 297 | 126 | recheck_hold: 162; shared_window: 4; no_window: 5 |
| active | 394 | 354 | unsure: 3; export_hold: 25; recheck_hold: 11; conflict: 1 |
| weak51 | 209 | 181 | recheck_hold: 16; export_hold: 10; unsure: 1; conflict: 1 |
| windows | 982 | 515 | unsure: 18; protected: 416; shared_window: 26; conflict: 7 |
| legacy | 528 | 71 | more_specific: 364; protected: 92; unmatched: 1 |
| other49 | 1 | 1 | — |
| focus37 | 10 | 10 | — |
| Total | 2,771 | 1,430 | 1,341 other dispositions |

Used-by-class sums also equal 1,430. 5,778 training windows, training groups T=183/N=495; O marker/excerpt use reported separately, not proof of an identity-discrimination model. The fit is not production ready. In particular, 17 dog marks, 4 weak O and 1 active O were used in this research fit (22 input units), but no claim that all 18 distinct other-dog recordings were used for identity training. 2 historical import batches reported missing; 32 historical validation files cataloged; recoverability/eligibility not established.

## 4. Gaps and required next audit

- Resolve 1,449 vs 1,448 timestamp marks using revision/undo records, and 9 quick O vs 7 reportable short O using store scope/current/superseded/protected status. Verify, do not patch counts.
- Trace both missing historical import batches by expected catalog and actual archive. Distinguish missing data from inaccessible source, duplicate or intentionally protected. No missing audio reconstruction.
- Long recordings: prior audit traces four files over 600 sec, 60 legacy window labels (58 bark, 2 other), 4 legacy whole confirmed statuses; all paths reported present, 4 lack catalog hash match in earlier trace. The later fit long58 reports 3 files, 11 window units used and 49 protected, two protected files and one verified file; reconcile 4 vs 3 by hash, preserve evidence, and explain remaining metadata-only legacy matches. Do not bypass existing protections.
- Obtain local, read-only, per-effective-label and per-unique-audio disposition manifests, including identity/hash/interval group, revision, verified audio status, protected cohort, exact fit membership and exclusion reason. Keep manifests on Mac, export only anonymous aggregate counts and checksums. Separate legacy binary bark from target identity and mixed-class marks from blanket negatives. Verify classification history back to Dec 2; logs reported Dec 3–28, earlier coverage not established.
- Verify case-by-case holds, with no leakage and no silently dropped label. For every recording confirm one final disposition; for every effective label confirm training, independent test, or justified exclusion; report unmatched, conflict, stale or missing rows explicitly. Use a fresh independent frozen cohort before reallocation.
- The current diagnostic connector exposes aggregate reports and restricted closed research originals only, not the full private manifests, historical archives, raw full review stores or training-member provenance. No shell, arbitrary experiment or deployment via this connector. Row-level closure requires a locally approved read-only audit or an existing authorized local aggregate export that covers these exact gates.
- Keep RC66 unchanged, no model activation and no new human listening until evidence gaps are established. Follow [mandatory release gate](NEXT-PRODUCTION-RELEASE-GATE.md).

## Acceptance checks

Aggregate checks: recording source/partition totals equal 15,199; scored equals inventory; whole raw history minus superseded equals 510; legacy raw minus superseded equals 528; short reportable plus blind withheld equals 226; fit dispositions and used-by-class totals agree. Mark discrepancy, missing batches, 4-vs-3 long files and row-level coverage remain explicit open gates. A passing aggregate check is **not** a passed release gate.

## Approved local audit preparation

See [read-only local metadata audit](LOCAL-METADATA-AUDIT.md). RC66 sources confirm raw versus relative-key deduplication and quick versus recheck scope as candidate explanations, not actual resolved row counts. The two imports have exact expected filenames/hashes. Standalone first-step tool prepared; execution requires recording Mac user, and Research 67 private row/hold reconciliation remains separate. Existing RC62–66 protection closure defect remains an open gate; current report partition/fit membership is untrusted.


## Follow-up after RC67

The [actual metadata audit](rc67-reconciliation-2026-12-28.json) and [historical discrepancy follow-up](HISTORICAL-DISCREPANCY-FOLLOWUP-2026-12-28.md) supersede the historical aggregate scope questions above. They do not certify training membership, original batch accessibility or the exact fourth checksum.
