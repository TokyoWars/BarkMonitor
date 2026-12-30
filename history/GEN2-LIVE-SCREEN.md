# Gen2 live screening — non-production draft, 2026-12-30

This is a pure local data-contract and interval arithmetic prototype, not an
installed dashboard, capture client, live audio endpoint, model, publication,
or authorization. Do not import it into production RC72 or fit/promote from its
outputs. The completed RC72 one-time audit must not be repeated.

## Source proof and what actually exists

Canonical exact `standalone_live.py` fixture SHA-256:
`5dfb84023caa67dc3aac25494607b26b93017debd07fefdcee6e240c2515e9f2`.
Exact RC72 dashboard SHA:
`ace16d3ab068c269fe495bc2a6ba94fc0fd3ef4b069e56ad7ed2ebc431a05a5c`.
Current source `Stream.accept` assembles 2-second 48,000 Hz blocks; context is
4 seconds and score windows are 0.5 seconds with 0.25-second hop. It anchors
frame UTC to receipt-derived wall time and resets on continuity/clock errors.
`candidate_result` persists **only** strong v0.5 any-bark margin windows
(margin >= .15), not complete negative decisions, identity/environment classes,
nor calibrated confidence. `LiveOutput.work` appends fixed
`v05-standalone-blocks.jsonl` after scoring and possible candidate WAV writing.
`LiveRun.publish` atomically publishes packet RMS and receipt/status at roughly
5-second cadence. Neither per-block classification-completion timestamp, exact
capture-to-display time, waveform, nor time-continuous on-demand listening
exists in that metadata. The existing frozen model SHA is
`d90fb80faa02dd2321e9ca8d844de4d159679bcc23cda8094608b09abf4391b8`;
this draft does not replace or validate it.

The source-backed adapter accepts only locally provided exact source bytes,
matching base/worker status (mode, source/model/reference/helper hashes,
PID/run, healthy scoring and no suppression/legacy comparison/identity claim),
and strict complete log rows. It strips candidate link metadata. It produces
aggregate current unverified any-bark window time, latest class **unsure**, no
target screening or confidence, and an approximate latest block timestamp.
No positive window does not establish quiet. Existing RMS may be reported only
under a fresh actual-process-attested local observation; there is no waveform
or live listening in this draft. Receipt timestamp age is not measured pipeline
latency. The adapter itself does not independently attest a running Mac source.

## Incremental observation and future classified contract

A separately trusted local collector must read the fixed supported log from
the current source/run descriptor, prove that provenance and local
authorization, check matching current status before/after reads, and pass
bounded appended bytes with trusted file identity/offset/size through
`AppendCursor`. Use existing no-follow single-link regular-file restrictions;
no arbitrary paths, command, upload, remote execution or browser-supplied trust
flags. Read only complete newline rows and retain pending suffix across polls;
never reread archive for each second. A replaced/truncated log, wrong offset,
duplicate conflict, out-of-order row, source/model or anchor change invalidates
the observation. In-memory cursor does not prove previously read prefix
immutability, persistent rehydration, or continuity. If restart/reconnect
requires rehydration, it needs a trusted ordered current-run checkpoint and
new source-bound fence; without it fail closed. No historical replay data may
be substituted for live data.

The prospective typed `Block` requires actual locally validated frozen target
classifier identity and independently validated clock bridge; no caller or
browser-provided boolean is sufficient. It records source epoch, stream
segment, integer frame coordinates, UTC mapping and bounded measured
uncertainty, half-second class windows, confidence only when calibrated and
eligible by model proof (nullable otherwise), and optional same-clock-domain
monotonic receipt/classification-completion/observation timings. These trusted
adapters have **not been implemented or certified on real data**. The prototype
consumes only supplied typed outcomes from a separately authorized observer.
It maintains incremental disjoint interval unions within each stream segment.
A source epoch/reset conservatively splits spans; overlapping potentially
ambiguous UTC ranges fail closed. Actual rollover may contain overlapping
context frames; until an independently verified rollover carry/order bridge is
implemented, reject such overlap instead of silently merging or counting it.
Missing blocks break continuity unless the entire gap is covered by actual
emitted score windows. No missing, unclassified, or stale result becomes
quiet/evidence.

Aggregate snapshot uses current UTC as-of and exactly 24 hours backward, not
calendar day or last archive replay. Union target-positive windows; clip by
bounds and bucket into 24 exact one-hour additive frame intervals. Group
candidate spans only across gaps <=30 seconds with observed score support,
and never cross unverified segment/epoch breaks. Thresholds: 30-minute grouped
candidate span and 60-minute unioned positive time (no pauses or overlaps).
Time is nominal under independently mapped UTC uncertainty; a conservative
rolling positive lower bound trims each segment's boundary by its stated UTC
uncertainty. Flags apply to **observed nominal candidate screening only**,
not actual total barking, identity, certified legal evidence, or full coverage.
False/zero on a verified-target prototype is an observed lower scope, never
proof of silence or rule-out. Coverage and unknown time are explicit.
Always null target figures for the existing v0.5 source. Retain no private PCM,
paths, hashes of audio, run identity, review data or individual predictions in
aggregate output.

Use independently observed fresh source heartbeat, actual local process
provenance, and last processed watermark; if data age exceeds 10 seconds,
timestamp is in future, or heartbeat cannot be attested, ordinary figures
are unavailable (not zero). A backward wall-clock display step invalidates the
observation. Timestamp age and actual latency are separate nullable fields.
Future verified same-clock monotonic samples can report receipt-to-classify,
classify-to-observer, observer-to-snapshot; browser receipt/render latency
requires additional measured clock-domain contract, not a guessed age.
Current v0.5 timing fields remain null. Latest classified result has separate
specific class-window end; current unsure uses actual approximate last block.

## Reproduction and remaining acceptance gates

28 local tests pass with Python 3.12 / NumPy / SciPy; exact source imports
and candidate writer exercised only with disposable synthetic PCM and mocked
scorer. No microphone open, no private data, network or prod writes. Includes
overlap, hourly conservation, UTC rolling cutoff, 30-second inclusive gap,
candidate thresholds, missing/late/conflicted data, stale quiet/identity,
restart/segment/clock reset, boundary uncertainty and append partial record/
path identity refusal. Reproduce using the exact pinned fixture member:

```
tar -xOJf recovered/fixture.tar.xz standalone_live.py >/tmp/gen2-live-recorder.py
BARKMONITOR_RECORDER_SOURCE=/tmp/gen2-live-recorder.py python -m unittest discover -s live30draft -v
```

Before acceptance: implement separately authorized fixed bounded actual source
reader and persistent verified rehydration, actual live read-only level and
authorized on-demand in-dashboard listener and waveform fed from actual PCM,
eligible independently validated class/confidence/clock adapter, real measured
latency across capture/scorer/display, real browser <1-second refresh, reconcile
live and completed replay without modifying either, and full independent model,
Gen2, evidence, capture safety, history protection and deployment gates. Keep
technical diagnostics collapsed; show primary essentials, stale/unavailable and
unknown coverage. No functional publication, permissions change or new local
action follows from this draft.
