# RC15 — complete frozen candidate replay

This dashboard-only release removes RC14's 120-clip selection cap. It preserves the frozen candidate and reference fingerprints, thresholds, provenance and pre-freeze/training, uncertainty, duplicate and overlap checks. Candidate-triggered shadow-only clips are counted separately as exclusions from the primary replay to avoid selection bias and remain in the disagreement review queue. The existing 20-minute worker timeout and lower-priority execution remain in force. A completed report includes snapshot, selected, evaluated and completeness counts; it is not live recall, identity validation or justification for production activation.

No recorder, shadow wrapper, microphone, connector, model, retention, or suppression changes. Original review data and audio are not modified. Browser-local approval, existing checksum verification and rollback workflow remain required.

Tests: 8 synthetic regression tests (including replay of 149 and 400 eligible synthetic records, old selection prefix parity, exclusions, unchanged thresholds, report consistency and error reporting); full dashboard and pinned-trainer/evaluation compilation; exact reconstruction through updater's actual delta parser verified. On-device deployment and evaluation remain pending local approval.

Next: inspect the complete replay report, then investigate the target-dog misses and separately prioritize detector-disagreement recordings. Preserve an independent holdout before any further training.
