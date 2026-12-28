# BarkMonitor project history and source recovery

The canonical source, tests, release documentation, and exact reconstruction workflow for continued dashboard and model research are on the [development-history branch](https://github.com/TokyoWars/BarkMonitor/tree/development-history).

- [Start here: development workflow](https://github.com/TokyoWars/BarkMonitor/blob/development-history/DEVELOPMENT.md)
- [Release history](https://github.com/TokyoWars/BarkMonitor/blob/development-history/history/RELEASE-HISTORY.md)
- [Exact source index](https://github.com/TokyoWars/BarkMonitor/blob/development-history/history/release-index.json)
- [Mandatory next-production-release gate](https://github.com/TokyoWars/BarkMonitor/blob/development-history/history/NEXT-PRODUCTION-RELEASE-GATE.md)
- [Repository branch roles and audit](https://github.com/TokyoWars/BarkMonitor/blob/development-history/history/BRANCH-REGISTER.md)
- [Release gates](https://github.com/TokyoWars/BarkMonitor/blob/development-history/BarkMonitor-Release-Gates.md)

The separate `dashboard-releases` branch is the production update channel; only its tested manifest selects software, not old source or documentation stored alongside it. GitHub is the source of truth for project source/test files and release records; future development must recover from the repository rather than requesting another source ZIP from the owner. Audio/evidence, human review history, credentials, and protected predictions remain private to the local system. The December 28 user-directed release freeze takes precedence over previous dashboard-only release authorization. Only published, tested and fully gate-compliant successors may be deployed; model promotion is a separate validation decision.
