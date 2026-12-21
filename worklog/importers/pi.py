"""Pi session trees: read all new entries, including resumed older sessions."""

import os
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from ..model import Event
from . import Batch, Cursor
from .agents import observation, records, timestamp


def is_command(content) -> bool:
    if isinstance(content, list):
        content = next((part['text'] for part in content if part.get('type') == 'text'), '')
    return isinstance(content, str) and content.lstrip().startswith(('/', '!'))


def submission(machine: str, header: dict, row: dict, fork: datetime | None) -> Event | None:
    if row['type'] != 'message':
        return None
    message = row['message']
    if message['role'] not in ('user', 'bashExecution'):
        return None
    if fork and datetime.fromisoformat(row['timestamp']) < fork:
        return None
    ts = timestamp(message['timestamp']) if 'timestamp' in message else row['timestamp']
    command = message['role'] == 'bashExecution' or is_command(message.get('content'))
    return observation(machine, 'pi', f"{header['id']}:{row['id']}", ts, header.get('cwd'), command)


@dataclass
class Pi:
    path: str | None = None

    def poll(self, machine: str, cursor: Cursor | None) -> Iterator[Batch]:
        base = Path(os.environ.get('PI_CODING_AGENT_DIR', '~/.pi/agent'))
        root = (Path(self.path) if self.path else base / 'sessions').expanduser()
        if not root.is_dir():
            raise ValueError('Pi session directory not found')
        positions = dict(cursor or {})
        for path in sorted(root.glob('*/*.jsonl')):
            with path.open('rb') as stream:
                first = next(records(stream, None), None)
                if not first:
                    continue
                header, _ = first
                if header.get('type') != 'session':
                    raise ValueError('invalid Pi session header')
                session = header['id']
                # Forked sessions copy ancestor messages with their original timestamps.
                fork = datetime.fromisoformat(header['timestamp']) if header.get('parentSession') else None
                events = []
                pending = 0
                for row, position in records(stream, positions.get(session)):
                    positions[session] = position
                    pending += 1
                    event = submission(machine, header, row, fork)
                    if event:
                        events.append(event)
                    if pending == 512:
                        yield Batch(events, positions.copy())
                        events = []
                        pending = 0
                if pending:
                    yield Batch(events, positions.copy())
