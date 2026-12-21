"""Read an append-only local spool of worklog observations."""

import json
import os
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from . import Batch, Cursor


@dataclass
class JsonLines:
    path: str

    def poll(self, machine: str, cursor: Cursor | None) -> Iterator[Batch]:
        path = Path(self.path).expanduser()
        if not path.is_absolute():
            raise ValueError('jsonl path must be absolute')
        with path.open('rb') as stream:
            stat = os.fstat(stream.fileno())
            identity = [stat.st_dev, stat.st_ino]
            if cursor and cursor['file'] == identity and cursor['offset'] <= stat.st_size:
                stream.seek(cursor['offset'])
            while stream.tell() < stat.st_size:
                events = []
                for _ in range(512):
                    offset = stream.tell()
                    line = stream.readline(stat.st_size - offset)
                    if not line.endswith(b'\n'):
                        break
                    record = json.loads(line)
                    if not isinstance(record, dict):
                        raise ValueError(f'expected object at byte {offset}')
                    events.append({'v': 1, 'machine': machine, **record})
                    end = stream.tell()
                if not events:
                    return
                yield Batch(events, {'file': identity, 'offset': end})
                if stream.tell() != end:
                    return
