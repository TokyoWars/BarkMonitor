# BarkMonitor / BarkPrint project operating rules

Owner-approved direction, 2026-12-16. Apply these rules to future work in this project, including new chats and releases.

## Delivery priorities
- Accelerate AI-assisted production (Option B). Focus on recognition, independent evaluation, useful incident timelines and evidence collection. Do not delay development for arbitrary sample quotas; collect additional data in parallel.
- Defer cosmetic changes, unnecessary infrastructure, and full repository consolidation that is not required for safe go-live. Preserve the backlog. The slow navigation from Management to Software updates is deferred; the updater itself responds quickly once loaded. Root cause is unconfirmed.
- Prioritize high-information reviews (likely target bark, other dogs, detector disagreement, unfamiliar noise), with a separate random audit and independent holdout. Avoid asking the operator to repeatedly label redundant environmental noise.
- Reuse existing verified models, annotations, recordings and historical reviews where appropriate. Do not repeat successful work unnecessarily. Keep development data separate from independent evaluation.

## Browser-first delivery (mandatory)
- GitHub is the source and release repository. All routine software updates, model training, comparison, activation, rollback, progress and diagnostics must be designed for the existing Management interface, with local operator approval for state-changing operations.
- Do not ask the operator to paste or run Terminal code for routine operations. If the required browser capability does not exist, implement that capability first. An exceptional maintenance/bootstrap or troubleshooting command requires an explanation of the blocker, consideration of browser alternatives and explicit operator approval before providing the command.
- Extend the consolidated application rather than adding separate permanent applications, recorders, listening pages or redundant services. Prefer existing dependencies and simple, reproducible solutions.
- Use GitHub-pinned, integrity-verified releases; stage, test, preserve rollback, and verify actual deployed health. Never publish recordings, personal review data, credentials, or private evidence to GitHub.
- Management must expose candidate model provenance, training progress/results, comparison, approval and rollback. Keep remote diagnostics read-only and bounded; do not introduce arbitrary remote command execution.

## Evidence integrity and AI go-live
- Keep original recordings, timestamps, hashes and review history intact. Preserve evidence hold; no automatic deletion, retention cleanup, suppression or discarded audio.
- Develop and replay offline before locally approved activation. AI-assisted production may classify, prioritize and organize evidence, but must not control whether original audio is preserved. Clearly distinguish unverified AI predictions from human-confirmed evidence.
- Never report training success as independent accuracy. Group overlapping or related audio to avoid leakage; annotations are approximate human observations, not exact event boundaries. Explicitly report insufficient other-dog data, missing holdout, uncertainty, and any gaps.
- Verify recorder health, microphone signal, evidence hold, zero suppression, storage and continuity around changes. Maintain existing hourly evidence protection watch rather than creating duplicate monitoring.
- Use actual environment diagnostics, test results and repository evidence. Distinguish verified facts, assumptions, limitations and pending work. If blocked, investigate simpler alternatives before proposing extra dependencies.

## Current priority
RC8: browser-based AI Management and adoption/verification of the already-trained offline v0.5-dev1 candidate, without unnecessary retraining. Then independent replay/evaluation and locally approved AI-assisted production. No automatic production activation.

## Collaboration and durable source policy
- At each completed milestone or blocker, recommend the next concrete step, explain any decision or trade-off requiring the owner, and ask what the owner wants to do next. Do not silently expand scope. Continue work already explicitly approved without redundant confirmation.
- Commit complete reviewed source and tests for each release to GitHub before publishing the deployment delta; verify the exact source fingerprint against its manifest. Never rely solely on an ephemeral development environment or delta chain.

## Owner-approved trusted LAN management (2026-12-16)
- No username or password for Software updates and AI Management on the directly connected trusted LAN. Keep explicit operator approval and same-origin anti-CSRF checks; no arbitrary remote commands or internet exposure. Anyone on the allowed network has these privileges, not just the owner. RC11 scopes access to the assumed trusted 192.168.1.0/24 segment and the existing 192.168.1.150 dashboard address. Verify actual network isolation; do not allow guest/IoT access or forwarding to these endpoints. Existing evidence settings approval remains local-only. Preserve updater loopback binding, fingerprints, backups and rollback.
