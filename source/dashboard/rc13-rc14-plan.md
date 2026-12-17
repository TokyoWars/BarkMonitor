# Two-stage RC13/RC14 plan — 2026-12-16 Central

Owner approved consolidating all six phases. Preserve original BarkMonitor, v0.4 capture, evidence hold, cleanup disabled, zero suppression. Browser-approved transitions only.

## Stage 1 RC13
Published browser candidate (RC12 baseline), commit f2d1ada86f64e6c4b441e07d98cbdcd01097fa73. Includes diagnostics adapter, disagreement review queue, timeline, independent audit reporting. Existing hourly watch updated without new task; actual v0.5 remote visibility pending adapter install and probe. 12 observation tests, 4 queue tests against actual RC7 validation fixture, 5 connector tests against archived source/mocked probe passed. Exact RC13 reconstruction verified; local Mac staging/compile and browser smoke pending. No recording worker transition.

## Stage 2 RC14
Original-PCM four-second clip writer for v0.5-only strong blocks: 1 GiB/day separate budget, 20 GiB free reserve, exclusive files, SHA256. Six writer tests passed. Candidate wrapper integration committed e9a127e7565c3f2ba5a440c14dbc99653bb250b4; NOT deployed or integrated end-to-end tested. Remaining: dashboard indexed shadow-audio links and playback, safe new wrapper filename, exact previous plist rollback, real transition testing and browser approval. Do not publish stage 2 over stage 1 until RC13 deployment verified. Previously unrecorded audio cannot be recovered; independent audit results need actual reviewed data and coverage. 25% deterministic audit partition, 120s exclusion spacing, 60s provisional lead grouping. No threshold or model changes.
