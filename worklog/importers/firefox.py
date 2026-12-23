"""Import visits to web pages from the Firefox history, but only those matching a pattern."""

import os
import re
import shutil
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from ..journal import signature
from ..model import Event
from . import Batch, Cursor, FileSource
from .text import redact

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
QUERY = """
    SELECT visit.id, visit.visit_date, page.url, coalesce(page.title, '')
    FROM moz_historyvisits AS visit JOIN moz_places AS page ON page.id = visit.place_id
    WHERE visit.id > ? AND visit.visit_type NOT IN (4, 8)  -- Embedded or in a frame.
    ORDER BY visit.id
"""


def _pattern(name: str, value: object) -> re.Pattern[str]:
    values = value if isinstance(value, list) else [value]
    if not values or not all(isinstance(item, str) and item for item in values):
        raise ValueError(f'firefox {name} must be a regular expression, or a list of them')
    try:
        return re.compile('|'.join(f'(?:{item})' for item in values), re.IGNORECASE)
    except (re.error, OverflowError) as exc:
        raise ValueError(f'firefox {name}: {exc}') from None


def _databases(path: str | None) -> list[Path]:
    if path is not None:
        found = Path(path).expanduser()
        return [found / 'places.sqlite' if found.is_dir() else found]
    roots = (Path.home() / '.mozilla/firefox', Path.home() / '.config/mozilla/firefox')
    if not (databases := [database for root in roots for database in sorted(root.glob('*/places.sqlite'))]):
        raise ValueError('no Firefox profile found; set one with worklog config firefox path=PATH')
    return databases


def _visits(database: Path, after: int) -> list[tuple[int, int, str, str]]:
    """Read a copy, as Firefox keeps its database locked."""
    wal = database.with_name(database.name + '-wal')
    for _ in range(3):
        before = signature(database), signature(wal)
        with TemporaryDirectory(prefix='worklog-') as directory:
            copy = Path(directory) / database.name
            shutil.copyfile(database, copy)
            if before[1] is not None:
                shutil.copyfile(wal, copy.with_name(wal.name))
            # Firefox could have moved changes from one file to the other.
            if before != (signature(database), signature(wal)):
                continue
            with closing(sqlite3.connect(copy)) as db:
                return db.execute(QUERY, (after,)).fetchall()
    raise RuntimeError('Firefox kept changing its history; try again later')


@dataclass
class Firefox(FileSource):
    match: str | list[str] | None = None
    ignore: str | list[str] | None = None

    def __post_init__(self):
        super().__post_init__()
        if self.match is None:
            raise ValueError('choose which pages to record with worklog config firefox match=REGEX')
        self._match = _pattern('match', self.match)
        self._ignore = None if self.ignore is None else _pattern('ignore', self.ignore)

    @property
    def selection(self) -> object:
        return {'match': self.match, 'ignore': self.ignore}

    def _wanted(self, url: str, title: str) -> bool:
        return (url.startswith(('https://', 'http://')) and any(map(self._match.search, (url, title)))
                and not (self._ignore and any(map(self._ignore.search, (url, title)))))

    def poll(self, machine: str, cursor: Cursor | None) -> Iterator[Batch]:
        positions = dict(cursor or {})
        for database in _databases(self.path):
            key = sha256(os.fsencode(database.resolve())).hexdigest()
            # Synced visits arrive late, but always get a new ID.
            last = positions.get(key, 0)
            visits = _visits(database, last)
            if not visits:
                continue
            events = []
            for _, microseconds, url, title in visits:
                if not self._wanted(url, title):
                    continue
                # Visits lose their microseconds when synced to another machine.
                stamp = microseconds // 1000
                parts = urlsplit(url)
                data = {'page': redact(f'{parts.hostname}{parts.path}'.rstrip('/'))}
                if title.strip():
                    data['page_title'] = redact(title.strip())
                events.append(Event(v=1, machine=machine, source='firefox', type='web.visit',
                                    id=f'{sha256(url.encode()).hexdigest()[:32]}:{stamp}',
                                    ts=(EPOCH + timedelta(milliseconds=stamp)).isoformat(), data=data))
            positions[key] = visits[-1][0]
            yield Batch(events, positions.copy())
