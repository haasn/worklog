"""Daily JSON Lines files. Only the polling runner may write them."""

import json
import os
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from pathlib import Path

from .files import sync_dir
from .model import Event, normalize

Index = dict[tuple[str, str], Event]
_FORGE_DETAILS = ('repository', 'item_kind', 'item_number', 'item_title', 'text', 'url')
# Metadata a replay may add to an observation that was recorded without it, besides the branch.
_ENRICHABLE = {'github': _FORGE_DETAILS, 'gitlab': _FORGE_DETAILS, 'forgejo': _FORGE_DETAILS,
               'activitywatch': ('app', 'title'), 'fish': ('program', 'args'),
               'claude': ('text',), 'pi': ('text',), 'zed': ('command',),
               'git': ('worktree', 'subject', 'component', 'files', 'sponsored-by', 'fixes', 'closes', 'see-also')}


def signature(path: Path) -> tuple[int, int] | None:
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    return info.st_size, info.st_mtime_ns


def _split_details(event, fields):
    body = dict(event)
    data = dict(body.pop('data', {}))
    details = {key: data.pop(key) for key in fields if key in data}
    if data:
        body['data'] = data
    # A branch is not part of `data`, but its key cannot clash with these fields.
    if 'branch' in body:
        details['branch'] = body.pop('branch')
    return body, details


def _join_details(body, details):
    details = dict(details)
    event = dict(body)
    if 'branch' in details:
        event['branch'] = details.pop('branch')
    if details:
        event['data'] = body.get('data', {}) | details
    return event


def merge(index: Index, event: Event) -> str:
    key = event['source'], event['id']
    previous = index.get(key)
    if previous is None:
        index[key] = event
        return 'new'
    comparable = dict(previous, machine=event['machine'])
    if 'duration' in previous and 'duration' in event:
        comparable['duration'] = event['duration']
    candidate = event
    enriched = False
    if fields := _ENRICHABLE.get(event['source']):
        comparable, old = _split_details(comparable, fields)
        candidate, new = _split_details(event, fields)
        for field in ('item_kind', 'item_number'):
            if field in old and field in new and old[field] != new[field]:
                raise ValueError(f'conflicting observation {key!r}')
        # Keep the first known value: a repository can be renamed.
        details = new | old
        # Add the repository to the branch of someone else's pull request.
        if 'branch' in old and new.get('branch', '').endswith(f":{old['branch']}"):
            details['branch'] = new['branch']
        enriched = details != old
        event = _join_details(candidate, details)
        if 'duration' in previous and 'duration' in event:
            event = dict(event, duration=max(previous['duration'], event['duration']))
    if comparable != candidate:
        raise ValueError(f'conflicting observation {key!r}')
    if not enriched and ('duration' not in event or event['duration'] <= previous['duration']):
        return 'duplicate'
    index[key] = event
    return 'updated'


def load(path: Path, index: Index) -> int:
    """Return the end of the last complete line, ignoring an unfinished append."""
    with path.open('rb') as stream:
        for number, line in enumerate(stream, 1):
            if not line.endswith(b'\n'):
                return stream.tell() - len(line)
            try:
                event = normalize(json.loads(line), path.parent.name)
                if event['ts'][:10] != path.name:
                    raise ValueError('incorrect UTC day')
                merge(index, event)
            except ValueError as exc:
                raise ValueError(f'{path}:{number}: {exc}') from exc
        return stream.tell()


def day_files(root: Path) -> Iterator[Path]:
    """List the files of all machines. Their names are UTC dates."""
    return (path for path in sorted(root.glob('*/*')) if re.fullmatch(r'\d{4}-\d{2}-\d{2}', path.name))


def events(root: Path, day: str | None = None, *, after: str | None = None,
           before: str | None = None) -> list[Event]:
    """Select starts by UTC date prefix and half-open bounds in journal timestamp format."""
    index = {}
    for path in day_files(root):
        if not path.name.startswith(day or ''):
            continue
        if after and path.name < after[:10]:
            continue
        if before and path.name + 'T00:00:00.000000Z' >= before:
            continue
        if path.is_file():
            load(path, index)
    selected = (e for e in index.values() if (not after or e['ts'] >= after)
                and (not before or e['ts'] < before))
    return sorted(selected, key=lambda e: (e['ts'], e['source'], e['id']))


class Journal:
    def __init__(self, root: Path, machine: str, dry_run: bool = False):
        if not re.fullmatch(r'[\w-][\w.-]*', machine, re.ASCII):
            raise ValueError('invalid hostname')
        self.directory = root / machine
        self.dry_run = dry_run
        # Parsed day files, so large days are not reread for every batch.
        self.cache: dict[Path, tuple[Index, int, tuple[int, int] | None]] = {}

    def append(self, batch: Iterable[Event]) -> Counter:
        groups = defaultdict(list)
        for raw in batch:
            event = normalize(raw, self.directory.name)
            groups[self.directory / event['ts'][:10]].append(event)

        counts = Counter()
        for path, group in groups.items():
            cached = self.cache.pop(path, None)
            if cached and cached[2] == signature(path):
                index, end, _ = cached
            else:
                index = {}
                end = load(path, index) if path.exists() else 0
            lines = []
            for event in group:
                if event['source'] == 'activitywatch' and event['type'] == 'window.focus':
                    # Classification rules can change while a heartbeat is open.
                    # Freeze its original metadata, but add an app ID or title if it has none.
                    previous = index.get((event['source'], event['id']))
                    if previous is not None:
                        current = event.pop('data', {})
                        app = current.get('app')
                        data = dict(previous.get('data', {}))
                        if 'title' in current:
                            data.setdefault('title', current['title'])
                        if app and data.get('category') != 'game':
                            data.setdefault('app', app)
                        if data:
                            event['data'] = data
                result = merge(index, event)
                counts[result] += 1
                if result != 'duplicate':
                    entry = index[event['source'], event['id']]
                    lines.append(json.dumps(entry, separators=(',', ':')) + '\n')
            if not self.dry_run:
                self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
                with path.open('ab') as stream:
                    if stream.tell() != end:
                        stream.truncate(end)
                    stream.write(''.join(lines).encode())
                    stream.flush()
                    os.fsync(stream.fileno())
                    end = stream.tell()
            self.cache[path] = index, end, signature(path)
        if groups and not self.dry_run:
            sync_dir(self.directory)
            sync_dir(self.directory.parent)
        return counts
