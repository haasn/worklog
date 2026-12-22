"""Shared polling and journal records for anonymous forge activity feeds."""

import json
import re
from datetime import UTC, date, datetime, timedelta
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from . import Batch


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


_open = build_opener(_NoRedirect()).open
_next = re.compile(r'<[^>]+>\s*;\s*rel="next"')


def has_next(headers):
    return bool(_next.search(headers.get('Link', '')))


def timestamp(row, field):
    try:
        stamp = datetime.fromisoformat(row[field])
        if stamp.tzinfo is not None:
            return stamp.astimezone(UTC)
    except (KeyError, TypeError, ValueError, OverflowError):
        pass
    raise RuntimeError('invalid forge event timestamp')


class PublicForge:
    source: str
    domain: str
    api_path: str
    time_field = 'created_at'
    windowed = False
    ordered = False
    headers = {'Accept': 'application/json'}

    def __init__(self, *, username: str, instances: list[str] | None = None,
                 backfill_days: int | None = None):
        if not isinstance(username, str) or not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*', username):
            raise ValueError(f'{self.source}.username must be a forge username')
        self.username = quote(username, safe='')
        if instances is None:
            instances = [self.domain]
        if not isinstance(instances, list) or not instances:
            raise ValueError(f'{self.source}.instances must be a nonempty array of URLs or domains')
        self.instances = dict(self.instance(value) for value in instances)
        if backfill_days is not None:
            if not self.windowed:
                raise ValueError(f'{self.source} always reads the full retained feed')
            if type(backfill_days) is not int or not 1 <= backfill_days <= 36500:
                raise ValueError(f'{self.source}.backfill_days must be between 1 and 36500')
        self.backfill_days = 30 if backfill_days is None else backfill_days

    def instance(self, value):
        error = ValueError(f'invalid {self.source} instance URL')
        if not isinstance(value, str) or not value or re.search(r'[\s\x00-\x1f\x7f\\?#]', value):
            raise error
        try:
            parsed = urlsplit(value if '://' in value else 'https://' + value)
            port = parsed.port
        except ValueError:
            raise error from None
        if (parsed.scheme not in ('http', 'https') or not parsed.hostname
                or parsed.username is not None or not parsed.netloc.isascii()
                or not parsed.path.isascii() or any(p in ('.', '..') for p in parsed.path.split('/'))):
            raise error
        host = parsed.hostname
        if ':' in host:
            host = f'[{host}]'
        if port is not None and port != {'http': 80, 'https': 443}[parsed.scheme]:
            host += f':{port}'
        path = parsed.path.rstrip('/').removesuffix(self.api_path)
        origin = host + path
        return origin, f'{parsed.scheme}://{origin}{self.api_path}'

    def page(self, url, resource, **query):
        request = Request(f'{url}/users/{self.username}/{resource}?{urlencode(query)}',
                          headers=self.headers)
        try:
            with _open(request, timeout=15) as response:
                rows = json.load(response)
                headers = response.headers
        except HTTPError as exc:
            exc.close()
            raise RuntimeError(f'{self.source} API returned HTTP {exc.code}') from None
        except (URLError, OSError, HTTPException):
            raise RuntimeError(f'{self.source} API request failed') from None
        except ValueError:
            raise RuntimeError(f'{self.source} API returned invalid JSON') from None
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise RuntimeError(f'{self.source} API did not return an event list')
        return rows, headers

    def event(self, row, stamp, kind, machine, instance, repository_id):
        native_id = row.get('id')
        if (type(native_id) is not int or native_id <= 0) and not (
                isinstance(native_id, str) and re.fullmatch(r'[0-9]+', native_id)):
            raise RuntimeError(f'invalid {self.source} event ID')
        event = {'v': 1, 'source': self.source, 'machine': machine,
                 'id': f'{instance}:event:{native_id}', 'ts': stamp.isoformat(), 'type': kind}
        if type(repository_id) is int and repository_id > 0:
            event['data'] = {'repository_id': repository_id}
        return event

    def poll(self, machine, cursor):
        today = datetime.now(UTC).date()
        checked = dict((cursor or {}).get('checked', {}))
        first_error = None
        for instance, url in self.instances.items():
            key = f'{instance}/{self.username.lower()}'
            since = None
            if self.windowed:
                if key in checked:
                    through = date.fromisoformat(checked[key])
                    since = min(today, through) - timedelta(days=2)
                else:
                    since = today - timedelta(days=self.backfill_days)
            try:
                previous = None
                for rows in self.pages(url, since):
                    ids = [row.get('id') for row in rows]
                    if ids == previous:
                        raise RuntimeError(f'{self.source} API repeated an event page')
                    previous = ids
                    events = []
                    reached_boundary = False
                    for row in rows:
                        stamp = timestamp(row, self.time_field)
                        if since is not None and stamp.date() < since:
                            reached_boundary = True
                            continue
                        kind, repository_id = self.classify(row)
                        if kind:
                            events.append(self.event(row, stamp, kind, machine, instance, repository_id))
                    if events:
                        # Offset pages can shift as new events arrive. Retry from the old boundary.
                        yield Batch(events, {'checked': dict(checked)})
                    if reached_boundary and self.ordered:
                        break
                if self.windowed:
                    checked[key] = today.isoformat()
                    yield Batch([], {'checked': dict(checked)})
            except RuntimeError as exc:
                first_error = first_error or exc
        if first_error is not None:
            raise first_error
