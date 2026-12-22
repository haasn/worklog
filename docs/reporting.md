# Reporting details

See the [dashboard quick start](../README.md#reporting-dashboard) for the controls. Reports estimate work from existing journal evidence; they cannot tell whether you were working when nothing was recorded or whether all recorded activity was work.

## Evidence and accounting

- A recorded duration can support measured time. An isolated point such as a commit or forge action contributes no duration. Compatible observations with a shared identity (such as a session, directory or forge item) can bridge a gap up to the inactivity grace. Time proximity alone does not establish a match. Nearby desktop, editor and shell evidence can appear in the inspector as context without assigning time to a task.
- Recorded desktop idle clips measured time and prevents automatic gap bridging on that machine. Desktop active time is context unless a task rule matches it. Missing idle data is not proof of activity. Manual boundary changes or merges can add time the journal did not measure; preview the effect before saving.
- Overlapping time across sources and machines counts once. Rules that match different tasks can make the same time conflicting; a manual assignment or exclusion overrides rules, but conflicting manual decisions still need review. The inspector separates measured time from the actual session duration, which can include inferred gaps or manual adjustments.
- Defaults are a `10m` inactivity grace, `15m` rounding and the system IANA timezone if detectable (otherwise UTC). Round each consolidated session up once; `0m` disables rounding. Reports apportion actual and rounded seconds by elapsed time across local dates, including midnight and daylight saving transitions. Timeline and drill-down show whole sessions, so their durations can exceed a particular summary slice.
- Grouping and filtering happen after accounting. The task filter selects the assigned task; raw filters must all match the same evidence observation and select the whole session, not just that observation's time. Raw grouping uses all session evidence: missing labels are `null` and differing labels are `(multiple)`, so time is not counted once per source or label. Evidence and session counts are not additive across rows.

## JSON summaries

The dashboard download and `worklog report --json` use the same schema for the same query. The CLI defaults to the current month in the report timezone and groups by `task`. Use `--date YYYY`, `YYYY-MM`, `YYYY-MM-DD` or `all`, or give local date bounds with `--after` (inclusive) and `--before` (exclusive). Group by one or more of `year`, `month`, `day`, `task`, `project`, `branch`, `repository`, `source` and `machine`. Use `--task ID` for an exact task and `--where FIELD=PATTERN` for case-sensitive evidence filters, including `type` and `data.*` fields not exposed in the dashboard filters.

The export is a summary, not an evidence dump or an invoice. In version 1:

- `period` contains `start`, `end_exclusive` and `timezone`; an open bound is `null`. `policy` contains the timezone, inactivity grace and rounding used, and `group_by` names the grouping dimensions.
- Each entry in `rows` contains its `group` labels, `actual_seconds`, `rounded_seconds`, `session_count` and `session_ids` for drill-down. With task grouping, `task_id` is the stable ID independent of the task name (or `null` for unassigned work). A session can appear in multiple calendar rows.
- `totals` includes actual and rounded seconds for assigned **and unassigned** work. `unassigned_seconds`, `conflict_seconds` and `excluded_seconds` are actual elapsed time. Conflict and excluded time are not in the work totals or rows. `unresolved_seconds` is unassigned plus conflict time. Zero-duration points can appear in Review or Timeline without contributing any time or summary rows. Seconds may be fractional; dashboard duration labels are for display.

## Storage and sync

Worklog stores tasks, rules and decisions as versioned JSON files under `reporting/`, a sibling of the **resolved** `activity/` directory. If `activity/` is a symlink into a synced directory, look for `reporting/` next to its target. Sync both directories to share evidence and classification, including deletion records. Do not edit the same record on different machines before changes sync: saves use atomic writes and revision checks, but they do not merge concurrent sync edits. If a sync tool leaves a renamed JSON conflict copy, resolve it before reloading the report.

The policy is local in `[report]` in `~/.config/worklog/config.toml` (or under `$XDG_CONFIG_HOME`). Use the same policy on all machines to produce matching reports from the same synchronized inputs. The reporting cache is in memory and rebuilds from the journal, records and policy; there is no derived data to sync.
