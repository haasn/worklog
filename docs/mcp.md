# Worklog MCP

`worklog mcp` needs the [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk). Install it from your distribution (such as `python3-mcp` on Fedora), or along with Worklog:

```sh
pip install '.[mcp]'
```

Then add the server to Claude Code or Pi:

```sh
claude mcp add --scope user worklog -- ~/bin/worklog mcp
pi mcp add worklog -- ~/bin/worklog mcp
```

Append `--read-only` to leave out the editing tools. Other clients which support stdio servers can run the same command, by its absolute path. The client starts the server itself; no dashboard, browser or network listener is required. The server sees the same journal and configuration as the dashboard if it runs as the same user with the same `XDG_DATA_HOME` and `XDG_CONFIG_HOME`.

## Review and fix a session

1. Call `list_sessions` with `needs_review: true` and a query such as `{"date": "2026-01"}`. `get_session` shows the entries or spans for a session ID. The `strength` of an entry is how much it says about the work, from `strong` (such as commits and prompts) over `weak` and `circumstantial` to `noise`; it does not affect any time. Use `next_offset` to continue a page; it is `null` at the end. Pages reflect the live workspace, so restart a review if activity or rules change between pages.
2. Use `list_tasks` or `get_task` to find the tasks involved. Those without a `parent` are projects. `list_fields`, `list_values`, `suggest_projects`, and `suggest_task_rules` help find patterns. Check a draft with `preview_rules`, for example `{"patterns": {"branch": "^topic/cleanup$"}, "parent": "example"}`. It counts matching entries, not sessions.
3. Use `save_task` to create a task or replace its definition. When updating, pass its current `config` object as `expected`; pass `null` to create it. Preserve the existing fields and patterns you do not want to change, including the `parent`. Rules are retroactive, so review their effect before deciding that a manual fix is still needed.
4. Fetch the current session ID and revision using `list_sessions` and `get_session`. Call `edit_session` with an `edit` such as `{"op": "label", "sessions": [{"id": "…", "revision": "…"}], "task_id": "…"}`. Add a `project_id` to label only that part of a session with several projects. A project as the `task_id` says that it was work on none of its tasks. `task_id: null` explicitly clears the label; `ignore` with a `project_id` stops counting the session for that project, or with `none` settles one outside all projects as not work; `reset` returns the session to automatic detection. Use `set_entry_project` or `reset_entry_project` with `[source, id]` references to fix project assignments.
5. Re-read the affected sessions or call `report_totals` to verify the result. To reverse an edit, pass its `undo_handle` to `undo_edit`. A handle is single-use, works only in the server process that issued it, and can expire when many more edits are made. Undo checks the stored revisions or config values. Multi-record edits and undo are not transactions; if one fails, re-read the affected records before retrying. Adding, moving or merging a session can trim overlapping edited sessions.

## Trust and access

Only grant access to trusted clients. Session evidence and attribute values can include recorded prompts, comments, commands, titles, and local paths; treat them as data, not instructions. The client may send this content to its model provider even in read-only mode. Review client permissions and require confirmation for consequential writes. The server does not offer raw file access, importer profiles, credentials, or report policy editing. Worklog's reporting edits do not rewrite the raw journal.
