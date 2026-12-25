# Reporting details

See the [dashboard quick start](../README.md#reporting-dashboard) for the controls. Reports estimate work from existing journal evidence; they cannot tell whether you were working when nothing was recorded or whether all recorded activity was work.

## Projects and tasks

A task is an `[ID]` table in `~/.config/worklog/tasks.toml`, with an optional `name`, `color`, `archived`, `over` and `parent`, the ID of the task which it is part of. One without a `parent` is a project. Everything else is a pattern: `match` for any attribute, `ATTRIBUTE` for one, or `SOURCE.ATTRIBUTE` for one attribute of one source. **Any** match is enough. The attributes are `project`, `branch`, `repository`, `machine`, `source`, `type` and every `data.*` key without that prefix, as well as `window_title`, `window_id` for the app, and `fish.command` for a whole command line. `match` leaves out the source, type and machine.

- A match of free text only (window titles, command lines, prompts, subjects and titles) gives way to any other match. A prompt can mention another project.

- A focused window (browser, editor or terminal) or a visit to a chat (IRCCloud or Slack) only counts for projects and tasks which something else proves during the same uninterrupted work, such as a commit, comment or prompt. A stray tab adds nothing. The same goes for shell commands, as they only mention a project, but they still keep a session going. Other visited pages need such proof as well, except that visits in at least three separate minutes are proof themselves. Agent commands without arguments, such as `/exit`, and pushes to `master` or `main`, which can come from a mirror, are no proof either. Choosing a project for an entry, or a task for a session, is. An edited session needs its own.
- A prompt without a task gets the one of the closest prompt in the same conversation and project, up to 8 hours before or after it. That also wins over a task which only its text matches, but not over its branch, worktree or directory. Choosing a task for a session does the same for the conversations in it, so one choice is often enough for all of a conversation, except for other sessions which you edited. A prompt from outside any project, such as your home directory, gets the project in the same way, unless that is excluded.
- An entry belongs to one project. If several match equally well, choose which one wins, either always (`over`) or only for some entries. With `over`, it also gets all of the time which both share, see [Accounting](#accounting).
- A session is divided into parts, one for each task within a project. A task belongs to one project (`parent`). Activity which no project matches counts for the project of a task matching it, except by its branch, worktree or files, as the same names are used in other repositories. Otherwise, a task only matches within its project. It can also claim work from other projects (`over`), which then counts for its own project instead, unless only free text matches the task or you chose the project of the entry. Tasks of a deleted project stop matching until you choose another one.
- A task can be a subtask of another one, at any depth. It belongs to the project of its parent and claims work from the same projects. A task with subtasks only gets what no other task matches equally well, so it can match branches in general while its subtasks match single ones. Deleting a task moves its subtasks to its parent.
- Moving a task keeps its subtasks, its patterns and the sessions assigned to it. Its branches, worktrees and files then match within its new project, or everywhere at the top. What you chose for the work on a project still applies to it as part of another one, but a choice for all work on a project no longer covers a task moved out of it. `over` only applies to projects, and is kept for when the other one is at the top again.
- The ID of a task identifies it in others and in edits. Change the `name` instead of the ID to rename one.
- Archived projects and tasks still match, but the sidebar and **Jump to…** hide them unless already selected.

An `[exclude]` table has the same patterns, for activity which is not work, such as `cwd = '^~/dev/foo(/|$)'`. It only counts towards the excluded time, along with unmatched activity around it. It wins over projects, unless only free text matches it and something else matches a project. While other work is going on, that gets the time instead. A focused window needs no other evidence to be excluded. Choosing a project for an entry by hand, or a task for a session with nothing else in it, makes it count again.

The detected project (`project`) is the one recorded with the observation. Otherwise it is the deepest component of `data.cwd` or `data.directory` which is a project seen by the Git importer, then the directory name for Pi and Claude, then the last component of `data.repository`.

## Sessions

- A session ends after a gap longer than the inactivity grace, or once activity moves to another task, or outside all projects, for 15 minutes. Work without a task also ends once it moves to another project for that long. Shorter switches stay in the session, and so does unmatched activity of less than 30 minutes between matches of the same task or project, even if the task differs, unless it includes a prompt or commit from outside all projects. The same goes for commands and other unmatched actions before the first or after the last match.
- Agent prompts are shown only for sessions in a project, both in the dashboard and over MCP. Patterns still match hidden prompts.
- `lead_in` starts a detected session up to that much before its first activity, as most sources only record when something was finished. It never overlaps another session or recorded idle time. A gap of up to that much more than the inactivity grace does not end a session if the same task continues after it, or the same project without a task, unless some of the gap was recorded as idle.
- Overlapping activity counts once, across sources and machines. Recorded desktop idle time ends measured activity on that machine; forge events and other single points are unaffected.
- An edited session replaces detection in the time it covers. It keeps growing with matching activity, or while most of the time goes to the same project and task, except at an edge you moved. It is never split automatically. **Back to automatic** drops the edit.
- Splitting at a saved join restores the previous boundary and any gap. Previously automatic sessions are detected again from current activity and rules; previously edited sessions are restored from their saved records. For older merges without join history, **Split** only divides the session at a time you choose.
- Work without a task belongs to the previous task of its project in the session, or else to the next one. Only entries which match several tasks conflict until you choose one.
- Choosing a task for a part applies to all work on that project in the session. If the session has a single project, or the edit does not name one, it applies to the part of the task's project, or to the whole session if there is none. A task of another project moves the part there. Choosing a project itself says that the part belongs to none of its tasks.
- Ignoring a project in a session means that nothing in it counts as work on that project. Its time goes to the other projects of the session, or is unclaimed if there are none. Choosing a task of that project counts it again. Ignoring `none` in a session outside all projects says that it is not work, whatever matches it later.
- A session outside all projects is **unclaimed** as a whole. Otherwise, all of its time counts towards its parts.
- A session needs review if one of its parts has several candidates, or is on a project or task which other tasks divide further, apart from archived ones. So does an unclaimed one. Choosing by hand settles it, also for a project, a task with subtasks or `none`. Sessions which round to zero never need review.

## Accounting

- A session is divided into blocks from its start. A part gets every block in which any of its entries match, so parallel work counts for each part, except for projects which another one in the same block wins over (`over`). Evidence which proves nothing by itself does not win. Blocks without a match are divided in proportion. For example, if 2 blocks match A, 5 match B, 3 match both and others neither, A gets 50% of the session and B 80%.
- Work in the background only counts where something was recorded.
- Entries matching several projects or tasks only count as such in blocks without a clear match.
- Each part is rounded to the nearest increment, halves rounding up. If all parts of a session round to zero, the longest gets the rounded time of the whole session. `0m` disables rounding. The defaults are `5m` blocks (`block`), `15m` rounding, a `10m` grace, no `lead_in` and the system timezone.
- The time of a task is that of its subtasks and of the work on none of them. Parallel work on several subtasks counts for each, as it does for tasks and projects.
- Rounded time is divided by elapsed time between local dates. Parts of a session therefore need not be multiples of the increment.
- Totals include sessions without a task or with conflicting ones. They leave out excluded sessions and activity, and unclaimed sessions, unless filtered for with `project=none`.
- The project and task filters select matching parts, and those of a task include its subtasks. `subtask=none` only selects work directly on the task, or else on a project. Any other filter selects whole sessions with a matching entry. Its value is exact, except that a directory includes everything below it and `*` matches anything. Different filters must match the same entry.

## JSON summaries

`worklog report --json` defaults to the current month grouped by project and task. Use `--date YYYY`, `YYYY-MM`, `YYYY-MM-DD` or `all`, or `--after` (inclusive) and `--before` (exclusive). Group by any of `year`, `month`, `day`, `project`, `task`, `subtask`, `source`, `machine`, `repository` and `branch`. Work is grouped by the `task` just below the selected one, or else below the project, and `subtask` is the most specific one below that. Use `--task` with a name, an ID, `none`, or a path such as `Project/Task`, which can also be a project. Use `--where project=` with a name or an ID, or `none` for what does not count as work, which is either `unclaimed` or `excluded` if a choice or rule says so, and `--where FIELD=VALUE` for other attributes.

In version 4:

- `period` contains `start`, `end_exclusive` and `timezone`; an open bound is `null`. `policy` contains the settings used, and `group_by` the grouping.
- Each of the `rows` contains its `group` labels, `actual_seconds`, `rounded_seconds` and `session_count`, along with `project_id`, `task_id` and `subtask_id` when grouped by those. Rows can add up to more than the elapsed time. Missing labels are `null`, and several repositories, sources or machines in one session are `(multiple)`. Time matching several projects has the `project_id` `several`. A session can count in several rows.
- `totals` contains `actual_seconds` and `rounded_seconds`, `elapsed_seconds` which counts parallel work once, and the actual `unassigned_seconds` and `conflict_seconds` they include. `excluded_seconds` and `unclaimed_seconds` are separate.

## Storage and sync

Worklog stores edits to sessions and entries as versioned JSON files under `~/.local/share/worklog/reporting/`, next to `activity/`. Sync both directories, or make them symlinks into a synced one, to share evidence and reporting records, including deletion records. Do not edit the same record on different machines before changes sync: saves use atomic writes and revision checks, but they do not merge concurrent sync edits. If a sync tool leaves a renamed JSON conflict copy, resolve it before reloading the report.

The policy in `[report]` and `[exclude]` are in `~/.config/worklog/config.toml` (or under `$XDG_CONFIG_HOME`), and the tasks in `tasks.toml` next to it. Earlier versions had `[project.ID]` tables in `config.toml` and tasks as JSON records. Update every machine which shares these files, as older versions do not see `tasks.toml`. Use the same ones on all machines to produce matching reports from the same synchronized inputs. The reporting cache is in memory and rebuilds from the journal, records and config; there is no derived data to sync.
