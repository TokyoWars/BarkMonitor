# Gen2 prior exposure / membership commitment reconciliation (Dec 30 Central)

Source-only draft; no actual private data execution, no new audit, no connector changes, no new approval, no release or activation. RC72 one-time report remains completed and linked. The full Gen2 exposure inventory and certified training membership remain unresolved.

## Exact source basis

The canonical RC72 dashboard SHA256 is `ace16d3ab068c269fe495bc2a6ba94fc0fd3ef4b069e56ad7ed2ebc431a05a5c`; embedded RC33_CODE worker SHA256 `c5a22ce5b89fed58ea17d22c3bcf2e43f22ca91a48d472205d0a256ccf0c874a`; embedded M67_ADAPTER_SOURCE SHA256 `48b7826021fdca8a29841c4408ec491f9e227735b185056cc7366b611191c8b4`. These exact bytes are checked before use, and only the pure functions `digest` and `certified_groups` of the adapter are loaded for alias/proximity closure. No executable dashboard/recorder or actual audit entrypoint is loaded.

The source exposes two important persisted *commitments*, not retained raw membership ledgers:

- In `rc65-corpus-research.json`, exact CorpusLearning.finish records a SHA256 of lexically sorted distinct audio hashes joined by newline without a trailing newline; it writes a complete research-only artifact with counts, review/pool snapshot hashes and a fingerprint. Each completed replay overwrites the artifact and `rc36-report.json`. Report coverage binds exact artifact bytes, fitted fingerprint, membership hash and represented counts.
- In the replay report target65, fit_reference_groups hashes the canonical JSON serialization of the ordered actual used list (label, ordered source-hash and exact mark-time pairs). It persists the digest, not that source list. Even an insufficient reference-group experiment may have extracted features and therefore counts as prior exposure if the exact used-list witness is available.
- Neither digest is reversible. Current catalog eligibility, current labels, cache presence, fitted parameters, aggregate count equality or a current exact feature hash are not proof of historical membership. Historical exposure from earlier fit54, RC47, older replay/reference generations, standalone/Apple models, development selection/tuning, independent assessment/viewing, old imports and prior prospective review remain separate and unverified. The code explicitly tracks those missing scopes and cannot infer them from the two latest commitments.

## Draft behavior

The helper accepts exact fixed existing file bytes (bounded) and a private catalog plus *complete direct hold reason mapping*, only from a future supported locally authorized read path with stable snapshot/protection guard. Exact persisted report/artifact binding, canonical serialization, count and snapshot checks fail closed. When actual independently retained witnesses are present, they must match the exact old commitments. The helper never searches for or guesses a digest preimage from present eligibility or reads audio/cache/labels itself.

It recomputes alias + transitive 120-second component closure using exact pinned RC72 adapter code. Matched known audio identities are reconciled across source commitments, catalog aliases and independent episode groups; intersections with protected components and missing catalog identities remain explicit blockers, never authorization to remove holds. An overlap is a diagnostic observation, not evidence of improved fit or legal/scoring output. Only aggregate counts, fixed unresolved scope names and closed failure reasons leave the pure function. No row IDs, member or model-private hashes, mark times, individual predictions or private error strings are returned. A successful partial commitment observation does not certify the actual bytes' installed-source origin, raw feature identities, historical runtime exposure coverage, immutable fence, independent cohort or training membership. The local guard and actual source/runtime access remain integration requirements.

This is not a rerun of the RC72 integrity audit. It does not add any local or remote I/O, permissions, status endpoint, audit, release workflow or fit. Next steps: determine whether canonical local retained membership witnesses exist through the approved fixed read-only route; if missing, preserve uncertainty, do not reconstruct old exposures by guessing or reading blind features. A future **authorized** research artifact format should durably maintain immutable private, exact member and assessed-episode commitments per version/fold/purpose with access restrictions, verified source and actual feature identity, historical registry immutability and aggregate-only readback. Until then, retain conservative historical hold protection and do not select a Gen2 cutoff or activate.

## Reproduction

Reconstruct exact RC72 source through canonical history, then run from a directory containing both source and tests:

```
BARKMONITOR_RC72_SOURCE=/path/to/dashboard72.py python -m unittest -v test_gen2_exposure_membership.py
```

19 synthetic tests passed on Python 3.12.16/NumPy 2.3.5. Tests load only the exact pure worker CorpusLearning, fit_reference_groups, reference_fingerprint and pure adapter closure routines, build synthetic hash/mark/catalog and feature fixtures, and test exact persisted membership serialization, component alias/proximity overlaps, missing historical witnesses, incorrect/duplicate/mutated member preimages, report/artifact mismatch, guard and privacy failure. No actual Mac records or protected predictions read; independent CI remains pending.
