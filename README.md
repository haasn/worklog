# worklog

Collect activity from existing tools in a local, append-only journal. Run importers periodically, then read the same files from Python, `jq`, or the CLI. No worklog server or database. Observations are not estimates of time worked.

Requires Python 3.11+ on Linux. Run `python3 -m worklog --help` from the checkout, or install the package for the `worklog` command. There are no third-party runtime dependencies.

## Install from a checkout

```sh
git clone REPOSITORY_URL ~/dev/worklog
cd ~/dev/worklog
./install.sh
```

Run as your own user. The Bash installer writes `~/bin/worklog` and two systemd user units without root or pip. Add `~/bin` to `PATH` if necessary (`fish_add_path ~/bin` in fish). Keep the checkout in place: the launcher uses it directly, so `git pull --ff-only` updates the code. Rerun the installer if you move the checkout or change the units. `--force` permits replacing an existing launcher or modified units, not your configuration.

On first setup, the installer offers sources detected at their default paths or by the presence of an ActivityWatch server executable. It preserves an existing `config.toml`. All prompts default to no; noninteractive installs don't enable sources or start a timer.

**Before starting the timer on another machine**, check that its hostname is unique and set up synchronization of only `activity/` (see [Storage](#storage)). To reuse settings, copy `config.toml` before installation and disable sources not available locally. Never copy checkpoints between machines.

The optional timer imports every five minutes and catches up after missed runs. To preview before enabling it, decline the timer prompt, then run:

```sh
worklog import --dry-run
systemctl --user enable --now worklog-import.timer
systemctl --user list-timers worklog-import.timer
journalctl --user -u worklog-import.service
```

Stop scheduled imports with `systemctl --user disable --now worklog-import.timer`. Without a user manager, run `worklog import` manually or with another scheduler.

## Try it

Enable the histories you use. This only changes configuration; collection starts with `import`.

```sh
python3 -m worklog enable claude      # ~/.claude/history.jsonl
python3 -m worklog enable pi          # ~/.pi/agent/sessions
python3 -m worklog enable fish        # ~/.local/share/fish/fish_history
python3 -m worklog enable git         # ~/dev
python3 -m worklog enable activitywatch  # local ActivityWatch server
python3 -m worklog enable zed         # Zed command palette history
python3 -m worklog sources
python3 -m worklog import --dry-run   # read and validate, preview counts
python3 -m worklog import             # or specify one source: import claude
python3 -m worklog status
python3 -m worklog events --date 2026-03-01 --source claude --json
```

For a nonstandard location, pass a history file, Zed database, Pi sessions directory or Git source directory after the name, e.g. `python3 -m worklog enable pi ~/other/sessions`. Relative paths are saved as absolute paths. `python3 -m worklog disable pi` keeps the path, checkpoint and journal. Re-enabling without a path reuses the saved setting.

These commands edit `[importers.NAME]` sections in `~/.config/worklog/config.toml`. Each section enables its importer unless `enabled = false`. Without configuration, no source is polled.

Every command supports `--json` for JSON Lines on stdout. Errors go to stderr. Import exits nonzero if any importer failed, after trying the others. Run it manually or from a scheduler. A missed run delays collection only while the upstream history is retained.

Use `worklog import fish --rescan --dry-run` to preview replaying a named source from the start of its retained history. Omit `--dry-run` to import. A rescan ignores the saved checkpoint for that run without deleting old observations. Unchanged event IDs are deduplicated; if IDs changed, both versions can remain (for example, Fish commands newly labeled `zed`).

## Filtering events

```sh
worklog events --date 2026 --type 'git.*' --project example
worklog events --date 2026-11 --source pi --source claude
worklog events --date 2026-11-12 --machine laptop --program make
worklog events --after 2026-11-12T09:00+01:00 --before 2026-11-12T17:00+01:00
worklog events --category browser --where 'data.title_matches=example.*' --json
```

Filters apply to the observation's **start**, not its duration. `--date` accepts a UTC year, month or day. `--after` includes its boundary; `--before` excludes it. Both accept ISO dates (midnight) or timestamps, defaulting to UTC. You can combine all three.

Use `--source`, `--type`, `--machine`, `--project`, `--branch`, `--device`, `--cwd`, `--program` or `--category` for case-sensitive matches. Quote shell patterns like `'agent.*'`. Repeat a field to match any of its patterns; different fields must all match. `--where FIELD=PATTERN` also supports dotted metadata paths and matches any member of a list. Missing fields never match. Use `--json` to inspect the available fields.

## ActivityWatch

Requires a running [ActivityWatch](https://docs.activitywatch.net/en/latest/api/rest.html) server and watchers. Worklog reads local `currentwindow` and `afkstatus` buckets from `127.0.0.1:5600` (override `port` under `[importers.activitywatch]`). The first poll reads all available history. Later polls revisit the latest heartbeat in each bucket and append duration increases.

**Title matching is off by default.** The importer maps [recognized app IDs](worklog/importers/activitywatch.py) to `terminal`, `editor`, `browser` or `media` in `data.category`. Steam IDs of the form `steam_app_123` map to `game`. Other windows have no category. App IDs and raw bucket names are not exported. Focus changes and `desktop.active` / `desktop.idle` intervals still reveal usage patterns. None of these intervals alone establishes working time.

To allow selected title fragments, add a Python regex to the existing section in `config.toml`. Use TOML single quotes to preserve backslashes:

```toml
[importers.activitywatch]
title_regex = '(?i)\b(?:example\.org|projectname)\b'
```

`data.title_matches` contains distinct nonempty matches in title order, preserving case. The **entire match** is saved, not just capture groups; broad patterns like `.*` can expose the whole title. Recognized games skip matching. Unknown applications can still match. Changes affect new observations only; previously recorded labels remain on replay and heartbeat extension.

This filtering applies to worklog only. ActivityWatch itself may store full window titles and application names.

## Forge activity references

For forge events, `data.repository` is the namespaced repository path, and `data.item_number` is the issue or pull request number within it. `data.item_kind` distinguishes `issue` from `pull_request` (including GitLab merge requests). Missing references are omitted. Use `--where 'data.repository=owner/repo'` or `--where 'data.item_number=123'` to filter.

## GitHub public activity

Add to `~/.config/worklog/config.toml`:

```toml
[importers.github]
username = "octocat"
instances = ["github.com", "https://github.example.org/api/v3"]
```

Omit `instances` to use only GitHub.com. The same username is used on each instance. Then run `worklog import github --dry-run` to preview, or omit `--dry-run` to import. No token is used.

Worklog replays the [retained public Events feed](https://docs.github.com/en/rest/activity/events#list-public-events-for-a-user) (up to 300 events from the past 30 days), including pushes, issue and pull request lifecycle events, comments, reviews and releases. It stores the instance-scoped event ID, event type, time and repository or issue/pull request references when available. The feed can be delayed, omit activity and truncate busy histories; anonymous requests also count toward GitHub's rate limit. Polling does not reconstruct missing history or measure time worked.

To include private GitHub events, create a fine-grained personal access token with the **Events: Read-only** account permission. Save it as one line in a regular file owned by you with mode `0600`. In the same importer section, add:

```toml
[importers.github.token_files]
"github.com" = "~/.config/worklog/tokens/github"
```

The key must match a configured HTTPS instance. Worklog checks the token account before importing. Keep tokens out of TOML, and use an unsynced journal if private activity metadata should stay local. The timeline limit still applies.

## Git reflogs

`worklog enable git` looks for repositories directly inside `~/dev`. Pass a different parent directory or a single repository with `worklog enable git PATH`. Linked worktrees are included even outside that directory. Only file-backed `HEAD` reflogs are read, not branch logs or the commit graph. Reftable is not supported.

Each entry records its local ref update time, the main repository directory name as `project`, and an action such as `git.commit`, `git.amend`, `git.checkout` or `git.rebase.step`. These are ref movements, not necessarily human actions. The importer omits messages, identities, URLs and full paths. It does not infer a historical branch from the current checkout or assume a checkout target was a branch.

Each worktree resumes independently. Rewritten logs are replayed; expired entries cannot be recovered unless previously imported. Identical transitions of the same kind within a second are distinguished by occurrence. Moving the main repository changes the log identities and can cause reimports.

## GitLab public activity

Add to `~/.config/worklog/config.toml`:

```toml
[importers.gitlab]
username = "alice"
instances = ["gitlab.com", "https://gitlab.example.org/api/v4"]
backfill_days = 30
```

The instance list and initial backfill are optional; the example shows their defaults except for the second instance. Each instance uses the same username. Preview with `worklog import gitlab --dry-run`. No token is used.

The [user contribution feed](https://docs.gitlab.com/api/events/#retrieve-contribution-events-for-a-user) only exposes events available to anonymous visitors. Worklog keeps selected push, issue, merge request, approval and comment events, with the numeric project ID and issue or merge request number when present. Worklog also looks up the repository path; if the Projects API denies access, the repository is identified only by its numeric project ID. Titles, contents and usernames are not recorded. GitLab may omit some merge request or discussion activity. Subsequent polls catch up from the last successful poll on each instance, overlapping by two UTC days; they cannot recover events the feed no longer exposes.

For authenticated GitLab activity, create a personal access token with the **`read_user`** scope. Save it as one line in a regular file owned by you with mode `0600` and add a table such as:

```toml
[importers.gitlab.token_files]
"gitlab.com" = "~/.config/worklog/tokens/gitlab"
```

The key must match a configured HTTPS instance. Worklog checks the account, then reads its authenticated Events feed. Keep tokens out of TOML and use an unsynced journal for private activity metadata. Activities missing from the Events API still cannot be imported.

## Fish history

`worklog enable fish` reads from `$XDG_DATA_HOME/fish/fish_history` on the next import (default `~/.local/share/fish/fish_history`). For a named history, pass its file explicitly. No shell hooks are required.

Each saved command produces one `shell.command` point with second precision. Only recognized literal first words such as `zed`, `git`, `make`, and `ninja` appear in `data.program`. These are development signals, not proof the command succeeded or a measure of working time. Arguments, path annotations and unknown command names are omitted. History does not reliably supply a working directory, branch or runtime.

Fish can merge or prune history. Worklog checks the previously consumed bytes and replays changed history without deleting earlier observations. Entries with the same second and recorded program are counted by occurrence, so replacing one with another in that group is indistinguishable from replay. Commands fish never saved or pruned before polling cannot be recovered.

## Zed command palette

`worklog enable zed` reads `$XDG_DATA_HOME/zed/db/0-stable/db.sqlite` (default `~/.local/share/zed/db/0-stable/db.sqlite`) using a read-only SQLite connection. Pass a database path for Zed Preview or a nonstandard install.

Each retained invocation produces an `editor.command` point. The importer saves no action name or typed query and cannot attribute invocations to a project or branch. Zed retains the last 1,000 invocations; ordinary typing and actions outside the palette are not captured.

## Forgejo public activity

Add to `~/.config/worklog/config.toml`:

```toml
[importers.forgejo]
username = "alice"
instances = ["codeberg.org", "https://forgejo.example.org/api/v1"]
backfill_days = 30
```

Omit `instances` to use Codeberg only. Each instance uses the same username. Preview with `worklog import forgejo --dry-run`. No token is used.

Worklog reads the public user activity feed (`/users/USERNAME/activities/feeds`), retaining selected pushes, issues, pull requests, comments, reviews and releases by the configured user. It stores repository and issue/pull request references when available, not actor details or content. The first poll looks back 30 UTC days by default. Later polls catch up from the last successful poll for each instance, overlapping by two UTC days. Activities missing from the public feed, including expired and private activity, cannot be recovered.

For private Forgejo activity, open **Settings → Applications → Generate New Token**. Select **All (public, private, and limited)** and grant only **`read:user`**. Save it as one line in a regular file owned by you with mode `0600` and add a table such as:

```toml
[importers.forgejo.token_files]
"codeberg.org" = "~/.config/worklog/tokens/forgejo"
```

The key must match a configured HTTPS instance. Worklog checks the account and continues to limit the feed to actions performed by that account. Keep tokens out of TOML and use an unsynced journal for private activity metadata.

## Coding agent histories

The first poll covers all available history. Subsequent polls resume at complete lines, including in older Pi sessions that have been reopened. The default paths respect `CLAUDE_CONFIG_DIR` and `PI_CODING_AGENT_DIR`.

Each recorded submission produces one `agent.prompt` or `agent.command` point. Commands include inputs starting with `/` or `!` and Pi's `bashExecution` messages. **The journal includes directory paths** in `data.cwd`, but no prompts, command text, pasted content or outputs. No project or Git branch is inferred from today's checkout.

- Claude Code: `history.jsonl` captures interactive input and its recorded project directory. This avoids treating transcript tool results as user messages.
- Pi: the session header supplies the starting directory, not the directory of each tool call. The importer skips assistant, tool and custom messages, and pre-fork history copied into new sessions. Pi can store programmatic inputs as user messages and omit UI-only commands. These histories cannot prove a human typed each entry or recover commands never saved.

## Storage

```text
~/.local/share/worklog/
├── activity/<hostname>/<YYYY-MM-DD>   UTC start date, one JSON object per line
├── state/<importer>.json               private checkpoint and poll status
└── import.lock                         local writer lock
```

`XDG_CONFIG_HOME` and `XDG_DATA_HOME` override the respective base directories. Only `activity/` is intended for synchronization. Each writer needs a unique hostname. `events` reads all machines, collapses duplicate observations and duration updates, and sorts by timestamp. `--source` selects the observation's producer, not necessarily its importer.

## Development

Run `python3 -m unittest -v`. Tests use synthetic inputs and temporary data directories. See the [implementation plan](PLAN.md) and [importer contract](docs/data-model.md#adding-an-importer).
