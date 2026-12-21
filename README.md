# worklog

Collect activity from existing tools in a local, append-only journal. Run importers periodically, then read the same files from Python, `jq`, or the CLI. No worklog server or database. Observations are not estimates of time worked.

Requires Python 3.11+ on Linux. Run `python3 -m worklog --help` from the checkout, or install the package for the `worklog` command. There are no third-party runtime dependencies.

## Try it

The JSONL importer reads an append-only input file. For example, put this line (including a final newline) in `~/observations.jsonl`:

```jsonl
{"ts":"2026-03-01T10:00:00Z","source":"editor","id":"demo:1","type":"edit","project":"example"}
```

Create `~/.config/worklog/config.toml`:

```toml
[importers.jsonl]
path = "~/observations.jsonl"
```

Each configured section enables its importer unless `enabled = false`. Without configuration, no source is polled. `activitywatch` is registered but **not yet implemented**; leave it disabled.

```sh
python3 -m worklog sources
python3 -m worklog import --dry-run   # read and validate, preview counts
python3 -m worklog import jsonl       # omit jsonl to poll all enabled sources
python3 -m worklog status
python3 -m worklog events --date 2026-03-01 --source editor --json
```

Every command supports `--json` for JSON Lines on stdout. Errors go to stderr. Import exits nonzero if any importer failed, after trying the others. Run it manually or from a scheduler. A missed run delays collection only while the upstream history is retained.

Input uses the [journal format](docs/data-model.md), with `v` and `machine` filled in automatically if omitted. Use stable IDs and an absolute or `~/` path outside the journal. Only feed trusted records: the JSONL importer preserves metadata, not just the required fields. It resumes at a byte offset and restarts on file replacement or detected truncation. Don't rewrite records in place. An unfinished line waits for the next poll.

## Coding agent histories

Enable either or both in `config.toml`:

```toml
[importers.claude]
# path = "~/.claude/history.jsonl"

[importers.pi]
# path = "~/.pi/agent/sessions"
```

Run `python3 -m worklog import --dry-run` to preview counts, then `python3 -m worklog import claude` or `python3 -m worklog import pi`. The first poll covers all available history. Subsequent polls resume at complete lines, including in older Pi sessions that have been reopened. The default paths respect `CLAUDE_CONFIG_DIR` and `PI_CODING_AGENT_DIR`.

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

`XDG_CONFIG_HOME` and `XDG_DATA_HOME` override the respective base directories. Only `activity/` is intended for synchronization. Each writer needs a unique hostname. `events` reads all machines, collapses duplicate observations and duration updates, and sorts by timestamp. `--date` selects a UTC start day; `--source` selects the observation's producer, not necessarily its importer.

## Development

Run `python3 -m unittest -v`. Tests use synthetic inputs and temporary data directories. See the [implementation plan](PLAN.md) and [importer contract](docs/data-model.md#adding-an-importer).
