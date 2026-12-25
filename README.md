# worklog

Collect activity from existing tools in a local, append-only journal. Read raw observations from Python, `jq`, or the CLI, or review estimated work sessions in the reporting dashboard. No database, and no always-running server unless you want the dashboard in the background.

Requires Python 3.11+ on Linux. Run `python3 -m worklog --help` from the checkout, or install the package for the `worklog` command. There are no third-party runtime dependencies.

## Install from a checkout

```sh
git clone REPOSITORY_URL worklog
cd worklog
./install.sh
```

Run as your own user. The Bash installer writes `~/bin/worklog` and three systemd user units without root or pip. Add `~/bin` to `PATH` if necessary (`fish_add_path ~/bin` in fish). Keep the checkout in place: the launcher uses it directly, so `git pull --ff-only` updates the code. A dashboard running in the background needs a restart afterwards. Rerun the installer if you move the checkout or change the units. `--force` permits replacing an existing launcher or modified units, not your configuration.

On first setup, the installer offers sources detected at their default paths or by the presence of an ActivityWatch server executable, and asks for the directory of your Git repositories. It preserves an existing `config.toml`. All prompts default to no; noninteractive installs don't enable sources or start any unit.

**Before starting the timer on another machine**, check that its hostname is unique and set up synchronization of `activity/` (see [Storage](#storage)). To reuse settings, copy `config.toml` and `tasks.toml` before installation and disable sources not available locally. Never copy checkpoints between machines.

The optional timer imports every five minutes and catches up after missed runs. To preview before enabling it, decline the timer prompt, then run:

```sh
worklog import --dry-run
systemctl --user enable --now worklog-import.timer
systemctl --user list-timers worklog-import.timer
journalctl --user -u worklog-import.service
```

Stop scheduled imports with `systemctl --user disable --now worklog-import.timer`. Without a user manager, run `worklog import` manually or with another scheduler.

## Try it

`worklog import SOURCE` polls just that source, even if it is disabled for automatic imports. It uses saved settings or the source's built-in defaults. Try it without writing anything:

```sh
python3 -m worklog import fish --dry-run
```

A bare `worklog import` (including the timer) polls only **automatic** sources. With none selected, it does nothing. To configure automatic imports:

```sh
python3 -m worklog config claude enabled=true
python3 -m worklog config pi path=~/other/sessions enabled=true
python3 -m worklog sources            # automatic or manual
python3 -m worklog import --dry-run   # read and validate, preview counts
python3 -m worklog import
python3 -m worklog status
python3 -m worklog events --date 2026-03-01 --source claude --json
```

`worklog config SOURCE` shows the settings saved in `[source.SOURCE]` in `~/.config/worklog/config.toml`. Add `KEY=VALUE` arguments to edit them. New profiles start with `enabled = false` unless specified. Editing an existing profile keeps its selection. A section without `enabled` counts as automatic. Relative paths are saved as absolute paths.

`worklog disable pi` and `worklog enable pi` only set `enabled = false` or `true` on an existing profile. They never add or remove a profile, poll a source, or reset its checkpoint. Manual and automatic imports share the same checkpoint.

To poll an API less often, run `worklog config github interval=12h`. This sets `interval = "12h"` in `[source.github]`. Use a positive whole number followed by `s`, `m`, `h`, or `d`; omit the setting to poll on every automatic run. The timer still runs every five minutes, but skips a source until its interval has elapsed since the last attempt, even if that attempt failed. `worklog import github` polls immediately and restarts the interval. Dry runs don't change the timing: a bare dry run skips sources that aren't due, and a named dry run previews immediately.

Importer and journal commands support `--json` for JSON Lines on stdout. Errors go to stderr. Import exits nonzero if any importer failed, after trying the others. Run it manually or from a scheduler. A missed run delays collection only while the upstream history is retained.

After an update which records more, the next import of a source replays its retained history once to add the new details to old entries. **Update all machines sharing a journal and config together**: older versions reject both. Use `worklog import fish --rescan --dry-run` to preview replaying a named source from the start of its retained history. Omit `--dry-run` to import. A rescan ignores the saved checkpoint for that run without deleting old observations. Unchanged event IDs are deduplicated; if IDs changed, both versions can remain.

## Filtering events

```sh
worklog events --date 2026 --type 'git.*' --project example
worklog events --date 2026-11 --source pi --source claude
worklog events --date 2026-11-12 --machine laptop --program make
worklog events --after 2026-11-12T09:00+01:00 --before 2026-11-12T17:00+01:00
worklog events --category browser --where 'data.title=*example*' --json
```

Filters apply to the observation's **start**, not its duration. `--date` accepts a UTC year, month or day. `--after` includes its boundary; `--before` excludes it. Both accept ISO dates (midnight) or timestamps, defaulting to UTC. You can combine all three.

Use `--source`, `--type`, `--machine`, `--project`, `--branch`, `--device`, `--cwd`, `--program` or `--category` for case-sensitive matches. Quote shell patterns like `'agent.*'`. Repeat a field to match any of its patterns; different fields must all match. `--where FIELD=PATTERN` also supports dotted metadata paths and matches any member of a list. Missing fields never match. Use `--json` to inspect the available fields.

## Reporting dashboard

Run `worklog gui` to open the dashboard. It prints a loopback URL and opens it in your browser. Use `--no-browser` to open the URL yourself, `--port PORT` to choose a port, and Ctrl+C to stop the server. Reports read existing journal data; they do not run importers or rewrite observations.

To keep it running at <http://127.0.0.1:8766/>, enable the user service, and restart it after updating the code:

```sh
systemctl --user enable --now worklog-gui.service
systemctl --user restart worklog-gui.service
```

The dashboard has no login: any local user who can reach the port can read and edit your reports.

- **Projects** are the tasks at the top. They claim activity by regular expressions on its attributes, such as a branch, directory, command or window title. Any one match is enough. See [Tasks](#tasks). With no projects yet, the dashboard suggests some from recent activity.
- **Tasks** divide the work on a project, and can be divided further. Click the label of a session to choose one, starting from the task which it is on if that has others below it, or type to find or create one, then optionally which attributes of that work should detect the task from now on. They also claim activity for its project, except for branches, worktrees and files. A branch is usually the best one; the report of a project, or of a task with subtasks, lists those in the period which are not assigned any further. Choose **No task** on any level to stay there, or at the top if the session was not work on the project at all. If nothing else in the session is work either, that excludes it, and offers to never count its app, directory or other attributes again. **No task at all** does so for a session with several projects, and **Count again** reverses it. Until the task of a session is settled, **Exclude** says that it was not work on that project without asking anything, which excludes the session if nothing else in it is work. To divide a task, use **+** next to its name in the report, **+ New task** below others in the sidebar, or **Part of** in the settings of an existing one, which also moves a task to or from the top level. With a mouse, you can also drag a task in the sidebar onto another one, or onto **+ New task** in a section. Dropping it below the list moves it to the top level, once you saved its settings: its rules then match everywhere, so check what it shares with others.
- Use **+ Rule** to pick a suggestion from recent unclaimed activity when available, or choose an attribute and search recorded values or type your own regex. Picking a recorded value escapes it and matches it exactly, except that directory rules include subdirectories and window title rules match substrings. Typed regexes are used unchanged: `parser` matches anywhere, `^parser` only at the start.
- The sidebar lists all tasks, and what has **No task**, which is everything that does not count as work: **Unassigned** if nothing decided that yet, or **Not work** if you or your rules did. The page of the latter also has those rules, to edit them or add others with **+ Rule**. All are listed with their hours in the selected period. **Show archived** also lists those which you archived in their settings, to restore them there. Drag its edge to resize it. On narrow screens, use **Jump to…** instead. Choose one to open its report. The title shows where you are: click a name in it to go there, the last one to edit it, or **+** to add a task below it. The report of a project or task covers everything below it. **No task** in its charts is what is on none of the tasks below it.
- A **⚠** after a project means that some of its activity, from any time, also matches another project. Click it to see which patterns of both match, and choose which one wins. The project settings show the choice for as long as both match, so you can change it later.
- **All tasks**, behind the logo, covers one period, which you choose above its title. Filters are on the right. They stay in place for whichever project or task you open, and apply to the hours in the sidebar, until you **Clear** them. Click a chart column to open that day, month or year. A single day is divided by hour. It is divided by project, or by the tasks below the one you are on. Its height is the elapsed time, and colors side by side were worked on at the same time. The pie chart divides the same time by task, source, machine, repository or branch. Click a task in it to open it, or anything else to filter by it.
- Each day in **Sessions** has its own timeline and selection. The timeline stacks the colors of projects you worked on at the same time. Click a row or timeline segment to see its evidence. Click a preview under **Messages** to read all of it. **Activity** combines what looks the same, and sorts it by how much it says about the work: commits and the like, then windows and pages which match a task, then those which do not, and last what says nothing, such as `cd` or a bare app name. Among similar ones, the highlighted task comes first, then other matches, then entries with more details. This does not affect any time. **Timeline** has everything recorded, in order. **Why this task**, under **Details**, lists the rules which detected its task, or else its project, and what they matched; click the task to edit them. What they matched is highlighted, starting with the task which needs a decision. **Highlight** does so for another one. Long runs of other activity in between are folded. Drag across rows or along the timeline, or Shift-click, to select a range. Ctrl-click (Cmd-click on Mac) toggles individual sessions. The amber arrows next to a day select the previous or next session to review, on any day shown.
- Use **Split** for one session or **Merge** for consecutive sessions, or **No task** if several were not work. Merge includes the time between sessions. In the Split dialog, choose a previous join to restore its boundary and gap. If a session has several projects, **+N more** in its evidence shows the task of each. Click a session's time in its evidence to adjust it. **New** adds a session on that day. Use **Undo** after saving to reverse the edit, or **Back to automatic** under **Details** to reset a session later.
- **Parallel work** counts for every project, task and subtask it belongs to, so the total can exceed the elapsed time below it. See [Accounting](docs/reporting.md#accounting).
- Sessions which need a decision are highlighted: those with several possible tasks or projects, those on a project or task with subtasks but on none of them, and those outside all projects, which never count as work. Any of them can also stay where it is, by hand. The sidebar counts them for each project and task in the period, and the calendar above the title marks their days. **Assign all…** next to a date decides all of them on that day at once.
- **Settings** has the timezone, rounding, how finely parallel work is counted, the gap which ends a session, how early it starts, what is never counted, and the sources to import. It edits the same `config.toml` and keeps your comments.

To export a summary as JSON:

```sh
worklog report --date 2026-06 --group-by task --json
```

The export is one versioned JSON object, not JSON Lines. See [Reporting details](docs/reporting.md) for what the numbers mean, the export fields, and how to share reporting records between machines.

## MCP for agents

Run `worklog mcp` as a local stdio server to review reports and edit tasks, projects and sessions from an MCP client. See [MCP setup and review workflow](docs/mcp.md), including read-only mode and what activity data the client can see.

## Tasks

Tasks at all levels are in `~/.config/worklog/tasks.toml`. The dashboard keeps your comments when it edits it.

```toml
[website]
name = "Website"
match = 'website|example\.org'  # any attribute of any source
branch = '^web-'                # this attribute of any source
git.component = '^frontend'     # this attribute of one source
fish.command = '^npm run'       # the program and its arguments
over = ["server"]               # wins if both match, or share time

[redesign]
parent = "website"              # a task of the project above
name = "Redesign"
branch = '^redesign'
```

Patterns are Python regular expressions which match anywhere in a value and ignore case. Use a list for several. An attribute is the name shown by `worklog events --json`, without `data.`; directories in the home directory start with `~`. Changes apply to everything already recorded. See [Projects and tasks](docs/reporting.md#projects-and-tasks) for how matches are settled.

## What is recorded

The journal contains **shell command lines, prompts, commit subjects, forge comments, file names, chosen web pages and full window titles**, and is meant to be synced between your machines. Likely passwords and tokens in commands and prompts are replaced with `***`, but this only catches the usual forms. Disable a source, or use a separate, unsynced journal, if that is too much.

Reports only show the parts of a window title matched by a project, a task or `window_title`. The dashboard shows the full title in the evidence of a session, but only if the window counts for a task. It is never available over MCP.

See [Sources](docs/sources.md) for what each source records and how to set it up, including API tokens.

## Storage

```text
~/.local/share/worklog/
├── activity/<hostname>/<YYYY-MM-DD>   UTC start date, one JSON object per line
├── reporting/{tasks,sessions,entries}/  tasks, and edits to sessions and entries
├── state/<importer>.json               private checkpoint and poll status
└── import.lock                         local writer lock
```

`XDG_CONFIG_HOME` and `XDG_DATA_HOME` override the respective base directories. Sync `activity/` and, if sharing tasks and edits, `reporting/`, `config.toml` and `tasks.toml`. Either directory can be a symlink into a synced one. Keep checkpoints, locks and credentials local. Each journal writer needs a unique hostname. `events` reads all machines, collapses duplicate observations and duration updates, and sorts by timestamp. `--source` selects the observation's producer, not necessarily its importer.

## Development

Run `python3 -m unittest -v`. Tests use synthetic inputs and temporary data directories. Code in a linked Git worktree refuses to write anything outside the directory in `WORKLOG_WRITABLE`, to protect your real data during development. See the [importer contract](docs/data-model.md#adding-an-importer).
