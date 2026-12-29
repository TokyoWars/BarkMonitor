# RC68 maintenance-only authorization

Approved by Golan on December 28, 2026 after the Gen2 shadow-view work. This narrow exception supplements the current production release gate and RC67 maintenance exception. No functional Gen2 activation is authorized by this maintenance scope.

RC68 may be developed and, only after successful integration and acceptance tests, published through the established updater for fixed local read-only recording integrity verification, capture-clock reconciliation, consistent Gen2 snapshot/fence verification, and cross-generation evidence/human-learning protection audit. Anonymized aggregate-only diagnostic reporting is authorized. No arbitrary remote execution, private row transfer, evidence deletion, model/scoring change, recorder interruption, modification of human validations/protection settings, or bypass of applicable local security approval.

Before publication: bind exact RC67 source; verify fixed input scope, completeness/error reporting, privacy, read-only evidence behavior, bounded runtime, failure isolation, rollback, existing supported aggregate readback and user workflow. Maintain normal recording. After publication independently verify runtime and actual aggregate report; a successful synthetic test or selected package is not a completed audit or Gen2 launch.

The five-hour task must prioritize this narrow scope, preserving all other release gates.
