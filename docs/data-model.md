# Journal format, version 1

The journal records observations, not sessions, client assignments or hours. An importer may normalize names, but knows nothing about projects: which entries belong to one is up to the reports, and can change later. It must not infer that the user worked between two observations.

## Layout

```text
activity/desktop/2026-12-21       # synced, append-only
activity/laptop/2026-12-21
state/claude.json                 # local resume position and status
import.lock                       # local writer lock
```

`machine` is the hostname returned by `socket.gethostname()`. Use a unique hostname per writer, consisting of ASCII letters, digits, underscores, hyphens and non-leading dots. Only the owner writes under `activity/<machine>/`. A replacement machine needs a new ID unless the previous writer has been retired.

Use the UTC date of the observation's **start**, not its import date. A delayed import can append to an older file. Lines need not be chronological. Store an interval crossing midnight once; reports include overlapping intervals from earlier files and clip them to the requested range in the reporting timezone.

## Records

One UTF-8 JSON object per line, terminated by LF. Examples from `activity/desktop/2026-12-21`:

```jsonl
{"v":1,"ts":"2026-12-21T09:00:00.000000Z","machine":"desktop","source":"fish","id":"desktop:1797843600:git:1","type":"shell.command","data":{"program":"git"}}
{"v":1,"ts":"2026-12-21T09:01:02.000000Z","machine":"desktop","source":"pi","id":"session42:entry7","type":"agent.prompt","project":"example","branch":"topic"}
{"v":1,"ts":"2026-12-21T09:03:00.000000Z","machine":"desktop","source":"activitywatch","id":"desktop:window:827","type":"window.focus","duration":83.42,"data":{"category":"terminal"}}
{"v":1,"ts":"2026-12-21T09:07:11.000000Z","machine":"desktop","source":"github","id":"github.com:review:1234","type":"review.submitted","project":"example"}
```

| Field | Meaning |
|---|---|
| `v` | Integer schema version, currently `1`. |
| `ts` | Occurrence time, UTC RFC 3339 with six fractional digits and `Z` for lexical sorting. Zero-pad coarse sources; this doesn't imply microsecond accuracy. |
| `machine` | Writer ID, repeated so a line stands on its own. |
| `source` | Producer namespace, independent of how it was imported. |
| `id` | Stable, opaque observation ID within that namespace. |
| `type` | What happened, independent of producer. Both Pi and Claude can emit `agent.prompt`. |
| `project` | Optional configured project label, shared across machines and clones. |
| `branch` | Optional branch observed at the time. Omit for detached or unknown HEAD. |
| `device` | Optional user input device if known. A workstation importing a review doesn't establish where it was written. |
| `duration` | Optional finite, nonnegative seconds measured by the source. Absent means a point observation; zero is a valid measurement. |
| `data` | Optional object of source-specific JSON metadata, e.g. app category, worktree ID or command category. |

Omit unknown optional fields. Keep additional metadata inside `data`. Readers ignore unknown fields and report unsupported versions. Allowlist the fields to keep, and never copy whole transcripts or API responses. Pass free text which can contain credentials, such as command lines and prompts, through `importers.text.redact`. Text from a forge is already published there, so it is kept as it is. Reports hide `data.title` of ActivityWatch, except for configured parts; do not store private text under another name.

The issue, comment, review or commit which an entry is about can have a web page, linked by `data.url`. `data.text` is what the user wrote, such as a prompt or comment.

## Identity and replay

`(source, id)` identifies an observation across all files. Use native IDs where possible. Scope local IDs by origin, e.g. installation + ActivityWatch bucket + event ID. A forge review ID includes the forge host but **not** the polling machine. A retry or a second poller must produce the same key. Don't generate a fresh UUID during import.

For records without IDs, derive a stable fingerprint from immutable source fields and scope it to the originating history. Distinguish repeated identical records at the same timestamp with an occurrence number where possible. File offsets alone are not identities after compaction. Document sources where exact distinction is impossible.

The writer suppresses repeats in its own daily file. Readers also deduplicate across machines. Ignore differences in `machine` for otherwise identical copies. For a growing heartbeat with the same start and payload, take the largest observed duration, never the sum. Append an extension only if it increases the known duration. Flag other conflicting payloads for inspection rather than silently choosing a winner. Source edits and deletions are not automatically mirrored.

A replay can add details which were not recorded before, as listed in `_ENRICHABLE` in `journal.py`, and a branch. Keep the first known value, since a repository, branch or issue can be renamed; differing item references still conflict. IDs must not change when recording more.

A shell command, an editor save and a commit are distinct observations even if simultaneous. Preventing overlapping work time from being counted twice is a reporting concern, not deduplication.

## Checkpoints

Each configured importer instance owns a small local JSON cursor. It can contain a timestamp plus tie-breaker, an upstream continuation token, or a file identity and byte offset. There is no global high-water mark. The cursor describes **input consumed**, including filtered records, not the newest output timestamp.

1. Serialize local import runs with a lock. Read the last durable cursor, or start from the configured backfill boundary.
2. Poll bounded batches. Retry overlap around coarse timestamps, late arrivals and open intervals. Don't advance past unfinished pages or incomplete input records.
3. Validate events, append missing lines, flush and sync all affected files before atomically replacing the cursor. An empty successful batch can advance it. Failure leaves the previous checkpoint usable.
4. On restart, repair only an incomplete trailing line under the writer lock; report malformed interior lines. Replay the batch. Already durable records are harmless.

A stopped timer delays imports, not observations, **provided the source kept recording and retained its history**. Detect rotation, missing ranges and expired upstream history where possible. A timestamp filter alone cannot recover data that was never recorded.

## Adding an importer

Create a module in `worklog/importers/` and register its class in `worklog.config.SOURCES`. Use a fixed, filename-safe name. Constructor keyword arguments come from `[source.NAME]` excluding `enabled`. Follow the `Importer` protocol in `worklog/importers/__init__.py`; `claude.py` is a working example.

`poll(machine, cursor)` receives `None` on first use. Yield `Batch(events, cursor)` with JSON-compatible values. Each cursor must safely resume after its batch, even if the next batch fails. Increase the `revision` of an importer when it records more, to replay the retained history once. Leave the input unchanged: dry runs call the same method. The runner owns all journal and state writes. Raise an exception for incomplete or invalid input that cannot be retried by resuming at the proposed cursor. Keep diagnostics free of credentials and private content.
