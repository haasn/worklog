# Sources

## ActivityWatch

Requires a running [ActivityWatch](https://docs.activitywatch.net/en/latest/api/rest.html) server and watchers. Worklog reads local `currentwindow` and `afkstatus` buckets from `127.0.0.1:5600` (override `port` under `[source.activitywatch]`). The first poll reads all available history. Later polls revisit the latest heartbeat in each bucket and append duration increases.

The importer maps [recognized app IDs](../worklog/importers/activitywatch.py) to `terminal`, `editor`, `browser` or `media` in `data.category`, and Steam IDs of the form `steam_app_123` to `game`. `data.app` has the app ID, except for Steam games and IDs with unusual characters, and `data.title` the window title. Reports find the file and directory in the titles of Zed, and the directory and program in those of Konsole with its default tab title.

Reports only show the parts of a title which a project or task matches, except in the evidence of a session in the dashboard. Set these patterns for each project in `tasks.toml`:

```toml
[example]
activitywatch.window_title = 'example|libexample'
```

Use the source in `config.toml` only to show parts which belong to none:

```toml
[source.activitywatch]
window_title = 'GitHub|GitLab|Forgejo'  # these parts of any title
window_id = 'zed'                       # full titles of these apps
```

The **entire match** is shown, so a broad pattern like `.*` shows the whole title. Changes also apply to titles already recorded.

The journal still has the full titles. To never record some windows, such as private ones, use `worklog config activitywatch ignore='Private Browsing'`, for any part of the title. Changing it replays the available history, but windows already recorded stay.

Focus changes and `desktop.active` / `desktop.idle` intervals reveal usage patterns, but do not establish working time.

## Git reflogs

Set the directory of your repositories, or a single repository, with `worklog config git path=PATH`. `worklog import git` looks for repositories directly inside it. Linked worktrees are included even outside that directory. Only file-backed `HEAD` reflogs are read, not branch logs. Commits are looked up with the `git` executable. Reftable is not supported.

Repositories converted from another VCS can contain reflog entries written under the original authors' names and dates. To keep only your own ref updates, list your emails, or full `Name <email>` identities, with `worklog config git identities=me@example.org,old@example.org`. Without this setting, every entry is kept.

Each entry records its local ref update time, the main repository directory name as `project`, and an action such as `git.commit`, `git.amend`, `git.checkout` or `git.rebase.step`. These are ref movements, not necessarily human actions. The importer omits identities, URLs and full paths.

- `branch` is derived from later checkouts in the same log, or else the current branch. A rebase belongs to the branch it returns to. It is missing with a detached `HEAD`; `data.worktree` names the linked worktree.
- New commits have their `data.subject`, up to 64 changed `data.files`, and the trailers `data.fixes`, `data.closes` and `data.see-also`. `data.component` is the prefix of a subject like `component: title`, split at commas. Commits which no longer exist have none of these.
- Agent prompts and Zed windows without a recorded branch get the one their directory was on, according to these entries. In a linked worktree, that also replaces a recorded one, which can be out of date. This only affects reports.
- Commits without a branch get the one of the closest commit with the same subject in the project, except `master` or `main`. This also only affects reports.
- To record other trailers, list all of them with `worklog config git trailers=fixes,reviewed-by`. Commits which are already imported only get the new ones with `worklog import git --rescan`, and keep any others.

- With `identities`, your commits in any ref are also recorded as `git.authored`, at their author date. Unlike reflogs, these don't expire. All copies of a commit count once. Their `branch` is the shortest local one which contains the commit, unless `master` or `main` has a copy of it.
- Trailers are often only added in the end. With `worklog config git inherit=sponsored-by`, reports apply that trailer to earlier versions of a commit with the same subject, and to branches where it is typical, but never to `master` or `main`. Agent prompts get it if the closest commits of the project within 30 minutes before and after them have it. This doesn't change the journal.

The dashboard looks up hashes in commands and prompts in the same repositories when you click them. This is only shown: mentioning a commit of another project or branch does not make it part of the session.

Each worktree resumes independently. Rewritten logs are replayed; expired entries cannot be recovered unless previously imported. Identical transitions of the same kind within a second are distinguished by occurrence. Moving the main repository changes the log identities and can cause reimports.

## Firefox history

Your tasks in `tasks.toml` choose which pages to record:

```toml
[example]
match = 'example'                    # any attribute, including pages
firefox.page = '^example\.org(/|$)'  # the address, without https:// and the query
firefox.page_title = 'Example'
```

**Other visits are never recorded.** To record pages which belong to no task, use `worklog config firefox match=REGEX`, for the full address or the title. Add `ignore=REGEX` for exceptions, such as login pages. All profiles in the default locations are read, or only `path=PROFILE`.

Each visit produces a `web.visit` point with `data.page`, the address without its query, and `data.page_title`. Firefox locks its database, so every poll reads a temporary copy; consider `interval=1h`. Visits synced between machines count once. Reports also find the repository and number of issues and pull requests in the address, and the branch if a forge source recorded the same pull request. After a pattern changes, the next import checks all existing visits again, but keeps those already recorded. With an `interval`, `worklog import firefox` does so at once.

## Fish history

`worklog import fish` reads from `$XDG_DATA_HOME/fish/fish_history` (default `~/.local/share/fish/fish_history`). For a named history, set `worklog config fish path=PATH`. No shell hooks are required.

Each saved command produces one `shell.command` point with second precision. `data.program` is its first word and `data.args` the rest. Reports ignore a leading `CLAUDE_CONFIG_DIR=...`, as it only chooses the account. These are development signals, not proof the command succeeded or a measure of working time. Path annotations are omitted. Seconds with more than 20 commands are skipped, since fish dates imported history from other shells at the time of import. History does not reliably supply a working directory, branch or runtime.

Fish can merge or prune history. Worklog checks the previously consumed bytes and replays changed history without deleting earlier observations. Entries with the same second and recorded program are counted by occurrence, so replacing one with another in that group is indistinguishable from replay. Commands fish never saved or pruned before polling cannot be recovered.

## Zed command palette

`worklog import zed` reads `$XDG_DATA_HOME/zed/db/0-stable/db.sqlite` (default `~/.local/share/zed/db/0-stable/db.sqlite`) using a read-only SQLite connection. Set `worklog config zed path=PATH` for Zed Preview or a nonstandard install.

Each retained invocation produces an `editor.command` point. `data.command` is the name of the action, such as `:write`. The importer does not save the typed query and cannot attribute invocations to a project or branch. Zed retains the last 1,000 invocations; ordinary typing and actions outside the palette are not captured.

## Coding agent histories

The first poll covers all available history. Subsequent polls resume at complete lines, including in older Pi sessions that have been reopened. The default paths respect `CLAUDE_CONFIG_DIR` and `PI_CODING_AGENT_DIR`.

Each recorded submission produces one `agent.prompt` or `agent.command` point. Commands include inputs starting with `/` or `!` and Pi's `bashExecution` messages. `data.cwd` is the directory and `data.text` the first 4096 characters of the input, without pasted content or outputs. The importers don't infer a project or Git branch from today's checkout.

- Claude Code: `history.jsonl` captures interactive input and its recorded project directory. This avoids treating transcript tool results as user messages. If the transcript of the conversation still exists, the closest message within 5 minutes tells the `branch`, and `data.current_dir` if Claude has moved to another directory. Nothing else is read from it. A detached `HEAD` has no branch. Reports use the current directory as `data.cwd`. To read several config directories, such as for another account, list all of them with `worklog config claude path=~/.claude,~/work/claude`. A missing one is reported as an error after reading the others.
- Pi: the session header supplies the starting directory, not the directory of each tool call. The importer skips assistant, tool and custom messages, and pre-fork history copied into new sessions. Pi can store programmatic inputs as user messages and omit UI-only commands. These histories cannot prove a human typed each entry or recover commands never saved.

## Forge profiles and API tokens

Each forge source polls one instance and one account. Set `username` and optionally `instance` (a domain or URL) in `[source.NAME]` in `~/.config/worklog/config.toml` (or under `$XDG_CONFIG_HOME`). For example, `worklog config gitlab username=alice instance=git.example.org` creates a manual profile. The forge importers work anonymously unless a token is configured.

To include private activity, run `worklog auth github` (or `gitlab` or `forgejo`). Paste an existing API token at the hidden prompt, or use `--token-file PATH` to copy one from a file already owned by you and inaccessible to other users. Worklog writes `secrets.toml` with mode `0600` next to `config.toml`.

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
