"""Claude Code's interactive input history, not tool-rich conversation transcripts."""

import os
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from . import Batch, Cursor
from .agents import observation, records, timestamp


@dataclass
class Claude:
    revision = 2

    path: str | None = None

    def poll(self, machine: str, cursor: Cursor | None) -> Iterator[Batch]:
        base = Path(os.environ.get('CLAUDE_CONFIG_DIR', '~/.claude'))
        path = Path(self.path) if self.path else base / 'history.jsonl'
        events = []
        with path.expanduser().open('rb') as stream:
            for row, position in records(stream, cursor):
                ms = row['timestamp']
                session = row.get('sessionId') or 'history'
                # Preserve separate submissions even if the millisecond clock ties.
                key = f'{session}:{ms}'
                count = 0
                if cursor and cursor.get('last') == key and cursor['offset'] < position['offset']:
                    count = cursor['count'] + 1
                cursor = dict(position, last=key, count=count)
                command = row['display'].lstrip().startswith(('/', '!'))
                events.append(observation(machine, 'claude', f'{key}:{count}', timestamp(ms),
                                          row.get('project'), command, row['display']))
                if len(events) == 512:
                    yield Batch(events, cursor)
                    events = []
        if events:
            yield Batch(events, cursor)
