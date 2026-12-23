"""Daily JSON Lines files. Only the polling runner may write them."""

import json
import os
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from pathlib import Path

from .files import check_writable, sync_dir
from .model import Event, normalize

Index = dict[tuple[str, str], Event]
# Details which say what an observation is about. Any others can be renamed or edited later.
_IDENTIFYING = ('repository_id', 'item_kind', 'item_number')


def signature(path: Path) -> tuple[int, int] | None:
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    return info.st_size, info.st_mtime_ns


def _conflicting(previous: Event, event: Event) -> bool:
    fixed = (previous.keys() | event.keys()) - {'machine', 'branch', 'duration', 'data'}
    old, new = previous.get('data', {}), event.get('data', {})
    return (any(previous.get(key) != event.get(key) for key in fixed)
            or ('duration' in previous) != ('duration' in event)
            or any(key in old and key in new and old[key] != new[key] for key in _IDENTIFYING))


def merge(index: Index, event: Event) -> str:
    """Add an observation, or whatever a replay knows in addition to the details recorded before."""
    key = event['source'], event['id']
    previous = index.get(key)
    if previous is None:
        index[key] = event
        return 'new'
    if _conflicting(previous, event):
        raise ValueError(f'conflicting observation {key!r}')
    merged = dict(event)
    # Keep the first known value: a repository can be renamed.
    if data := event.get('data', {}) | previous.get('data', {}):
        merged['data'] = data
    # Add the repository to the branch of someone else's pull request.
    if 'branch' in previous and not event.get('branch', '').endswith(f":{previous['branch']}"):
        merged['branch'] = previous['branch']
    if 'duration' in event:
        merged['duration'] = max(previous['duration'], event['duration'])
    if dict(merged, machine=previous['machine']) == previous:
        return 'duplicate'
    index[key] = merged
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
                result = merge(index, event)
                counts[result] += 1
                if result != 'duplicate':
                    entry = index[event['source'], event['id']]
                    lines.append(json.dumps(entry, separators=(',', ':')) + '\n')
            if not self.dry_run:
                check_writable(path)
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
