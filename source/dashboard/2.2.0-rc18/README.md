# BarkMonitor Dashboard 2.2.0-RC18 — reversible independent v0.5 pilot

RC17 -> RC18 only, exact predecessor dashboard SHA-256 b05b4e736a07da040f931eb21e4d6ce495e08c4a0763d182ccc925dd0570593d. The updater reconstructs and verifies the candidate against the manifest before installation. Installing the dashboard alone does not switch recording engines.

## LAN workflow

1. Software Updates: check GitHub and stage RC18, approve and install.
2. AI Management: approve the read-only diagnostics update; when complete, approve reloading the dedicated diagnostics connection.
3. Verify standalone offline preflight is completed; approve starting the standalone v0.5 pilot. The existing exact microphone binding, model, capture helper and science environment are checked again; the existing BarkPrint service configuration is saved byte-for-byte. Apple session, settings and evidence hold must stay unchanged. No Apple restart or suppression.
4. During the pilot the existing BarkPrint service is restarted with independent v0.5 scoring. The existing v0.4 inference is not executed. Verify at least 300 s of live capture, at least 149 scored blocks, no drops/errors/discontinuities, and original PCM audit audio integrity. A restart can cause a short BarkPrint-only gap. Automatic rollback is attempted on pilot failure; journal states report whether restoration was verified. Manual restore remains possible after a successful pilot. No ongoing automatic rollback after verified pilot completion.
5. Confirm remotely via read-only health and review progress. Never infer identity or evidentiary readiness from model confidence alone.

The original parallel wrapper, v0.4 model and history remain available for recovery/comparison. Standalone detections have a separate block log and are not v0.4 disagreements. Existing review methods remain; new standalone strong clips can populate suggested reviews. Independent periodic audits run regardless of predictions. Existing inventory bounds (32 recent runs, 64 MiB aggregate and 32 MiB per run) remain: old recordings are not deleted but bounded indexes can omit them. Evidence retention and Apple settings are not modified. Existing diagnostic tool catalog stays unchanged; client-side availability of individual reads depends on connector discovery.

## Tests

The 33 Python tests and synthetic mobile interaction test passed with the pinned RC17 management_web.py. They cover synthetic capture/index/audit, scoring failure and rollover, process and plist rollback, LAN approval and connector migration, review provenance and mobile playback/response. Source/manifest reconstruction and JavaScript syntax were also checked. These are not a live macOS hardware test; first live pilot is required.

With Python 3, NumPy and the installed management_web.py (BARKMONITOR_APP points to its directory):
```sh
python -m unittest -q test_rc18_transition test_rc18_connector test_rc18_approval test_rc18_live test_rc16_suggested test_rc16_lan
node test_rc16_mobile.js
```
