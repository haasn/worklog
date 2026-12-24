"""Shared, read-only helpers for coding agent histories."""

import json
import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import BinaryIO

from ..model import Event
from .text import redact


def timestamp(ms: int) -> str:
    return (datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=ms)).isoformat()


def observation(machine: str, source: str, key: str, ts: str, cwd: str | None,
                command: bool, text: str = '', current_dir: str | None = None, branch: str | None = None) -> Event:
    event = Event(v=1, machine=machine, source=source, id=f'{machine}:{key}', ts=ts,
                  type='agent.command' if command else 'agent.prompt')
    if data := {key: value for key, value in (
            ('cwd', cwd), ('current_dir', current_dir if current_dir != cwd else None), ('text', redact(text.strip()))) if value}:
        event['data'] = data
    if branch:
        event['branch'] = branch
    return event


def records(stream: BinaryIO, position: dict | None) -> Iterator[tuple[dict, dict]]:
    """Resume an append-only history at complete lines within the initial file size."""
    stat = os.fstat(stream.fileno())
    identity = [stat.st_dev, stat.st_ino]
    if position and position['file'] == identity and position['offset'] <= stat.st_size:
        stream.seek(max(stream.tell(), position['offset']))
    while stream.tell() < stat.st_size:
        start = stream.tell()
        line = stream.readline(stat.st_size - start)
        if not line.endswith(b'\n'):
            return
        try:
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError
        except ValueError:
            raise ValueError(f'invalid history record at byte {start}') from None
        yield row, {'file': identity, 'offset': stream.tell()}
