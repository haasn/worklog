# Reporting details

See the [dashboard quick start](../README.md#reporting-dashboard) for the controls. Reports estimate work from existing journal evidence; they cannot tell whether you were working when nothing was recorded or whether all recorded activity was work.

## Projects and tasks

A project is a `[project.ID]` table in `config.toml`, with an optional `name`, `color`, `archived` and `over`. Everything else is a pattern: `match` for any attribute, `ATTRIBUTE` for one, or `SOURCE.ATTRIBUTE` for one attribute of one source. **Any** match is enough. The attributes are `project`, `branch`, `repository`, `machine`, `source`, `type` and every `data.*` key without that prefix, as well as `window_title`, `window_id` for the app, and `fish.command` for a whole command line. `match` leaves out the source, type and machine.

Tasks have the same patterns, but the dashboard stores them as records.

- A match of free text only (window titles, command lines, prompts, subjects and titles) gives way to any other match. A prompt can mention another project.

- An entry belongs to one project. If several match equally well, choose which one wins, either always (`over`) or only for some entries.
- A session has one task but can involve several projects. A task can be linked to any number of projects, and then only matches within them.
- The ID of a project identifies it in tasks and edits. Change the `name` instead of the ID to rename one.
- Archived projects and tasks are no longer offered, but still match.

The detected project (`project`) is the one recorded with the observation. Otherwise it is the deepest component of `data.cwd` or `data.directory` which is a project seen by the Git importer, then the directory name for Pi and Claude, then the last component of `data.repository`.

## Sessions

- A session ends after a gap longer than the inactivity grace, or once activity moves to another task, or outside all projects, for 15 minutes. Work without a task also ends once it moves to another project for that long. Shorter switches stay in the session, and so does unmatched activity of less than 30 minutes between matches of the same task or project. Tasks which overlap or alternate for 15 minutes conflict until you choose one.
- Opening a session within a project shows its agent prompts in full, as recorded. Outside your projects, they are only listed shortened among the other entries.
- Overlapping activity counts once, across sources and machines. Recorded desktop idle time ends measured activity on that machine; forge events and other single points are unaffected.
- An edited session replaces detection in the time it covers. It keeps growing with matching activity, except at an edge you moved. It is never split automatically. **Back to automatic** drops the edit.
- A session outside all projects without a task is **unclaimed** as a whole. Otherwise, all of its time counts towards its projects.

## Accounting

- Each session is rounded once to the nearest increment, halves rounding up, so sessions shorter than half an increment count as zero. `0m` disables rounding. The defaults are `15m` rounding, a `10m` grace and the system timezone.
- Rounded time is divided by elapsed time between projects and between local dates. Parts of a session therefore need not be multiples of the increment.
- Totals include sessions without a task or with conflicting ones. They leave out excluded sessions, and unclaimed ones unless filtered for.
- The project filter selects the time spent on that project. Any other filter selects whole sessions with a matching entry. Its value is exact, except that a directory includes everything below it and `*` matches anything. Different filters must match the same entry.

## JSON summaries

The dashboard download and `worklog report --json` use the same format. The CLI defaults to the current month grouped by project and task. Use `--date YYYY`, `YYYY-MM`, `YYYY-MM-DD` or `all`, or `--after` (inclusive) and `--before` (exclusive). Group by any of `year`, `month`, `day`, `project`, `task`, `source`, `machine`, `repository` and `branch`. Use `--task` and `--where project=` with a name, an ID or `none`, and `--where FIELD=VALUE` for other attributes.

In version 2:

- `period` contains `start`, `end_exclusive` and `timezone`; an open bound is `null`. `policy` contains the settings used, and `group_by` the grouping.
- Each of the `rows` contains its `group` labels, `actual_seconds`, `rounded_seconds` and `session_count`, along with `project_id` and `task_id` when grouped by those. Missing labels are `null`, and several repositories, sources or machines in one session are `(multiple)`. Time matching several projects has the `project_id` `several`. A session can count in several rows.
- `totals` contains `actual_seconds` and `rounded_seconds`, and the actual `unassigned_seconds` and `conflict_seconds` they include. `excluded_seconds` and `unclaimed_seconds` are separate.

## Storage and sync

Worklog stores tasks, and edits to sessions and entries as versioned JSON files under `reporting/`, a sibling of the **resolved** `activity/` directory. If `activity/` is a symlink into a synced directory, look for `reporting/` next to its target. Sync both directories to share evidence and reporting records, including deletion records. Do not edit the same record on different machines before changes sync: saves use atomic writes and revision checks, but they do not merge concurrent sync edits. If a sync tool leaves a renamed JSON conflict copy, resolve it before reloading the report.

The policy in `[report]` and the projects are in `~/.config/worklog/config.toml` (or under `$XDG_CONFIG_HOME`). Use the same ones on all machines to produce matching reports from the same synchronized inputs. The reporting cache is in memory and rebuilds from the journal, records and config; there is no derived data to sync.
