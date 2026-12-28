# Local RC66 targeted metadata audit — approved Dec 28

**Not a production release, no model fit.** This dependency-free script is the first local audit step while Research 67's broader private row/feature adapter remains unexecuted. It does not replace that adapter, certify full corpus membership, or fix the RC62–RC66 protection-closure defect. The recorder remains active. Only aggregate JSON leaves the Mac.

Exact source review (RC66 SHA 890861b4f0805e80aafcc23a25658bded0abb8350d6aa1d691107d00596352d9) establishes:
- inventory53 counts raw marker taps; source59 deduplicates by SHA + relative 0.1s offset + class + cohort, potentially collapsing distinct absolute-frame locations if a shared waveform is indexed at different times. Verify the actual raw, relative-deduplicated, absolute-frame-deduplicated counts. Do not edit labels.
- dogs42 includes short recheck37 O marks, whereas inventory53 deliberately excludes blind recheck rows. The local audit exports reportable short classes and only the total blind count, not blind individual labels.
- rows54 checks two fixed files under Documents/BarkMonitor-Archive with pinned expected SHA256. Its missing_batches bucket conflates absent, invalid, checksum-mismatched and inaccessible sources. The script differentiates status and compares verified historical batch records against current and prior effective decisions, without restoring or rewriting anything.
- Read WAV headers and checksums of only long sample-labelled original files to measure size, expected SHA, duration and valid legacy windows; no audio extraction or decoding. This cannot certify closed-event-log or archive partition membership by itself. Incidents remain evidence-only.

## User-approved local invocation

Open [reconcile_local_metadata.py](../tools/reconcile_local_metadata.py) in the private GitHub repository while signed in on the recording Mac. Download the raw Python file to Downloads (no ZIP). In Terminal, run as the existing recording user:

```sh
python3 -B "$HOME/Downloads/reconcile_local_metadata.py"
```

No sudo, pip, launchctl, installer, network access, model/recording writes or dashboard access. The default home must be that of the recorder account; if a different location is actually verified, use --home explicitly. Do not run against another user's home. Stop if a store is unavailable or if snapshot_stable is false; retry when reviews are not being saved. Raw input rows, identities, notes, paths, audio and blind individual labels never print. Copy only the generated aggregate JSON into the approved project conversation. Do not upload private label stores.

The current diagnostic connector cannot execute this local script. Local execution and actual aggregate result are outstanding. Synthetic tests cover marker key collision, protected short scope, missing and checksum-mismatched imports, input immutability and snapshot stability. They are not tests on the user's recordings.

Next after actual local result: reconcile all effective rows against the existing source-bound Research 67 adapter and corrected direct/connected protection logic, including manual EXCERPTS43, true catalog closure and exact membership. The current script explicitly reports training_membership_verified=false; no release or model promotion. See mandatory gate and current-state.
