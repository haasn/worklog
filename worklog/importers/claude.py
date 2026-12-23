"""Claude Code's interactive input history, not tool-rich conversation transcripts."""

import os
from collections.abc import Iterator
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from . import Batch, Cursor
from .agents import observation, records, timestamp


def _poll(path: Path, machine: str, cursor: Cursor | None) -> Iterator[Batch]:
    events = []
    with path.open('rb') as stream:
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


@dataclass
class Claude:
    revision = 3

    path: str | list[str] | None = None

    def __post_init__(self):
        paths = self.path if isinstance(self.path, list) else [self.path or '']
        if self.path is not None and not (paths and all(isinstance(path, str) and path for path in paths)):
            raise ValueError('path must be the name of a config directory or history file, or a list of them')

    def _histories(self) -> list[Path]:
        paths = self.path or os.environ.get('CLAUDE_CONFIG_DIR', '~/.claude')
        found = (Path(path).expanduser() for path in (paths if isinstance(paths, list) else [paths]))
        return [path if path.is_file() else path / 'history.jsonl' for path in found]

    def poll(self, machine: str, cursor: Cursor | None) -> Iterator[Batch]:
        positions = dict(cursor or {})
        missing = None
        for path in self._histories():
            key = sha256(os.fsencode(path.resolve())).hexdigest()
            try:
                for batch in _poll(path, machine, positions.get(key)):
                    positions[key] = batch.cursor
                    yield Batch(batch.events, positions.copy())
            except FileNotFoundError as exc:
                missing = missing or exc  # Still read the others.
        if missing:
            raise missing
