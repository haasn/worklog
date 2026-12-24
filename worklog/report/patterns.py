"""Match entries with the regular expressions of projects and tasks."""

import re
from collections import defaultdict
from collections.abc import Iterable, Iterator
from typing import NamedTuple

from ..config import SOURCES, sources
from ..tomledit import flatten
from .projects import SELECTORS

TITLE = 'title'
# Text which can mention anything, so another attribute says more about an entry.
FREE_TEXT = {TITLE, 'data.title_matches', 'data.args', 'data.text', 'data.subject', 'data.item_title',
             'data.command', 'data.page_title'}
# Too generic to match without asking for them, or repeating another attribute.
_EXPLICIT = {'source', 'type', 'machine', 'data.repository', 'data.repository_id', 'data.category',
             'data.item_kind', 'data.item_number', 'data.url'}
# Says too little about an entry, or is different for each, to suggest as a pattern.
UNSPECIFIC = _EXPLICIT | FREE_TEXT - {'data.title_matches'}
# Names which repeat across repositories, so they do not tell which project it is.
RELATIVE = {'branch', 'data.worktree', 'data.file', 'data.files'}
_NAMES = {'title': TITLE, 'window_title': TITLE, 'window_id': 'data.app'}
_TASK = {'parent': str, 'name': str, 'color': str, 'archived': bool, 'over': list}
_SLUG = re.compile(r'[A-Za-z0-9_-]+')
# Stands in for the project of excluded activity.
EXCLUDED = 'excluded'
# Stands in for the project of what nobody decided on, when selecting what does not count.
UNCLAIMED = 'unclaimed'
_RESERVED = ('none', 'several', EXCLUDED, UNCLAIMED)


class Pattern(NamedTuple):
    source: str | None
    field: str | None  # None matches any attribute which is not in _EXPLICIT.
    regex: re.Pattern[str]
    key: str


class Reason(NamedTuple):
    """The pattern of a record, and what it matched."""
    key: str
    regex: str
    field: str
    value: str | None  # None for free text, as any pattern could reveal private parts of it.


def _regexes(value: object) -> list[str]:
    values = value if isinstance(value, list) else [value]
    if not values or not all(isinstance(item, str) and item for item in values):
        raise ValueError('expected a regular expression, or a list of them')
    return values


def validate_patterns(patterns: object) -> dict[str, list[str]]:
    """Normalize a map of attributes, such as `branch` or `git.branch`, to regular expressions."""
    if not isinstance(patterns, dict):
        raise ValueError('expected regular expressions by attribute')
    result = {}
    for key, value in flatten(patterns).items():
        try:
            if not all(part.strip() for part in key.split('.')) or '.' in key and key.partition('.')[0] not in SOURCES:
                raise ValueError('expected an attribute, or the name of a source and its attribute')
            result[key] = _regexes(value)
            for regex in result[key]:
                re.compile(regex)
        except (ValueError, re.error, OverflowError) as exc:
            raise ValueError(f'{key}: {exc}') from None
    return result


def _target(key: str) -> tuple[str | None, str | None]:
    """Return the source and field which a pattern is for."""
    source, dot, name = key.partition('.')
    if not dot:
        source, name = '', key
    return source or None, None if key == 'match' else _NAMES.get(name) or (name if name in SELECTORS else f'data.{name}')


def compile_patterns(patterns: dict[str, list[str]]) -> Iterator[Pattern]:
    for key, regexes in patterns.items():
        source, field = _target(key)
        for regex in regexes:
            yield Pattern(source, field, re.compile(regex, re.IGNORECASE), key)


def claiming(patterns: dict[str, list[str]]) -> dict[str, list[str]]:
    """Leave out the patterns of a task which only apply to work already known to be on its project."""
    return {key: regexes for key, regexes in patterns.items() if _target(key)[1] not in RELATIVE}


class Matches(NamedTuple):
    """Which records match an entry, apart from those which only match free text."""
    strong: frozenset[str]
    weak: frozenset[str]

    @property
    def best(self) -> frozenset[str]:
        return self.strong or self.weak


class Patterns:
    """Find which records match any attribute of an entry."""

    def __init__(self, records: Iterable[dict]):
        self._generic: list[tuple[Pattern, str]] = []
        self._fields: dict[str, list[tuple[Pattern, str]]] = defaultdict(list)
        self._cache: dict[tuple[str, str, str], frozenset[str]] = {}
        for record in records:
            for pattern in compile_patterns(record['patterns']):
                target = self._generic if pattern.field is None else self._fields[pattern.field]
                target.append((pattern, record['id']))

    def applicable(self, source: str, field: str) -> Iterator[tuple[Pattern, str]]:
        for item in self._fields.get(field, ()):
            if item[0].source in (None, source):
                yield item
        if field not in _EXPLICIT:
            yield from self._generic

    def __call__(self, source: str, attributes: Iterable[tuple[str, str]]) -> Matches:
        strong: set[str] = set()
        weak: set[str] = set()
        for field, value in attributes:
            key = source, field, value
            if (found := self._cache.get(key)) is None:
                found = self._cache[key] = frozenset(
                    owner for pattern, owner in self.applicable(source, field) if pattern.regex.search(value))
            (weak if field in FREE_TEXT else strong).update(found)
        return Matches(frozenset(strong), frozenset(weak))

    def reasons(self, source: str, attributes: Iterable[tuple[str, str]]) -> dict[str, set[Reason]]:
        """Explain the best matches of an entry."""
        found: dict[bool, dict[str, set[Reason]]] = {False: defaultdict(set), True: defaultdict(set)}
        for field, value in attributes:
            free = field in FREE_TEXT
            for pattern, owner in self.applicable(source, field):
                if pattern.regex.search(value):
                    found[free][owner].add(Reason(pattern.key, pattern.regex.pattern, field, None if free else value))
        return found[False] or found[True]

    def fragments(self, source: str, field: str, value: str) -> Iterator[str]:
        """Find the parts of a value which match."""
        for pattern, _ in self.applicable(source, field):
            yield from (match[0] for match in pattern.regex.finditer(value) if match[0])


class Found(NamedTuple):
    """The positions of entries which a record matches. An entry can be in both sets."""
    strong: set[int]
    weak: set[int]


def _key(patterns: dict[str, list[str]]) -> tuple:
    return tuple((name, *regexes) for name, regexes in patterns.items())


class Lookup:
    """Entries by their distinct attributes, so that each pattern only searches a value once.

    Another lookup can provide more attributes of the same entries.
    """

    def __init__(self, entries: Iterable[tuple[str, Iterable[tuple[str, str]]]], base: 'Lookup | None' = None):
        self._base = base
        self._values: dict[tuple[str, str], dict[str, list[int]]] = defaultdict(lambda: defaultdict(list))
        self._found: dict[tuple, Found] = {}
        for number, (source, attributes) in enumerate(entries):
            for field, value in attributes:
                self._values[source, field][value].append(number)

    def search(self, patterns: dict[str, list[str]]) -> Found:
        """Find the entries matching any pattern. The result may be shared, so do not modify it."""
        if (known := self._found.get(_key(patterns))) is not None:
            return known
        result = Found(*map(set, self._base.search(patterns))) if self._base else Found(set(), set())
        for pattern in compile_patterns(patterns):
            for (source, field), values in self._values.items():
                if pattern.source not in (None, source) or (
                        field in _EXPLICIT if pattern.field is None else field != pattern.field):
                    continue
                target = result.weak if field in FREE_TEXT else result.strong
                for value, numbers in values.items():
                    if pattern.regex.search(value):
                        target.update(numbers)
        return result

    def find(self, records: Iterable[dict]) -> dict[str, Found]:
        """Search for the patterns of all records, and only remember these."""
        records = list(records)
        if self._base:
            self._base.find(records)
        result = {record['id']: self.search(record['patterns']) for record in records}
        self._found = {_key(record['patterns']): result[record['id']] for record in records}
        return result


class Titles:
    """Find the parts of window titles which may be shown."""

    def __init__(self, config: dict, records: Iterable[dict]):
        options = sources(config).get('activitywatch', {})
        try:
            shown, apps = (validate_patterns({key: options[key]} if key in options else {})
                           for key in ('window_title', 'window_id'))
            self._apps = [pattern.regex for pattern in compile_patterns(apps)]
        except ValueError as exc:
            raise ValueError(f'[source.activitywatch]: {exc}') from None
        self._patterns = Patterns([*records, {'id': '', 'patterns': shown}])
        # Titles with an equal key show the same parts.
        self.key = self._apps, [pattern for pattern, _ in self._patterns.applicable('activitywatch', TITLE)]
        self._cache: dict[tuple[str, str], tuple[str, ...]] = {}

    def __call__(self, app: str, title: str) -> tuple[str, ...]:
        if (found := self._cache.get((app, title))) is None:
            if any(regex.search(app) for regex in self._apps):
                found = (title,)
            else:
                found = tuple(dict.fromkeys(self._patterns.fragments('activitywatch', TITLE, title)))
            self._cache[app, title] = found
        return found


def parse_exclude(config: dict) -> dict[str, list[str]]:
    """Read the patterns of activity which is not work."""
    try:
        return validate_patterns(config.get('exclude', {}))
    except ValueError as exc:
        raise ValueError(f'[exclude]: {exc}') from None


def parse_tasks(tables: object) -> list[dict]:
    """Read the tasks in tables by their ID. Those without a parent are projects.

    A parent can be missing, as tasks stay when their project is deleted.
    """
    if not isinstance(tables, dict):
        raise ValueError('expected a table for each task')
    result = []
    names = set()
    for slug, table in tables.items():
        try:
            if not _SLUG.fullmatch(slug) or slug in _RESERVED:
                raise ValueError('expected letters, digits, dashes and underscores as the ID of a task')
            row = _parse_task(slug, table)
            if (name := (row['parent'], row['name'].casefold())) in names:
                raise ValueError(f'{row["name"]} already exists')
        except ValueError as exc:
            raise ValueError(f'[{slug}]: {exc}') from None
        names.add(name)
        result.append(row)
    return result


def _parse_task(slug: str, table: object) -> dict:
    if not isinstance(table, dict):
        raise ValueError('expected a table')
    for key, expected in _TASK.items():
        if key in table and type(table[key]) is not expected:
            raise ValueError(f'invalid {key}')
    name, color, over = table.get('name', slug).strip(), table.get('color'), table.get('over', [])
    if not name or name in _RESERVED:
        raise ValueError('invalid name')
    if color is not None and not re.fullmatch(r'#[0-9a-fA-F]{6}', color):
        raise ValueError('color must be a #RRGGBB color')
    if not all(isinstance(other, str) for other in over):
        raise ValueError('over must be a list of projects')
    patterns = validate_patterns({key: value for key, value in table.items() if key not in _TASK})
    return {'id': slug, 'name': name, 'parent': table.get('parent'), 'color': color, 'archived': table.get('archived', False),
            'over': over, 'patterns': patterns, 'config': table}
