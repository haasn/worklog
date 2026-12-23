"""Attribute observations to user-defined projects and tasks."""

import re
from collections import defaultdict
from collections.abc import Iterable, Iterator
from datetime import datetime
from fnmatch import translate
from pathlib import PurePosixPath
from typing import NamedTuple

from ..model import Event
from .patterns import EXCLUDED, TITLE, Patterns, Titles
from .projects import SELECTORS, _data_values, git_projects, resolve_project, scalar_values, selector_path, selector_value

Attribute = tuple[str, str]
_PATHS = {key: selector_path(key) for key in SELECTORS if key != 'project'}
_DIRECTORIES = ('data.cwd', 'data.directory')
_HOME = re.compile(r'/(?:(?:home|Users)/[^/]+|root)(?=/|$)')
_ZED = re.compile(r'(.+) — (.+)')
_KONSOLE = re.compile(r'(.+) : (\S+) — Konsole')
SECOND = 10**6


def microseconds(value: str) -> int:
    stamp = datetime.fromisoformat(value)
    return int(stamp.timestamp()) * SECOND + stamp.microsecond


class Entry(NamedTuple):
    event: Event
    start: int
    end: int
    attributes: tuple[Attribute, ...]
    # Attributes to match but never show, such as full window titles.
    hidden: tuple[Attribute, ...] = ()

    @property
    def ref(self) -> tuple[str, str]:
        return self.event['source'], self.event['id']


class Owners(NamedTuple):
    """The projects and tasks an entry belongs to; several projects are ambiguous."""
    projects: frozenset[str] = frozenset()
    tasks: frozenset[str] = frozenset()


def home_relative(path: str) -> str:
    return f'~{path[match.end():]}' if (match := _HOME.match(path)) else path


def _from_title(app: str, title: str) -> dict[str, object]:
    """Find what an editor or terminal shows in its title."""
    if app.startswith('dev.zed.Zed') and (match := _ZED.fullmatch(title)):
        directory, file = match.groups()
        return {'file': file} if directory == file else {'directory': directory, 'file': file}
    if app == 'org.kde.konsole' and (match := _KONSOLE.fullmatch(title)):
        return dict(zip(('directory', 'program'), match.groups()))
    return {}


def _expand(event: Event) -> tuple[Event, tuple[Attribute, ...]]:
    """Derive more attributes, and separate those to hide."""
    data = event.get('data', {})
    title = data.get('title')
    if event['source'] == 'activitywatch' and isinstance(title, str):
        rest = {key: value for key, value in data.items() if key != 'title'}
        return {**event, 'data': rest | _from_title(str(data.get('app', '')), title)}, ((TITLE, title),)
    if event['source'] == 'fish' and 'program' in data:
        return event, (('data.command', ' '.join(str(data[key]) for key in ('program', 'args') if key in data)),)
    return event, ()


def _attributes(event: Event, project: str | None) -> Iterator[Attribute]:
    if project is not None:
        yield 'project', project
    for key, path in _PATHS.items():
        for value in scalar_values(selector_value(event, path, project)):
            yield key, value
    for key, value in _data_values(event.get('data', {})):
        yield key, home_relative(value) if key in _DIRECTORIES else value


def entries(events: Iterable[Event], known: set[str] | None = None) -> list[Entry]:
    """Resolve attributes independently of any projects, tasks or policy.

    Pass the Git projects of the whole journal when resolving only a part of it.
    """
    if known is None:
        events = list(events)
        known = git_projects(events)
    result = []
    for original in events:
        event, hidden = _expand(original)
        start = microseconds(event['ts'])
        project = resolve_project(event, known)
        result.append(Entry(event, start, start + round(event.get('duration', 0) * SECOND),
                            tuple(_attributes(event, project)), hidden))
    return sorted(result, key=lambda entry: (entry.start, entry.ref))


class Matcher:
    """Find which filters match any attribute of an entry.

    Values are exact, except that a directory includes everything below it and
    `*` matches anything.
    """

    def __init__(self, records: Iterable[dict]):
        self._exact: dict[Attribute, set[str]] = defaultdict(set)
        self._patterns: dict[str, list[tuple[re.Pattern[str], str]]] = defaultdict(list)
        self._cache: dict[Attribute, frozenset[str]] = {}
        for record in records:
            for item in record['match']:
                field, value = item['field'], item['value']
                if '*' in value:
                    pattern = translate(re.sub(r'([\[?])', r'[\1]', value))
                    self._patterns[field].append((re.compile(pattern), record['id']))
                else:
                    if field in _DIRECTORIES:
                        value = home_relative(value.rstrip('/') or '/')
                    self._exact[field, value].add(record['id'])

    def _lookup(self, attribute: Attribute) -> frozenset[str]:
        field, value = attribute
        found = set(self._exact.get(attribute, ()))
        if field in _DIRECTORIES:
            for parent in PurePosixPath(value).parents:
                found |= self._exact.get((field, str(parent)), set())
        found.update(owner for pattern, owner in self._patterns.get(field, ()) if pattern.match(value))
        return frozenset(found)

    def __call__(self, attributes: Iterable[Attribute]) -> set[str]:
        found: set[str] = set()
        for attribute in attributes:
            if (owners := self._cache.get(attribute)) is None:
                owners = self._cache[attribute] = self._lookup(attribute)
            found |= owners
        return found


def reveal(items: Iterable[Entry], titles: Titles) -> list[Entry]:
    """Add the parts of window titles which may be shown."""
    result = []
    for entry in items:
        title = next((value for field, value in entry.hidden if field == TITLE), None)
        if title is not None:
            known = {value for field, value in entry.attributes if field == 'data.title_matches'}
            parts = titles(str(entry.event.get('data', {}).get('app', '')), title)
            entry = entry._replace(attributes=entry.attributes + tuple(
                ('data.title_matches', part) for part in parts if part not in known))
        result.append(entry)
    return result


def _prefer(projects: frozenset[str], over: dict[str, set[str]]) -> frozenset[str]:
    preferred = {project for project in projects
                 if not any(project in over[other] for other in projects if other != project)}
    return frozenset(preferred or projects)  # Contradictory preferences need another decision.


def classify(items: list[Entry], records: dict[str, list[dict]]) -> list[Owners]:
    projects = {project['id']: set(project['over']) for project in records['projects']}
    links = {task['id']: projects.keys() & set(task['projects']) for task in records['tasks']}
    # A task whose projects were all deleted must not start matching everywhere.
    orphaned = {task['id'] for task in records['tasks'] if task['projects'] and not links[task['id']]}
    overrides = {tuple(entry['ref']): entry['project_id'] for entry in records['entries']
                 if entry['project_id'] is None or entry['project_id'] in projects}
    match_projects = Patterns(records['projects'])
    match_tasks = Patterns(task for task in records['tasks'] if task['id'] not in orphaned)
    match_excluded = Patterns(records['exclude'])
    result = []
    for entry in items:
        source, attributes = entry.event['source'], entry.attributes + entry.hidden
        if overrides and entry.ref in overrides:
            chosen = overrides[entry.ref]
            owners = frozenset((chosen,)) if chosen is not None else frozenset()
        else:
            found = match_projects(source, attributes)
            excluded = match_excluded(source, attributes)
            if excluded.strong or excluded.weak and not found.strong:
                result.append(Owners(frozenset((EXCLUDED,))))
                continue
            owners = _prefer(found.best, projects)
        tasks = [frozenset(task for task in found if not links[task] or links[task] & owners)
                 for found in match_tasks(source, attributes)]
        result.append(Owners(owners, tasks[0] or tasks[1]))
    return result
