# BarkMonitor roadmap — historical v1 acceptance criteria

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

## Current status and roadmap

The original v1 acceptance criteria above are historical requirements, not a statement of current deployment. For the authoritative dated operational snapshot, verified release, active model, open issues and next-production-release freeze, consult [DEVELOPMENT.md on development-history](https://github.com/TokyoWars/BarkMonitor/blob/development-history/DEVELOPMENT.md) and the [mandatory next-release gate](https://github.com/TokyoWars/BarkMonitor/blob/development-history/history/NEXT-PRODUCTION-RELEASE-GATE.md). Do not infer current functionality from old source snapshots or historical plans.
