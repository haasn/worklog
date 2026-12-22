"""Report-only project identities and shared selector values."""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import PurePosixPath
from posixpath import normpath

from ..model import Event

SELECTORS = ('project', 'branch', 'repository', 'machine', 'source', 'type')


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
