# Reporting details

See the [dashboard quick start](../README.md#reporting-dashboard) for the controls. Reports estimate work from existing journal evidence; they cannot tell whether you were working when nothing was recorded or whether all recorded activity was work.

## Evidence and accounting

- A recorded duration can support measured time. An isolated point such as a commit or forge action contributes no duration. Compatible observations with a shared identity (such as a session, directory or forge item) can bridge a gap up to the inactivity grace. Time proximity alone does not establish a match. Nearby desktop, editor and shell evidence can appear in the inspector as context without assigning time to a task.
- Recorded desktop idle clips measured time and prevents automatic gap bridging on that machine. Desktop active time is context unless a task rule matches it. Missing idle data is not proof of activity. Manual boundary changes or merges can add time the journal did not measure; preview the effect before saving.
- Overlapping time across sources and machines counts once. Rules that match different tasks can make the same time conflicting; a manual assignment or exclusion overrides rules, but conflicting manual decisions still need review. The inspector separates measured time from the actual session duration, which can include inferred gaps or manual adjustments.
- Defaults are a `10m` inactivity grace, `15m` rounding and the system IANA timezone if detectable (otherwise UTC). Round each consolidated session once to the nearest increment, with halves rounding up, so sessions shorter than half an increment count as zero; `0m` disables rounding. Reports apportion actual and rounded seconds by elapsed time across local dates, including midnight and daylight saving transitions. Timeline and drill-down show whole sessions, so their durations can exceed a particular summary slice.
- Grouping and filtering happen after accounting. The task filter selects the assigned task. Grouping by evidence fields uses all session evidence: missing labels are `null` and differing labels are `(multiple)`, so time is not counted once per source or label. Evidence and session counts are not additive across rows.

## Projects and selectors

The **Projects** sidebar shows only the projects you add. Click **+ New** to search detected names from the whole journal, not just the applied period. Selecting a name adds it to the synced sidebar and applies an exact scope to the report and **Tasks & rules**. Removing a shortcut leaves evidence, tasks and rules intact and returns to **All projects** if that shortcut was active. **All projects** includes unlisted projects and clears the project scope without resetting the other filters.

In **Filters**, a typed project name resolves to a known name when possible; otherwise use a case-sensitive substring or glob to search project names. Filter and rule suggestions do not depend on the sidebar list.

A report uses an observation's recorded project first. Otherwise, it looks for the deepest path component in `data.cwd` or `data.directory` that matches a project seen by the Git importer. For Pi and Claude it can fall back to the directory basename; it can also use the final component of `data.repository`. Those fallback names do not by themselves establish a shared identity for bridging gaps. Inferred projects are used in reports and rules without changing the original observations.

Filters and rules support project, branch, repository (an alias for `data.repository`), source, machine, event type and dotted `data.*` keys. Choose observed values for exact matches, including values containing wildcard characters, or type case-sensitive globs. Suggestions come from the full journal. Values other than project names narrow to the current scope or, in a rule, to the task's project or project selector. Suggestions are not exhaustive; you can type keys and values that aren't listed. For list fields, any scalar member can match. All evidence selectors in a filter or rule must match the **same observation**. A report filter selects the whole accounted session, not just the matching observation's time.

Rules for a task with a project also require that exact report project, even without a project selector in the rule. A task without a project adds no such restriction. Rules can have optional local date bounds with an exclusive end. Archiving a task does not stop its rules; end-date or remove them to stop future matches.

## Review and edits

Use **Create rule** on an unassigned or conflicting session to prefill selectors from its evidence. Choose a task in the evidence's project (or a task without a project if the evidence has none), or create one before saving the rule. Review the selectors: a saved rule can classify other matching activity too.

Use **Resolve** (or **Correct session** in the inspector) for a manual assignment, exclusion, split, boundary adjustment or merge. Corrections use UTC timestamps and journal evidence; merge only offers sessions in the applied report. **Decision history** includes stale decisions and lets you undo saved decisions. With a project scope applied, it shows decisions anchored to evidence in the displayed sessions.

**Preview changes** is optional for rules and decisions: it compares the draft with the last applied report without saving. Settings save on leaving a field or pressing Enter, then refresh the report. Use the confirmation notice's **Undo** to restore the previous policy.

## JSON summaries

The dashboard download and `worklog report --json` use the same schema for the same query. The CLI defaults to the current month in the report timezone and groups by `task`. Use `--date YYYY`, `YYYY-MM`, `YYYY-MM-DD` or `all`, or give local date bounds with `--after` (inclusive) and `--before` (exclusive). Group by one or more of `year`, `month`, `day`, `task`, `project`, `branch`, `repository`, `source` and `machine`. Use `--task ID` for an exact task and `--where FIELD=PATTERN` for case-sensitive evidence filters. Unlike the dashboard's Project search, `--where project=PATTERN` always treats the input as a glob.

The export is a summary, not an evidence dump or an invoice. In version 1:

- `period` contains `start`, `end_exclusive` and `timezone`; an open bound is `null`. `policy` contains the timezone, inactivity grace and rounding used, and `group_by` names the grouping dimensions.
- Each entry in `rows` contains its `group` labels, `actual_seconds`, `rounded_seconds`, `session_count` and `session_ids` for drill-down. With task grouping, `task_id` is the stable ID independent of the task name (or `null` for unassigned work). A session can appear in multiple calendar rows.
- `totals` includes actual and rounded seconds for assigned **and unassigned** work. `unassigned_seconds`, `conflict_seconds` and `excluded_seconds` are actual elapsed time. Conflict and excluded time are not in the work totals or rows. `unresolved_seconds` is unassigned plus conflict time. Zero-duration points can appear in Review or Timeline without contributing any time or summary rows; both hide sessions that round to zero by default. Seconds may be fractional; dashboard duration labels are for display.

## Storage and sync

Worklog stores the curated project list, tasks, rules and decisions as versioned JSON files under `reporting/`, a sibling of the **resolved** `activity/` directory. If `activity/` is a symlink into a synced directory, look for `reporting/` next to its target. Sync both directories to share evidence and reporting records, including deletion records. Do not edit the same record on different machines before changes sync: saves use atomic writes and revision checks, but they do not merge concurrent sync edits. If a sync tool leaves a renamed JSON conflict copy, resolve it before reloading the report.

The policy is local in `[report]` in `~/.config/worklog/config.toml` (or under `$XDG_CONFIG_HOME`). Use the same policy on all machines to produce matching reports from the same synchronized inputs. The reporting cache is in memory and rebuilds from the journal, records and policy; there is no derived data to sync.
