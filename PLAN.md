# Worklog reporting dashboard

Build a local-first dashboard over the existing journal. Python owns interpretation and accounting; the CLI and a loopback web application consume the same reports. Ship HTML, CSS and JavaScript modules with the package, without external services or a frontend build step. Do not edit observations, run importers on demand, or couple reporting to invoice generation.

## Architecture

- **Evidence → streams.** Read deduplicated journal observations across machines. Group by session, project, branch, repository, directory and forge item. Explain associations and show nearby editor, shell and application activity; proximity alone cannot establish identity. Keep source/ID provenance through every transformation.
- **Tasks and review.** User-defined tasks have stable IDs, names, colors and archival state. Match exact or glob selectors conjunctively per rule, with optional date bounds. Multiple rules may select one task. Explicit decisions override rules. Surface ambiguous matches, unmatched work and stale decisions. Preview bulk changes and allow undo. Anchor corrections to evidence and time ranges, not ephemeral stream positions.
- **Storage.** Keep versioned task, rule and decision JSON records in a synced `reporting/` sibling of the resolved `activity/` journal, not among observations. Use atomic writes, revisions and conflict detection. Keep derived caches disposable and local. Put timezone, inactivity grace and rounding in `[report]` in config.toml. Preserve importer profiles, comments and separate credentials.
- **Sessions.** Distinguish measured durations, point observations and idle evidence. Bridge short compatible gaps under the grace policy; do not turn an isolated API event into a full grace period. Explain inferred boundaries. Union overlaps across sources and machines. Keep conflicting minutes separate until assigned, split or excluded. Count each instant once.
- **Accounting.** Round each consolidated work session once to the nearest multiple of the configured granularity, optionally disabled. Preserve actual, rounded, unassigned, conflicting and excluded time. Allocate across local calendar boundaries deterministically so reports reconcile, including DST. Filter after accounting, not before.
- **Reports.** Support year/month/day and custom ranges, task and raw selector breakdowns (project, branch, repository, source, machine), combined filters and drill-down to evidence. Distinguish overlapping evidence from additive totals. Versioned JSON exports identify the period, policy, groupings, stable task IDs, actual/rounded seconds and unresolved time. Invoicer can consume monthly exports later; customers, rates and tax stay there.
- **Dashboard.** `worklog gui` binds only to loopback, selects an available port, prints the URL, opens the browser and stops cleanly on interrupt. Support `--port` and `--no-browser`. Protect mutations and serve only bundled assets. Overview and timeline lead to an evidence inspector, task/rule editing, ambiguity review, settings and exportable summaries.

## Milestones

- [x] Reporting contracts, policies and configuration.
- [x] Synced tasks, rules and decisions with revision checks.
- [x] Deterministic activity streams and correlations.
- [x] Session inference, overlap resolution, corrections and per-session rounding.
- [x] Shared summary engine, CLI and JSON export.
- [x] Local HTTP server, API and packaged assets.
- [x] Overview, timeline and evidence inspection.
- [x] Task management, rule previews and review workflows.
- [x] Settings previews, summary drill-down and JSON downloads.
- [x] Integration, performance checks and documentation.

Test isolated multi-source journals, branch reuse, concurrent changes, conflicts, manual overrides, midnight and DST, and CLI/browser/export agreement. Measure realistic reads before adding indexing; cache by journal and policy revisions if needed. Validate real data read-only. Direct embedding in invoicer is deferred.
