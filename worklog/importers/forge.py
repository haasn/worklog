"""Shared polling and journal records for forge activity feeds."""

import json
import re
from datetime import UTC, date, datetime, timedelta
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ..private import read_private
from . import Batch


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


_open = build_opener(_NoRedirect()).open
# An all-zero ID means there is no commit.
_commit = re.compile(r'(?!0+$)[0-9a-f]{40,64}')
_next = re.compile(r'<[^>]+>\s*;\s*rel="next"')


def has_next(headers):
    return bool(_next.search(headers.get('Link', '')))


class ForgeHTTPError(RuntimeError):
    def __init__(self, source, status):
        super().__init__(f'{source} API returned HTTP {status}')
        self.status = status


def reference(repository, kind=None, number=None, title=None):
    data = {}
    if isinstance(repository, str) and re.fullmatch(r'[\w.-]+(?:/[\w.-]+)+', repository):
        data['repository'] = repository
    if kind and type(number) is int and number > 0:
        data['item_kind'] = kind
        data['item_number'] = number
        if isinstance(title, str) and title.strip():
            data['item_title'] = title.strip()
    return data


def token_text(raw: bytes) -> str:
    token = raw.rstrip(b'\r\n')
    if len(raw) > 4096 or not re.fullmatch(rb'[!-~]+', token):
        raise ValueError('expected one nonempty API token without whitespace')
    return token.decode('ascii')


def timestamp(row, field):
    try:
        stamp = datetime.fromisoformat(row[field])
        if stamp.tzinfo is not None:
            return stamp.astimezone(UTC)
    except (KeyError, TypeError, ValueError, OverflowError):
        pass
    raise RuntimeError('invalid forge event timestamp')


class PublicForge:
    revision = 4
    source: str
    domain: str
    api_path: str
    time_field = 'created_at'
    windowed = False
    ordered = False
    headers = {'Accept': 'application/json'}
    auth_scheme = None
    login_field = 'login'

    def __init__(self, *, username: str, instance: str | None = None, instances: list[str] | None = None,
                 backfill_days: int | None = None, token_files: dict[str, str] | None = None):
        if not isinstance(username, str) or not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*', username):
            raise ValueError(f'{self.source}.username must be a forge username')
        self.username = quote(username, safe='')
        if instances is not None:
            if not isinstance(instances, list) or len(instances) != 1:
                raise ValueError(f'{self.source}.instances must contain exactly one URL or domain; use instance instead')
            if instance is not None:
                raise ValueError(f'{self.source}: use instance or legacy instances, not both')
            instance = instances[0]
        elif instance is None:
            instance = self.domain
        self.origin, self.api_url = self.parse_instance(instance)
        self.web_url = f'{urlsplit(self.api_url).scheme}://{self.origin}'
        if backfill_days is not None:
            if not self.windowed:
                raise ValueError(f'{self.source} always reads the full retained feed')
            if type(backfill_days) is not int or not 1 <= backfill_days <= 36500:
                raise ValueError(f'{self.source}.backfill_days must be between 1 and 36500')
        self.backfill_days = 30 if backfill_days is None else backfill_days
        self.token: str | None = None
        self.token_file: Path | None = None
        self._found: dict[str, dict] = {}
        if token_files is not None:
            if not isinstance(token_files, dict) or self.auth_scheme is None:
                raise ValueError(f'{self.source} does not accept this token_files configuration')
            for endpoint, path in token_files.items():
                _, url = self.parse_instance(endpoint)
                if url != self.api_url or not url.startswith('https://'):
                    raise ValueError(f'{self.source} token files require the configured HTTPS instance')
                if not isinstance(path, str) or not path or '\x00' in path:
                    raise ValueError(f'invalid {self.source} token file path')
                path = Path(path).expanduser()
                if not path.is_absolute() or self.token_file is not None:
                    raise ValueError(f'{self.source} requires one absolute token file path')
                self.token_file = path

    def parse_instance(self, value):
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

    def use_tokens(self, tokens: dict[str, str]) -> None:
        for endpoint, token in tokens.items():
            _, url = self.parse_instance(endpoint)
            if url != self.api_url:
                continue
            if not url.startswith('https://') or self.token is not None:
                raise ValueError(f'{self.source} requires one token for the configured HTTPS instance')
            self.token = token

    def auth(self):
        token = self.token
        if token is None:
            if self.token_file is None:
                return None
            token = self.read_token(self.token_file)
        return {'Authorization': f'{self.auth_scheme} {token}'}

    def read_token(self, path: Path) -> str:
        problem = RuntimeError(f'{self.source} token file must be private, owned by you and contain one token')
        try:
            return token_text(read_private(path, 4096))
        except (OSError, ValueError):
            raise problem from None

    def request(self, url, resource, auth, **query):
        suffix = '?' + urlencode(query) if query else ''
        request = Request(f'{url}/{resource}{suffix}', headers=self.headers | (auth or {}))
        try:
            with _open(request, timeout=15) as response:
                data = json.load(response)
                headers = response.headers
        except HTTPError as exc:
            exc.close()
            raise ForgeHTTPError(self.source, exc.code) from None
        except (URLError, OSError, HTTPException):
            raise RuntimeError(f'{self.source} API request failed') from None
        except ValueError:
            raise RuntimeError(f'{self.source} API returned invalid JSON') from None
        return data, headers

    def lookup(self, url, resource, auth) -> dict:
        """Read an object once per poll. It is empty if missing or not accessible."""
        if resource not in self._found:
            found = None
            # A token which can read events may be rejected here, even for public objects.
            for credentials in (None, auth) if auth else (None,):
                try:
                    found, _ = self.request(url, resource, credentials)
                    break
                except ForgeHTTPError as exc:
                    if exc.status == 429 or exc.status >= 500:
                        raise
            self._found[resource] = found if isinstance(found, dict) else {}
        return self._found[resource]

    def page(self, url, resource, *, auth=None, **query):
        rows, headers = self.request(url, resource, auth, **query)
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise RuntimeError(f'{self.source} API did not return an event list')
        return rows, headers

    def event(self, row, stamp, kind, machine, repository_id):
        native_id = row.get('id')
        if (type(native_id) is not int or native_id <= 0) and not (
                isinstance(native_id, str) and re.fullmatch(r'[0-9]+', native_id)):
            raise RuntimeError(f'invalid {self.source} event ID')
        event = {'v': 1, 'source': self.source, 'machine': machine,
                 'id': f'{self.origin}:event:{native_id}', 'ts': stamp.isoformat(), 'type': kind}
        if type(repository_id) is int and repository_id > 0:
            event['data'] = {'repository_id': repository_id}
        return event

    def changes_url(self, repository, before, after, separator=''):
        """Link the commits of a push, or only the last one for a new branch."""
        if not repository or not isinstance(after, str) or not _commit.fullmatch(after):
            return None
        page = f'commit/{after}'
        if isinstance(before, str) and _commit.fullmatch(before):
            page = f'compare/{before}...{after}'
        return f'{self.web_url}/{repository}{separator}/{page}'

    def source_branch(self, branch, repository, author):
        """Name the branch of a pull request, along with its repository if it is someone else's."""
        repository, author = (value if isinstance(value, str) else '' for value in (repository, author))
        if self.username.lower() in (repository.partition('/')[0].lower(), author.lower()):
            return branch
        # The repository may have been deleted.
        prefix = repository or author
        return f'{prefix}:{branch}' if branch and prefix else branch

    def pushed_ref(self, row):
        """Return the full name of the ref changed by a push."""
        return None

    def details(self, row, kind, repository_id, url, auth):
        """Return what to record as `data`, and the source `branch` of a pull request."""
        return {}

    def poll(self, machine, cursor):
        today = datetime.now(UTC).date()
        checked = dict((cursor or {}).get('checked', {}))
        url = self.api_url
        auth = self.auth()
        private = auth is not None
        key = f'{self.origin}/{self.username.lower()}' + (':private' if private else '')
        since = None
        if self.windowed:
            if key in checked:
                through = date.fromisoformat(checked[key])
                since = min(today, through) - timedelta(days=2)
            else:
                since = today - timedelta(days=self.backfill_days)
        if private:
            profile, _ = self.request(url, 'user', auth)
            login = profile.get(self.login_field) if isinstance(profile, dict) else None
            if not isinstance(login, str) or login.lower() != self.username.lower():
                raise RuntimeError(f'{self.source} token does not belong to the configured account')
        previous = None
        for rows in self.pages(url, since, auth):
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
                kind, repository_id = self.classify(row, private=private)
                if kind:
                    event = self.event(row, stamp, kind, machine, repository_id)
                    details = self.details(row, kind, repository_id, url, auth)
                    if not str(details.get('url')).startswith(('https://', 'http://')):
                        details.pop('url', None)
                    text = details.pop('text', None)
                    if isinstance(text, str) and text.strip():
                        details['text'] = text.replace('\r\n', '\n').strip()
                    branch = details.pop('branch', None)
                    if isinstance(branch, str) and branch:
                        event['branch'] = branch
                    if details:
                        event.setdefault('data', {}).update(details)
                    ref = self.pushed_ref(row) if kind == 'git.push' else None
                    if isinstance(ref, str) and ref.startswith('refs/heads/') and ref != 'refs/heads/':
                        event['branch'] = ref.removeprefix('refs/heads/')
                    events.append(event)
            if events:
                # Offset pages can shift as new events arrive. Retry from the old boundary.
                yield Batch(events, {'checked': dict(checked)})
            if reached_boundary and self.ordered:
                break
        if self.windowed:
            checked[key] = today.isoformat()
            yield Batch([], {'checked': checked})
