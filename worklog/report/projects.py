"""Report-only project identities and shared selector values."""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import PurePosixPath
from posixpath import normpath

from ..model import Event

SELECTORS = ('project', 'branch', 'repository', 'machine', 'source', 'type')
_MAX_DATA_VALUES = 100
_MAX_DATA_VALUE_LENGTH = 256


@dataclass(frozen=True)
class Project:
    name: str
    shared_stream: bool = False


def git_projects(events: Iterable[Event]) -> set[str]:
    return {event['project'] for event in events if event['source'] == 'git' and 'project' in event}


def _project_parts(directory: str) -> tuple[str, ...]:
    path = PurePosixPath(normpath(directory))
    parts = path.parts[1:] if path.anchor else path.parts
    if path.anchor and parts[:1] in (('home',), ('Users',)):
        return parts[2:]
    if parts[:1] in (('~',), ('root',)):
        return parts[1:]
    return parts


def resolve_project(event: Event, known: set[str]) -> Project | None:
    if name := event.get('project'):
        return Project(name, shared_stream=True)
    data = event.get('data', {})
    directory = data.get('cwd') or data.get('directory')
    if isinstance(directory, str) and directory.strip():
        parts = _project_parts(directory)
        for part in reversed(parts):
            if part in known:
                return Project(part, shared_stream=True)
        if (event['source'] in ('pi', 'claude') and parts
                and parts[-1] not in ('..', 'tmp', 'var', 'home', 'Users')):
            # A basename is displayable but not proof that two directories match.
            return Project(parts[-1])
    repo = data.get('repository')
    if isinstance(repo, str) and (name := repo.rstrip('/').rsplit('/', 1)[-1]):
        return Project(name)
    return None


def selector_path(key: str) -> tuple[str, ...]:
    return ('data', 'repository') if key == 'repository' else tuple(key.split('.'))


def selector_value(event: Event, path: tuple[str, ...], project: str | None) -> object:
    if path == ('project',):
        return project
    value: object = event
    for part in path:
        value = value.get(part) if isinstance(value, dict) else None
    return value


def scalar_values(value: object) -> Iterator[str]:
    for entry in value if isinstance(value, list) else (value,):
        if isinstance(entry, (str, int, float, bool)):
            yield str(entry)


def _data_values(data: dict[str, object], prefix: str = 'data') -> Iterator[tuple[str, str]]:
    for key, value in data.items():
        if '.' in key or not key.strip():
            continue  # These keys cannot be addressed by a dotted selector.
        selector = f'{prefix}.{key}'
        if isinstance(value, dict):
            yield from _data_values(value, selector)
        else:
            for entry in scalar_values(value):
                yield selector, entry


def discover_selectors(events: list[Event], project: str | None = None) -> dict[str, list[str]]:
    """List journal-wide projects and, optionally, values for one literal project."""
    known = git_projects(events)
    values: dict[str, set[str]] = {key: set() for key in SELECTORS}
    paths = {key: selector_path(key) for key in SELECTORS if key != 'project'}
    for event in events:
        resolved = resolve_project(event, known)
        name = resolved.name if resolved is not None else None
        if name is not None:
            values['project'].add(name)
        if project is not None and name != project:
            continue
        for key, path in paths.items():
            values[key].update(scalar_values(selector_value(event, path, name)))
        for selector, value in _data_values(event.get('data', {})):
            seen = values.setdefault(selector, set())
            # Keep only the first distinct values encountered in journal order.
            if len(seen) < _MAX_DATA_VALUES and len(value) <= _MAX_DATA_VALUE_LENGTH and value.strip():
                seen.add(value)
    return {key: sorted(items) for key, items in values.items()}
