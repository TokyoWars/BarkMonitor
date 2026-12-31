# Local Gen2 checkpoint preflight composition — 2026-12-31

Source-only integration, based on adbe4520d1968a2e49945b04eb6a265f00646e94. The previously owner-reported three-prefix component is not equivalent to the current four-prefix schema. No new local command or installation is requested.

The new private in-process preflight binds the fixed Mac launch-service/process/disk witness to the existing schema-2 checkpoint identity, verifies all four prefixes, extracts the private metadata-only catalog, rechecks the prefix and re-observes the process. Only aggregate counts/closed flags are returned. Existing health/discontinuity, freshness, identity and evidence-hold checks remain mandatory. No source rows, process identity, digest or audio are returned. The preflight does not capture a checkpoint, verify an old three-log checkpoint as v2, train, certify, install or mutate evidence. A current unhealthy clock segment must stop rather than silently pass.

Local exact recovered recorder and RC72 source regression: 185 Gen2 tests plus 6 retained Mac observer tests, 191 total (four new integrated tests, generated PCM and mocked OS witness). Build/test recipe: from tools, set GEN2_RC72_SOURCE and GEN2_RECORDER_SOURCE to the independently recovered exact source, OPENBLAS_NUM_THREADS=1; python -m unittest discover -p 'test_gen2*.py' -q; python -m unittest test_mac_paste_observer -q. No actual Mac execution of this composition; nothing published to the production branch. No versioned installer produced.

SHA-256:
- gen2_mac_recorder_witness.py e03d57c3703e1690c1ebff1188026f829764bef1cb48c1afd7dd8cf0250b52b5
- gen2_mac_checkpoint_preflight.py 9629a4a146fad3f3ed2573784b10c1893c524c9c1c32e0a347045bbdb5fadc22
- test_gen2_mac_checkpoint_preflight.py 98379b4b7ed80e7967b46d09796caa8ac29881923783c09b9515bfbf243572de

Next: integrate the presently missing owner-local private complete inventory/clock and exposure collector, verify external anchor and continuous PCM coverage, then fit only verified eligible actual features and freeze protected prospective validation. A process/disk observation is not proof of bytes loaded at startup; the independent clock/inventory, fit and production gates remain open.
