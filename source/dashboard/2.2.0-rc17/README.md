# BarkMonitor 2.2.0-rc17

## Remote read-only diagnostics

The v1 adapter rejected every validation report containing a shadow source/category.
The RC17 v2 adapter supports all current review-source classes, current saved
provenance, Yes/No/Unsure outcomes, rejection reasons, queue modes and independent
review cohorts. It reads the exact stored snapshot, reports its hash and
invalid-row count, and does not modify or migrate review data. Installation
compares the new connector's aggregate against the dashboard's own aggregate
from the same original review snapshot; any mismatch, incomplete snapshot or
concurrent review aborts installation. A tested rollback restores the original
connector on post-install failure.

Existing get_training_progress now also exposes bounded model reports,
frozen evaluation results, offline preparation status and recent capture
history. Existing tool definitions are preserved exactly. Two explicitly
read-only server tools are added: list_barkprint_runs (paginated aggregate
reports) and get_barkprint_reviewed_audio (hash-checked original WAV chunks
of previously human-reviewed BarkPrint recordings, no arbitrary paths).
Existing original-recording tools and paginated human-review tool are retained.
Connector discovery may require an approved reload of the dedicated diagnostics
connection; if the provider caches the tool list, additional tools might not be
visible until its catalog is refreshed. Existing aggregate tools do not depend
on the new tool names. No system-wide filesystem or credential access,
unreviewed blind predictions, shell, activation, suppression or deletion.
No credentials, audio or review content are committed to the repository.

## Independent v0.5 preparation

RC17 deliberately does **not** change or restart either recording engine.
The independent, offline-only v0.5 core copies the exact mathematical
feature extraction from the hash-pinned v0.4 source and the existing frozen
v0.5 predictor. It does not import the v0.4 module or invoke its classifier.
It includes capture packet framing, sample/clock discontinuity handling, PCM
buffering, detector-independent audit hooks, accounted rejected scoring
submissions, original PCM audio archive and budget/reserve checking. It never
labels independent v0.5 detections as v0.4 disagreements.

The fixed LAN-approved standalone preflight uses the existing science Python
environment, validates the actual frozen model and capture-helper checksums,
runs scoring and synthetic PCM/packet/audit/storage checks without opening
the microphone, and stages the exact source in BarkPrint-Development only.
The report is exposed in the existing AI Management and remote diagnostics.
No LaunchAgent change, live input loop, worker startup or cutover is enabled by
this release. The temporary test data are synthetic, never original recordings.

A subsequent controlled live-pilot release must wire the tested core to the
verified capture helper and bounded asynchronous scoring/writing, preserve
the independent audit schedule and compatible inventory, track discontinuities
and drops, integrate live health/metadata without false v0.4 comparison counts,
and have an operator-approved transition with the previous wrapper restored
on failure. Apple remains unchanged; v0.4 is kept running until then.

## Verification

From this source directory:
```sh
python -m py_compile dashboard.py standalone_v05.py validation_readback_v2.py
python -m unittest -v test_rc17_diagnostics test_standalone test_rc17_approval test_rc16_suggested test_rc16_lan
node test_rc16_mobile.js
```

LAN tests require the exact pinned management_web.py from the installed app
(see BARKMONITOR_APP). The standalone math comparison uses the pinned v0.4
source in source/barkprint/0.4/barkprint-v04.py; no original recordings are used.
Connector tests use a synthetic fixture with exact prior readback and health
adapter source and real subprocess probes. The actual installed connector
must pass its own exact-source, catalog, health and aggregate preflight before
replacement. MacBook model/helper checks require the approved offline
preflight. The existing delta updater reconstructed this dashboard byte-for-byte
from RC16 in tests.
