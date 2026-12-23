"""Read local ActivityWatch heartbeats."""

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256
from http.client import HTTPConnection, HTTPException
from urllib.parse import quote, urlencode

from ..model import Event
from . import Batch, Cursor
from .text import pattern

PAGE_SIZE = 512

_CATEGORIES = {
    'konsole': 'terminal', 'org.kde.konsole': 'terminal', 'kitty': 'terminal',
    'Alacritty': 'terminal', 'foot': 'terminal',
    'code': 'editor', 'Code': 'editor', 'org.kde.kate': 'editor', 'nvim': 'editor',
    'dev.zed.Zed': 'editor', 'dev.zed.Zed-Preview': 'editor',
    'firefox': 'browser', 'org.mozilla.firefox': 'browser', 'chromium': 'browser',
    'mpv': 'media', 'org.mpv.Mpv': 'media', 'plplay': 'media', 'vlc': 'media',
}


def _timestamp(value: str) -> str:
    # Keep nanoseconds for API boundaries even though the journal uses microseconds.
    match = re.fullmatch(r'(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.([0-9]{1,9}))?(?:Z|\+00:00)', value)
    if not match:
        raise ValueError('invalid ActivityWatch timestamp')
    stamp = datetime.fromisoformat(match[1])
    return f'{stamp.isoformat()}.{(match[2] or ""):0<9}Z'


def _observation(machine: str, bucket: str, kind: str, row: dict) -> Event:
    stamp = _timestamp(row['timestamp'])
    number = row['id']
    if type(number) is not int or number < 0:
        raise ValueError('invalid ActivityWatch event ID')
    event = Event(v=1, machine=machine, source='activitywatch', ts=stamp,
                  id=f'{machine}:{bucket}:{number}:{stamp}',
                  type='window.focus', duration=row['duration'])
    data = row['data']
    if kind == 'afkstatus':
        event['type'] = {'afk': 'desktop.idle', 'not-afk': 'desktop.active'}[data['status']]
    else:
        app = data.get('app') or ''
        category = 'game' if re.fullmatch(r'steam_app_[0-9]+', app, re.I) else _CATEGORIES.get(app)
        if category:
            event['data'] = {'category': category}
        # Omit unusual IDs, which can embed paths or titles.
        if not app.lower().startswith('steam_app_') and re.fullmatch(r'\w[\w.+ -]{0,99}', app):
            event.setdefault('data', {})['app'] = app
        # Reports only show the parts of a title which are configured.
        if title := data.get('title'):
            event.setdefault('data', {})['title'] = str(title)
    return event


@dataclass
class ActivityWatch:
    revision = 2

    port: int = 5600
    ignore: str | list[str] | None = None

    def __post_init__(self):
        if type(self.port) is not int or not 1 <= self.port <= 65535:
            raise ValueError('port must be between 1 and 65535')
        self._ignore = None if self.ignore is None else pattern('activitywatch ignore', self.ignore)

    @property
    def selection(self) -> object:
        return None if self.ignore is None else {'ignore': self.ignore}

    def _ignored(self, event: Event) -> bool:
        return self._ignore is not None and self._ignore.search(event.get('data', {}).get('title', '')) is not None

    def _get(self, path: str, **params):
        # Connect directly: no environment proxies, redirects or response logging.
        conn = HTTPConnection('127.0.0.1', self.port, timeout=10)
        try:
            query = '?' + urlencode(params) if params else ''
            conn.request('GET', '/api/0/buckets/' + path + query)
            response = conn.getresponse()
            if response.status != 200:
                raise OSError(f'ActivityWatch HTTP status {response.status}')
            return json.load(response)
        except HTTPException:
            raise OSError('ActivityWatch HTTP request failed') from None
        finally:
            conn.close()

    def _pages(self, machine, name, key, kind, since):
        path = quote(name, safe='') + '/events'
        params = {}
        if since:
            # Start before the checkpoint: the API can clip an earlier overlapping
            # interval to `start`, which must not become a new observation.
            params['start'] = (datetime.fromisoformat(since) - timedelta(seconds=1)).isoformat()
        end = None
        limit = PAGE_SIZE
        while True:
            rows = self._get(path, limit=limit, **params)
            if not isinstance(rows, list) or len(rows) > limit:
                raise ValueError('invalid ActivityWatch page')
            if not rows:
                return
            page = [_observation(machine, key, kind, row) for row in rows]
            stamps = [event['ts'] for event in page]
            if stamps != sorted(stamps, reverse=True) or (end and stamps[0] > end):
                raise ValueError('unexpected ActivityWatch event order')
            # The API clips durations at `end`. Discard that overlap and defer
            # the oldest group on a full page: more events may share its start.
            more = len(rows) == limit and stamps[-1] >= since
            events = [e for e in page if e['ts'] != end and e['ts'] >= since
                      and (not more or e['ts'] != stamps[-1])]
            if events:
                yield events
            if not more:
                return
            if not events:
                if limit >= 8192:
                    raise ValueError('too many simultaneous ActivityWatch events')
                limit *= 2
                continue
            end = params['end'] = events[-1]['ts']
            limit = PAGE_SIZE

    def poll(self, machine: str, cursor: Cursor | None) -> Iterator[Batch]:
        positions = dict(cursor or {})
        try:
            for name, info in self._get('').items():
                kind = info['type']
                if (kind not in ('currentwindow', 'afkstatus') or info['hostname'] != machine
                        or 'synced' in name.lower()):
                    continue
                key = sha256(name.encode()).hexdigest()
                latest = None
                for page in self._pages(machine, name, key, kind, positions.get(key, '')):
                    if latest is None:
                        latest = page[0]['ts']
                    # Pages arrive newest first. Only advance once the entire gap
                    # is durable. Revisit the latest timestamp on the next poll.
                    yield Batch([event for event in page if not self._ignored(event)], positions.copy())
                if latest is not None and latest != positions.get(key):
                    positions[key] = latest
                    yield Batch([], positions.copy())
        except (KeyError, TypeError, AttributeError, ValueError, OverflowError):
            # Exception messages from parsing untrusted fields can contain their values.
            raise ValueError('invalid ActivityWatch response') from None
