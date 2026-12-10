# BarkMonitor v1

## Release acceptance criteria
- One unified dashboard and continuous local recording review.
- Printable daily evidence summaries and verified evidence exports.
- Persistent tunnel with locally managed credentials.
- Locally approved, verified application updates with rollback; routine updates must not require terminal commands or manual archive extraction.
- Independent validation before any filtering policy affects capture.

## Safety and privacy
- Keep original recordings, evidence logs, training data, and credentials out of Git.
- Never delete or modify original evidence through the management interface.
- Keep AI estimates separate from human-confirmed observations; candidate episode spans are not verified barking duration.
- Preserve the existing recorder during management and dashboard updates wherever possible.

## Current status
The current production installation remains unchanged. Automatic review and printable daily summaries have development implementations but have not been deployed. Repository-backed updates, persistent tunnel startup, unified dashboard integration, and full evidence export require implementation and acceptance testing. This document is not a release or deployment authorization.
