# Implementation plan

## Available

- Local JSONL journals, replay and duration extension handling, chronological reads.
- Short-lived polling runner, per-source checkpoints, writer locking and dry runs.
- CLI, importers for Claude Code, Pi, fish and Git reflogs, and isolated integration tests.
- Local ActivityWatch focus and idle intervals with app categories and opt-in title matches.

## Later

- Provide an example user timer after testing scheduled imports with a live source.
- Add editor or review history adapters as needed. Prefer durable histories. Use small hooks for missing context rather than inferring historical state from the current checkout.
- Build reports over the journal. Keep corrections, break policies, overlapping activity, rounding and exports separate from observations.
