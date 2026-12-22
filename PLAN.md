# Implementation plan

## Available

- Local JSONL journals, replay and duration extension handling, chronological reads.
- Short-lived polling runner, per-source checkpoints, writer locking and dry runs.
- CLI, importers for Claude Code, Pi, fish, Git reflogs and Zed command palette history, and isolated integration tests.
- Local ActivityWatch focus and idle intervals with app categories and opt-in title matches.
- GitHub, GitLab, and Forgejo activity, with one account and instance per source and optional authentication.
- Checkout installer and optional five-minute systemd user timer.

## Later

- Add editor or review history adapters as needed. Prefer durable histories. Use small hooks for missing context rather than inferring historical state from the current checkout.
- Build reports over the journal. Keep corrections, break policies, overlapping activity, rounding and exports separate from observations.
