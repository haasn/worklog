# Implementation plan

## Available

- Local JSONL journals, replay and duration extension handling, chronological reads.
- Short-lived polling runner, per-source checkpoints, writer locking and dry runs.
- CLI, JSONL spool input, Claude Code and Pi history importers, and isolated integration tests.

## Next: ActivityWatch

The registered adapter is a stub. Implement it using the [local REST API](https://docs.activitywatch.net/en/latest/api/rest.html), without depending on the internal database.

1. Discover local window and idle buckets. Skip replicated buckets. Add editor support after the basic mapping is verified.
2. Define an initial backfill limit. Resume each bucket independently, revisiting its last heartbeat. Verify time boundaries and newest-first pagination against a running server before advancing a checkpoint.
3. Keep app name, idle state, observed duration and optional project labels. Omit titles, URLs and full paths by default.
4. Test with synthetic HTTP responses. Compare a resumed import after a polling outage against a fresh import of the same range, including a growing heartbeat.

## Later

- Provide an example user timer after testing scheduled imports with a live source.
- Add shell, editor or review history adapters as needed. Prefer durable histories. Use small hooks for missing context rather than inferring historical state from the current checkout.
- Build reports over the journal. Keep corrections, break policies, overlapping activity, rounding and exports separate from observations.
