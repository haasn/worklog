"""Read the commands run from the Zed command palette, without the typed queries."""

import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

from ..model import Event
from . import Batch, Cursor


def database_path() -> Path:
    base = Path(os.environ.get('XDG_DATA_HOME', ''))
    if not base.is_absolute():
        base = Path.home() / '.local/share'
    return base / 'zed/db/0-stable/db.sqlite'


@dataclass
class Zed:
    revision = 2

    path: str | None = None

    def poll(self, machine: str, cursor: Cursor | None) -> Iterator[Batch]:
        path = (Path(self.path).expanduser() if self.path else database_path()).resolve()
        key = sha256(os.fsencode(path)).hexdigest()
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
            found = db.execute('SELECT id, last_invoked, command_name FROM command_invocations ORDER BY id').fetchall()
        names = {(number, seconds): name for number, seconds, name in found}
        rows = list(names)
        if cursor and cursor.get('database') == key:
            # Replay retained rows if the anchor rolled off or the database was reset.
            anchor = tuple(cursor['last'])
            if anchor in rows:
                rows = rows[rows.index(anchor) + 1:]
        if not rows:
            return
        events = [Event(v=1, machine=machine, source='zed', type='editor.command',
                        id=f'{machine}:{key}:{number}:{seconds}',
                        ts=datetime.fromtimestamp(seconds, UTC).isoformat(),
                        data={'command': names[number, seconds]})
                  for number, seconds in rows]
        yield Batch(events, {'database': key, 'last': list(rows[-1])})
