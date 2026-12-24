"""Claude Code's interactive input history. Conversation transcripts only tell where each input was given."""

import json
import os
import re
from bisect import bisect_left
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from pathlib import Path

from . import Batch, Cursor
from .agents import observation, records, timestamp


# How far an input can be from the messages which tell its place.
_NEARBY = 5 * 60 * 1000
Place = tuple[int, str, str]


def _places(folder: Path, session: str) -> list[Place]:
    """List the time, directory and Git branch of each message in a transcript, if it still exists."""
    found = []
    # The session is also part of a path.
    paths = folder.glob(f'projects/*/{session}.jsonl') if re.fullmatch(r'[\w-]+', session, re.ASCII) else ()
    for path in paths:
        with path.open('rb') as stream:
            for line in stream:
                if b'"gitBranch"' not in line:
                    continue
                try:
                    row = json.loads(line)
                    if not row.get('isSidechain'):
                        ms = round(datetime.fromisoformat(row['timestamp']).timestamp() * 1000)
                        found.append((ms, row['cwd'], row['gitBranch']))
                except (ValueError, KeyError):
                    continue  # Incomplete, or not a message.
    return sorted(found)


def _place(places: list[Place], ms: int) -> tuple[str | None, str | None]:
    """Return the current directory and branch at a time, as far as they are known."""
    number = bisect_left(places, (ms,))
    near = min(places[max(number - 1, 0):number + 1], key=lambda place: abs(place[0] - ms), default=None)
    if near is None or abs(near[0] - ms) > _NEARBY:
        return None, None
    _, directory, branch = near
    return directory, branch if branch != 'HEAD' else None


def _poll(path: Path, machine: str, cursor: Cursor | None) -> Iterator[Batch]:
    events = []
    places: dict[str, list[Place]] = {}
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
            if session not in places:
                places[session] = _places(path.parent, session)
            command = row['display'].lstrip().startswith(('/', '!'))
            events.append(observation(machine, 'claude', f'{key}:{count}', timestamp(ms),
                                      row.get('project'), command, row['display'], *_place(places[session], ms)))
            if len(events) == 512:
                yield Batch(events, cursor)
                events = []
    if events:
        yield Batch(events, cursor)


@dataclass
class Claude:
    revision = 4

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
