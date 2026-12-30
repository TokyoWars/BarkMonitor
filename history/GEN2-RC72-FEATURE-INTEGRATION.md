# RC72 private feature-to-ledger integration — development only

This source-only branch connects the existing RC72 reconciled catalog and exact
standalone acoustic feature functions to Gen2's record ledger. Locally checked
RC62 fixture hash and all ten published delta hashes through RC72. The bridge
pins the actual RC72 dashboard, embedded standalone extractor and RC23 frame
window extractor; only their pure feature functions run. Existing raw audio is
read through the local worker's existing verified-record reader (the integration
test runs RC72's actual DogValidation.verified and v_read against a disposable
WAV). Every known alias must match the raw digest before extraction. A private
plan binds the exact catalog, reconciled label rows, group and hold snapshots,
and separately verified clock bounds. Whole, point and interval label support
remain distinct; generic bark is not target identity. No old model probabilities
or feature cache are consumed. Each feature commitment binds canonical matrices,
positions, sample count, exact recipe and numerical library versions. A record
event can be appended to the existing private ledger, but a fit event is not
emitted before the learner actually consumes the member.

Local fixture tests: 9 new integration tests, 24 retained ledger tests,
13 retained clean-partition tests. No real Mac samples were read or fitted.
The existing audit is not rerun. The caller still needs actual local trusted
owner-authorized boundary/fence/protection and snapshot plumbing; this module
does not attest those claims or establish an independent clock. A per-record
full catalog recheck is deliberately conservative; a verified immutable batch
view/checkpoint is needed for efficient full corpus processing. No new remote
capability, dashboard release, production change, model activation or evidence
mutation. Feature arrays, individual commitments and labels stay local.
