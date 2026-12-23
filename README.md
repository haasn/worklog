# worklog

Collect activity from existing tools in a local, append-only journal. Read raw observations from Python, `jq`, or the CLI, or review estimated work sessions in the reporting dashboard. No database, and no always-running server unless you want the dashboard in the background.

Requires Python 3.11+ on Linux. Run `python3 -m worklog --help` from the checkout, or install the package for the `worklog` command. There are no third-party runtime dependencies.

## Install from a checkout

```sh
git clone REPOSITORY_URL ~/dev/worklog
cd ~/dev/worklog
./install.sh
```

Run as your own user. The Bash installer writes `~/bin/worklog` and three systemd user units without root or pip. Add `~/bin` to `PATH` if necessary (`fish_add_path ~/bin` in fish). Keep the checkout in place: the launcher uses it directly, so `git pull --ff-only` updates the code. A dashboard running in the background needs a restart afterwards. Rerun the installer if you move the checkout or change the units. `--force` permits replacing an existing launcher or modified units, not your configuration.

On first setup, the installer offers sources detected at their default paths or by the presence of an ActivityWatch server executable. It preserves an existing `config.toml`. All prompts default to no; noninteractive installs don't enable sources or start any unit.

**Before starting the timer on another machine**, check that its hostname is unique and set up synchronization of `activity/` (see [Storage](#storage)). To reuse settings, copy `config.toml` before installation and disable sources not available locally. Never copy checkpoints between machines.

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

`worklog config SOURCE` shows the settings saved in `[source.SOURCE]` in `~/.config/worklog/config.toml`. Add `KEY=VALUE` arguments to edit them. Successful edits print nothing. A section called `[importers.SOURCE]` in an older config still works. New profiles start with `enabled = false` unless specified. Editing an existing profile keeps its selection. For compatibility, a section without `enabled` counts as automatic. Relative paths are saved as absolute paths.

`worklog disable pi` and `worklog enable pi` only set `enabled = false` or `true` on an existing profile. They never add or remove a profile, poll a source, or reset its checkpoint. Manual and automatic imports share the same checkpoint.

To poll an API less often, run `worklog config github interval=12h`. This sets `interval = "12h"` in `[source.github]`. Use a positive whole number followed by `s`, `m`, `h`, or `d`; omit the setting to poll on every automatic run. The timer still runs every five minutes, but skips a source until its interval has elapsed since the last attempt, even if that attempt failed. `worklog import github` polls immediately and restarts the interval. Dry runs don't change the timing: a bare dry run skips sources that aren't due, and a named dry run previews immediately.

Importer and journal commands support `--json` for JSON Lines on stdout. Errors go to stderr. Import exits nonzero if any importer failed, after trying the others. Run it manually or from a scheduler. A missed run delays collection only while the upstream history is retained.

After an update which records more, the next import of a source replays its retained history once to add the new details to old entries. **Update all machines sharing a journal and config together**: older versions reject both. Use `worklog import fish --rescan --dry-run` to preview replaying a named source from the start of its retained history. Omit `--dry-run` to import. A rescan ignores the saved checkpoint for that run without deleting old observations. Unchanged event IDs are deduplicated; if IDs changed, both versions can remain (for example, Fish commands newly labeled `zed`).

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

- **Projects** claim activity by regular expressions on its attributes, such as a branch, directory, command or window title. Any one match is enough. They are saved in `config.toml`; see [Projects](#projects). With no projects yet, the dashboard suggests some from recent activity.
- **Tasks** are labels for the work on a project in a session. Click the label to choose or create one, then optionally which attributes of that work should detect the task from now on. A branch is usually the best one; the tasks page lists those without a task.
- Text typed as a **pattern** is used unchanged: `motion_` matches anywhere, `^motion_` only at the start. Choosing a recorded value matches exactly that value.
- The **sidebar** lists your projects and tasks with their hours in the selected period. Click one to see only its time; this replaces all other filters. **Project settings** or **Task settings** at the top right then edits it.
- **Report** covers one period, which you choose at the top, next to any filters. Click a column of the chart to open that day, month or year. Open a session to split it, change its times, merge it with another or exclude it. When excluding, you can choose attributes such as its directory or detected project to always exclude. Every change applies at once and can be undone.
- **Parallel work** counts for every project and task it belongs to, so the total can exceed the elapsed time below it. See [Accounting](docs/reporting.md#accounting).
- **Review** lists branches without a task, work without a task or with several possible ones, and activity matching several projects. The most time comes first.
- **Settings** has the timezone, rounding, how finely parallel work is counted, the gap which ends a session, what is never counted, and the sources to import. It edits the same `config.toml` and keeps your comments.

**Download JSON** exports the summary on screen. To get the same format from the CLI:

```sh
worklog report --date 2026-06 --group-by task --json
```

The export is one versioned JSON object, not JSON Lines. See [Reporting details](docs/reporting.md) for what the numbers mean, the export fields, and how to share reporting records between machines.

## MCP for agents

Run `worklog mcp` as a local stdio server to review reports and edit tasks, projects and sessions from an MCP client. See [MCP setup and review workflow](docs/mcp.md), including read-only mode and what activity data the client can see.

## Projects

```toml
[project.ffmpeg]
name = "FFmpeg"
match = 'ffmpeg|swscale'        # any attribute of any source
branch = '^sws_'                # this attribute of any source
git.component = '^swscale'      # this attribute of one source
fish.command = '^(make|ninja)'  # the program and its arguments
over = ["libplacebo"]           # wins if both match
```

Patterns are Python regular expressions which match anywhere in a value and ignore case. Use a list for several. An attribute is the name shown by `worklog events --json`, without `data.`; directories in the home directory start with `~`. Changes apply to everything already recorded. See [Projects and tasks](docs/reporting.md#projects-and-tasks) for how matches are settled.

## What is recorded

The journal contains **shell command lines, prompts, commit subjects, forge comments, file names and full window titles**, and is meant to be synced between your machines. Likely passwords and tokens in commands and prompts are replaced with `***`, but this only catches the usual forms. Disable a source, or use a separate, unsynced journal, if that is too much.

The dashboard and its reports never show a full window title, only the parts matched by a project, a task or `window_title`.

## ActivityWatch

Requires a running [ActivityWatch](https://docs.activitywatch.net/en/latest/api/rest.html) server and watchers. Worklog reads local `currentwindow` and `afkstatus` buckets from `127.0.0.1:5600` (override `port` under `[source.activitywatch]`). The first poll reads all available history. Later polls revisit the latest heartbeat in each bucket and append duration increases.

The importer maps [recognized app IDs](worklog/importers/activitywatch.py) to `terminal`, `editor`, `browser` or `media` in `data.category`, and Steam IDs of the form `steam_app_123` to `game`. `data.app` has the app ID, except for Steam games and IDs with unusual characters, and `data.title` the window title. Reports find the file and directory in the titles of Zed, and the directory and program in those of Konsole with its default tab title.

To show more of the titles in reports, configure what may be shown:

```toml
[source.activitywatch]
window_title = 'GitHub|GitLab|Forgejo'  # these parts of any title
window_id = 'zed'                       # full titles of these apps
```

The **entire match** is shown, so a broad pattern like `.*` shows the whole title. `title_regex` is the former name of `window_title`. Focus changes and `desktop.active` / `desktop.idle` intervals reveal usage patterns, but do not establish working time.

## Forge profiles and API tokens

Each forge source polls one instance and one account. Set `username` and optionally `instance` (a domain or URL) in `[source.NAME]` in `~/.config/worklog/config.toml` (or under `$XDG_CONFIG_HOME`). For example, `worklog config gitlab username=alice instance=git.example.org` creates a manual profile. The forge importers work anonymously unless a token is configured.

A legacy `instances` array with one entry still works. If it contains more than one, choose one instance and replace the array with `instance = "HOST"`. Keep only the matching entry if you use `token_files`.

To include private activity, run `worklog auth github` (or `gitlab` or `forgejo`). Paste an existing API token at the hidden prompt, or use `--token-file PATH` to copy one from a file already owned by you and inaccessible to other users. Worklog writes `secrets.toml` with mode `0600` next to `config.toml`. Existing `token_files` settings still work; a token in `secrets.toml` takes precedence for the same instance.

`auth` does not enable the source or verify the token. Use `worklog import NAME --dry-run` to verify it. Tokens are used only for the corresponding HTTPS instance. Use a separate, unsynced journal if private activity metadata should stay local.

## Forge activity references

For forge events, `data.repository` is the namespaced repository path, and `data.item_number` is the issue or pull request number within it. `data.item_kind` distinguishes `issue` from `pull_request` (including GitLab merge requests). `data.item_title` has its title and `branch` the source branch of a pull request, or the branch of a push. If the pull request is neither yours nor from your repository, the branch includes its repository, like `octocat/example:topic`. `data.url` links to the comment, review, issue, pull request or pushed commits. `data.text` is the full text of comments and reviews, and of the description when opening an issue or pull request. Unlike prompts, it is not checked for credentials. Missing details are omitted.

Titles, branches and descriptions which the feed lacks are looked up with one request per pull request and import. Details are only added to entries the feed still contains. Use `--where 'data.repository=owner/repo'` or `--where 'data.item_number=123'` to filter.

## GitHub public activity

Add to `~/.config/worklog/config.toml`:

```toml
[source.github]
username = "octocat"
instance = "https://github.example.org/api/v3"
```

Omit `instance` to use GitHub.com. Run `worklog import github --dry-run` to preview, or omit `--dry-run` to import.

Worklog replays the [retained public Events feed](https://docs.github.com/en/rest/activity/events#list-public-events-for-a-user) (up to 300 events from the past 30 days), including pushes, issue and pull request lifecycle events, comments, reviews and releases. It stores the instance-scoped event ID, event type, time and the details above when available. Without a token, looking up many pull requests can exceed the rate limit; a later import adds what is missing. The feed can be delayed, omit activity and truncate busy histories; anonymous requests also count toward GitHub's rate limit. Polling does not reconstruct missing history or measure time worked.

For private GitHub events, use a fine-grained personal access token with the **Events: Read-only** account permission. The timeline limit still applies.

## Git reflogs

`worklog import git` looks for repositories directly inside `~/dev`. Set a different parent directory or a single repository with `worklog config git path=PATH`. Linked worktrees are included even outside that directory. Only file-backed `HEAD` reflogs are read, not branch logs. Commits are looked up with the `git` executable. Reftable is not supported.

Repositories converted from another VCS can contain reflog entries written under the original authors' names and dates. To keep only your own ref updates, list your emails, or full `Name <email>` identities, with `worklog config git identities=me@example.org,old@example.org`. Without this setting, every entry is kept.

Each entry records its local ref update time, the main repository directory name as `project`, and an action such as `git.commit`, `git.amend`, `git.checkout` or `git.rebase.step`. These are ref movements, not necessarily human actions. The importer omits identities, URLs and full paths.

- `branch` is derived from later checkouts in the same log, or else the current branch. A rebase belongs to the branch it returns to. It is missing with a detached `HEAD`; `data.worktree` names the linked worktree.
- New commits have their `data.subject`, up to 64 changed `data.files`, and the trailers `data.sponsored-by`, `data.fixes`, `data.closes` and `data.see-also`. `data.component` is the prefix of a subject like `component: title`, split at commas. Commits which no longer exist have none of these.

Each worktree resumes independently. Rewritten logs are replayed; expired entries cannot be recovered unless previously imported. Identical transitions of the same kind within a second are distinguished by occurrence. Moving the main repository changes the log identities and can cause reimports.

## GitLab public activity

Add to `~/.config/worklog/config.toml`:

```toml
[source.gitlab]
username = "alice"
instance = "https://gitlab.example.org/api/v4"
backfill_days = 30
```

Omit `instance` to use GitLab.com. The initial backfill defaults to 30 days. Preview with `worklog import gitlab --dry-run`.

The [user contribution feed](https://docs.gitlab.com/api/events/#retrieve-contribution-events-for-a-user) only exposes events available to anonymous visitors. Worklog keeps selected push, issue, merge request, approval and comment events, with the numeric project ID and issue or merge request number when present. Worklog also looks up the repository path; if the Projects API denies access, the repository is identified only by its numeric project ID. Usernames are not recorded. GitLab may omit some merge request or discussion activity. Subsequent polls catch up from the last successful poll, overlapping by two UTC days; they cannot recover events the feed no longer exposes.

For authenticated GitLab activity, use a legacy personal access token with the **`read_user`** scope. Activities missing from the Events API still cannot be imported.

## Fish history

`worklog import fish` reads from `$XDG_DATA_HOME/fish/fish_history` (default `~/.local/share/fish/fish_history`). For a named history, set `worklog config fish path=PATH`. No shell hooks are required.

Each saved command produces one `shell.command` point with second precision. `data.program` is its first word and `data.args` the rest. These are development signals, not proof the command succeeded or a measure of working time. Path annotations are omitted. Seconds with more than 20 commands are skipped, since fish dates imported history from other shells at the time of import. History does not reliably supply a working directory, branch or runtime.

Fish can merge or prune history. Worklog checks the previously consumed bytes and replays changed history without deleting earlier observations. Entries with the same second and recorded program are counted by occurrence, so replacing one with another in that group is indistinguishable from replay. Commands fish never saved or pruned before polling cannot be recovered.

## Zed command palette

`worklog import zed` reads `$XDG_DATA_HOME/zed/db/0-stable/db.sqlite` (default `~/.local/share/zed/db/0-stable/db.sqlite`) using a read-only SQLite connection. Set `worklog config zed path=PATH` for Zed Preview or a nonstandard install.

Each retained invocation produces an `editor.command` point. `data.command` is the name of the action, such as `:write`. The importer does not save the typed query and cannot attribute invocations to a project or branch. Zed retains the last 1,000 invocations; ordinary typing and actions outside the palette are not captured.

## Forgejo public activity

Add to `~/.config/worklog/config.toml`:

```toml
[source.forgejo]
username = "alice"
instance = "https://forgejo.example.org/api/v1"
backfill_days = 30
```

Omit `instance` to use Codeberg. Preview with `worklog import forgejo --dry-run`.

Worklog reads the public user activity feed (`/users/USERNAME/activities/feeds`), retaining selected pushes, issues, pull requests, comments, reviews and releases by the configured user. It stores the details above when available, but not actor details. The first push of a new branch has no link. The first poll looks back 30 UTC days by default. Later polls catch up from the last successful poll, overlapping by two UTC days. Activities missing from the public feed, including expired and private activity, cannot be recovered.

For private Forgejo activity, open **Settings → Applications → Generate New Token**. Select **All (public, private, and limited)** and grant only **`read:user`**. Worklog still limits the feed to actions by that account.

## Coding agent histories

The first poll covers all available history. Subsequent polls resume at complete lines, including in older Pi sessions that have been reopened. The default paths respect `CLAUDE_CONFIG_DIR` and `PI_CODING_AGENT_DIR`.

Each recorded submission produces one `agent.prompt` or `agent.command` point. Commands include inputs starting with `/` or `!` and Pi's `bashExecution` messages. `data.cwd` is the directory and `data.text` the first 4096 characters of the input, without pasted content or outputs. No project or Git branch is inferred from today's checkout.

- Claude Code: `history.jsonl` captures interactive input and its recorded project directory. This avoids treating transcript tool results as user messages.
- Pi: the session header supplies the starting directory, not the directory of each tool call. The importer skips assistant, tool and custom messages, and pre-fork history copied into new sessions. Pi can store programmatic inputs as user messages and omit UI-only commands. These histories cannot prove a human typed each entry or recover commands never saved.

## Storage

```text
~/.local/share/worklog/
├── activity/<hostname>/<YYYY-MM-DD>   UTC start date, one JSON object per line
├── reporting/{tasks,sessions,entries}/  tasks, and edits to sessions and entries
├── state/<importer>.json               private checkpoint and poll status
└── import.lock                         local writer lock
```

`XDG_CONFIG_HOME` and `XDG_DATA_HOME` override the respective base directories. Sync `activity/` and, if sharing tasks and edits, `reporting/` and `config.toml`, which has the projects. Either directory can be a symlink into a synced one. Keep checkpoints, locks and credentials local. Each journal writer needs a unique hostname. `events` reads all machines, collapses duplicate observations and duration updates, and sorts by timestamp. `--source` selects the observation's producer, not necessarily its importer.

## Development

Run `python3 -m unittest -v`. Tests use synthetic inputs and temporary data directories. See the [implementation plan](PLAN.md) and [importer contract](docs/data-model.md#adding-an-importer).
