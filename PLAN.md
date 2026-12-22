# Worklog reporting dashboard

Build a local-first dashboard over the existing journal. Python owns interpretation and accounting; the CLI and a loopback web application consume the same reports. Ship HTML, CSS and JavaScript modules with the package, without external services or a frontend build step. Do not edit observations, run importers on demand, or couple reporting to invoice generation.

## Architecture

- **Matching.** Importers record details without knowing about projects. User-defined projects and tasks claim entries by regular expressions on any of their attributes, so a change applies to past entries. Never show full window titles. An entry has one project; ambiguous matches are settled by precedence or per entry. Tasks can be limited to projects.
- **Sessions.** Union activity across sources and machines, bridge gaps within the grace, and split where the task changes for long enough. Keep idle, measured and inferred time apart. Edits cover a time range and replace detection within it, so they survive new evidence.
- **Storage.** Keep versioned task, session and entry JSON records in a synced `reporting/` sibling of the resolved `activity/` journal, not among observations. Use atomic writes, revisions and conflict detection. Every edit returns what undoes it. Keep derived caches disposable and local. Put projects, sources, timezone, inactivity grace and rounding in config.toml, all editable in the dashboard.
- **Accounting.** Round each session once to the nearest multiple of the configured granularity, optionally disabled. Divide it between projects and local dates by elapsed time so reports reconcile, including DST. Keep unclaimed and excluded time out of the totals. Filter after accounting, not before.
- **Reports.** Support year/month/day and custom ranges, grouping, combined filters and drill-down to entries. Versioned JSON exports identify the period, policy, groupings, stable IDs and actual/rounded seconds. Invoicer can consume monthly exports later; customers, rates and tax stay there.
- **Dashboard.** `worklog gui` binds only to loopback, selects an available port, prints the URL, opens the browser and stops cleanly on interrupt. Protect mutations and serve only bundled assets. Changes apply at once, in the report timezone, with undo instead of previews. Keep the period and filters in the URL.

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
