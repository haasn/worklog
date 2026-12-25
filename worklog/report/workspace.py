"""Serve reports and edits from an incrementally updated view of the journal."""

import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from pathlib import Path, PurePosixPath
from stat import S_ISREG
from threading import Lock

from ..config import data_path, inherited, load_config, load_tasks, seconds, sources
from ..journal import Index, day_files, load
from ..model import TRUNKS, Event
from . import matching, overview, sessions, settings, store
from .edits import (edit_config, edit_entries, edit_session, edit_tasks, find_session, prefer_project, save, session_revision,
                    undo_edit)
from .matching import SECOND, Entry, Owners
from .overview import Ledger, stamp
from .patterns import (EXCLUDED, RELATIVE, TITLE, UNSPECIFIC, Lookup, Patterns, Reason, Titles, claiming, parse_exclude,
                       parse_tasks, validate_patterns)
from .projects import git_projects
from .tree import Tree

# Attributes worth suggesting for a new project. Others are shared or too specific.
_SUGGESTED = ('project', 'data.repository', 'data.cwd', 'data.title_matches')
_HOME = re.compile(r'/|~|/(home|Users)')


class _Journal:
    """Entries by UTC day, so that a new event only rereads its own day."""

    def __init__(self) -> None:
        self.entries: list[Entry] = []
        self.revision = 0
        self._activity: Path | None = None
        self._files: dict[str, dict[Path, tuple[int, ...]]] = {}
        self._events: dict[str, list[Event]] = {}
        self._known: set[str] = set()
        self._days: dict[str, list[Entry]] = {}

    def refresh(self, activity: Path, *, keep: bool = False) -> None:
        """Read what has changed, or with `keep` only if nothing was read yet."""
        if keep and activity == self._activity:
            return
        files: dict[str, dict[Path, tuple[int, ...]]] = {}
        for path in day_files(activity):
            try:
                info = path.stat()
            except FileNotFoundError:
                continue
            if S_ISREG(info.st_mode):
                files.setdefault(path.name, {})[path] = (info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
        if activity != self._activity:
            revision = self.revision
            self.__init__()
            self.revision = revision  # Never reused, as caches depend on it.
        changed = {day for day in files.keys() | self._files.keys() if files.get(day) != self._files.get(day)}
        if not changed and self._activity is not None:
            return
        # An observation has the same day on all machines, so days are independent.
        loaded = {day: _read_day(files[day]) for day in changed if day in files}
        for day in changed:
            self._events.pop(day, None)
            self._days.pop(day, None)
        self._events.update(loaded)
        known = set().union(*map(git_projects, self._events.values()))
        if known != self._known:
            self._days.clear()  # Directories may now resolve to another project.
        for day, items in self._events.items():
            if day not in self._days:
                self._days[day] = matching.entries(items, known)
        self.entries = [entry for day in sorted(self._days) for entry in self._days[day]]
        self._activity, self._files, self._known = activity, files, known
        self.revision += 1


def _read_day(paths: Iterable[Path]) -> list[Event]:
    index: Index = {}
    for path in sorted(paths):
        load(path, index)
    return list(index.values())


def _describe(entry: Entry, field: str) -> dict[str, str]:
    """Explain a page, or the branch of a pull request, by its title and address."""
    data = entry.event.get('data', {})
    if 'url' not in data or not (field == 'data.page' or field == 'branch' and 'item_number' in data):
        return {}
    title = data.get('page_title') if field == 'data.page' else f"!{data['item_number']} {data.get('item_title', '')}".strip()
    return {'url': data['url'].partition('#')[0]} | ({'title': title} if title else {})


class _Rules:
    """Count which patterns match, and what."""

    def __init__(self) -> None:
        self._entries: Counter[tuple[str | None, str, str]] = Counter()
        self._values: dict[tuple[str | None, str, str], Counter[tuple[str, str | None]]] = defaultdict(Counter)

    def add(self, project: str | None, reasons: Iterable[Reason]) -> None:
        for reason in reasons:
            self._values[project, reason.key, reason.regex][reason.field, reason.value] += 1
        self._entries.update({(project, reason.key, reason.regex) for reason in reasons})

    def describe(self) -> list[dict]:
        return [{'project_id': project, 'key': key, 'regex': regex, 'count': number,
                 'distinct': len(values := self._values[project, key, regex]),
                 'values': [{'field': field, 'value': value, 'count': count}
                            for (field, value), count in values.most_common(3)]}
                for (project, key, regex), number in self._entries.most_common()]


def _ambiguous(owners: Iterable[Owners]) -> dict[str, list[str]]:
    """Find projects sharing entries, at any time, without a decision which of them wins."""
    found: dict[str, set[str]] = {}
    for projects in {owner.projects for owner in owners if len(owner.projects) > 1}:
        for project in projects:
            found.setdefault(project, set()).update(projects - {project})
    return {project: sorted(others) for project, others in found.items()}


class Workspace:
    def __init__(self) -> None:
        self._lock = Lock()
        self._journal = _Journal()
        self._inherited: tuple[object, list[Entry], Lookup] = (None, [], Lookup(()))
        self._revealed: tuple[object, list[Entry], Lookup] = (None, [], Lookup(()))
        self._matches: tuple[object, list[Owners]] = (None, [])
        self._owners: tuple[object, list[Owners]] = (None, [])
        self._sessions: tuple[object, list[sessions.Session]] = (None, [])
        self._segments = sessions.Cache()
        self._counts: tuple[object, dict[str, Counter[str]]] = (None, {})

    def _ledger(self, *, keep: bool = False) -> Ledger:
        config = load_config()
        policy = settings.validate_policy(config.get('report', {}))
        root = data_path()
        records = {'exclude': [{'id': EXCLUDED, 'patterns': parse_exclude(config)}], 'tasks': parse_tasks(load_tasks()),
                   **store.load_records(root)}
        self._journal.refresh((root / 'activity').resolve(), keep=keep)
        # Names and colors do not affect accounting.
        trailers = inherited(config)
        key: object = (self._journal.revision, sources(config).get('activitywatch'), trailers,
                       [(row['id'], row['patterns'], row['parent'], row['over']) for row in records['tasks']],
                       records['exclude'], records['entries'])
        if self._matches[0] != key:
            self._reveal(trailers, Titles(config, records['tasks'] + records['exclude']))
            _, entries, index = self._revealed
            self._matches = key, matching.classify(entries, records, index)
        _, entries, index = self._revealed
        # The other edits of sessions do not affect what their entries are about.
        key = key, [(row['start'], row['end'], row.get('cover_end'), row.get('task_id'), row.get('tasks')) for row in records['sessions']]
        if self._owners[0] != key:
            self._owners = key, matching.converse(entries, self._matches[1], records, index)
        owners = self._owners[1]
        grace = seconds('report.inactivity_grace', policy['inactivity_grace']) * SECOND
        block = seconds('report.block', policy['block']) * SECOND
        lead = seconds('report.lead_in', policy['lead_in']) * SECOND if policy['lead_in'] != '0m' else 0
        key = key, grace, block, lead, records['sessions']
        if self._sessions[0] != key:
            self._sessions = key, sessions.build(entries, owners, records, grace, block, lead, self._segments)
        return Ledger(entries, owners, self._sessions[1], records, policy, Tree(records['tasks']))

    def _reveal(self, trailers: Iterable[str], titles: Titles) -> None:
        """Update the entries, unless only rules which cannot affect them have changed."""
        key: object = self._journal.revision, trailers
        if self._inherited[0] != key:
            entries = matching.inherit(matching.name_branches(matching.locate(matching.link_visits(self._journal.entries))), trailers)
            self._inherited = key, entries, matching.index(entries)
        key = key, titles.key
        if self._revealed[0] != key:
            _, known, lookup = self._inherited
            entries = matching.reveal(known, titles)
            added = ((entry.event['source'], entry.attributes[len(before.attributes):]) for before, entry in zip(known, entries))
            self._revealed = key, entries, Lookup(added, lookup)

    def report(self, params: Mapping[str, str]) -> dict:
        with self._lock:
            return self._report(params)

    def review(self, params: Mapping[str, str]) -> dict:
        """Report on classified activity without loading dashboard settings or credentials."""
        with self._lock:
            return self._review(self._ledger(), params)

    def tasks(self) -> list[dict]:
        """Read the definitions of tasks without scanning the journal."""
        return parse_tasks(load_tasks())

    def _review(self, ledger: Ledger, params: Mapping[str, str]) -> dict:
        return overview.report(ledger, overview.parse(params, ledger.records, ledger.policy))

    def _report(self, params: Mapping[str, str], *, keep: bool = False) -> dict:
        ledger = self._ledger(keep=keep)
        result = self._review(ledger, params)
        return result | {
            'tasks': ledger.records['tasks'], 'config': settings.describe(load_config()), 'ambiguous': _ambiguous(ledger.owners),
            'policy': ledger.policy, 'exclude': ledger.records['exclude'][0]['patterns']}

    def session(self, identity: str, *, reviewed: bool = False, titles: bool = False, keep: bool = False) -> dict:
        """Describe a session, with `keep` as in the last report."""
        with self._lock:
            ledger = self._ledger(keep=keep)
            session = find_session(ledger, identity)
            detail = overview.detail(ledger, session, titles=titles)
            metadata = {'order': ledger.sessions.index(session)}
            if reviewed:
                metadata['revision'] = session_revision(ledger, session, detail)
            return detail | metadata

    def pending(self) -> dict:
        with self._lock:
            return {'dates': overview.pending_dates(self._ledger())}

    # Attribute discovery

    def _attributes(self, ledger: Ledger) -> dict[str, Counter[str]]:
        if self._counts[0] is not ledger.sessions:
            self._counts = ledger.sessions, _count(overview.visible(ledger))
        return self._counts[1]

    def fields(self) -> dict:
        """List every attribute in the journal with its number of entries and distinct values."""
        with self._lock:
            return {'fields': [{'field': field, 'count': values.total(), 'distinct': len(values)}
                               for field, values in sorted(self._attributes(self._ledger()).items())]}

    def values(self, field: str, search: str = '', projects: str = '', regex: str = '', *,
               offset: int = 0, limit: int = 100) -> dict:
        """Find the most common values of an attribute, optionally within some projects."""
        pattern = _compile(regex)
        with self._lock:
            ledger = self._ledger()
            if projects:
                scope = set(projects.split(','))
                counts = _count(entry for entry, owner in zip(overview.visible(ledger), ledger.owners)
                                if scope & owner.projects).get(field, Counter())
            else:
                counts = self._attributes(ledger).get(field, Counter())
        if field in matching.DIRECTORIES:
            nested: Counter[str] = Counter()
            for value, count in counts.items():
                for path in (PurePosixPath(value), *PurePosixPath(value).parents):
                    if len(path.parts) > (1 if value.startswith('~') else 3):
                        nested[str(path)] += count
            counts = nested
        found = [(value, count) for value, count in counts.items() if search.casefold() in value.casefold() and pattern.search(value)]
        found.sort(key=lambda item: (-item[1], item[0]))
        return {'values': [{'value': value, 'count': count} for value, count in found[offset:offset + limit]], 'total': len(found)}

    def branches(self, projects: str = '', regex: str = '', task: str = '') -> dict:
        """List branches, the most recently used first, and whether a task matches them by name.

        With `task`, only list those of its project. The tasks above it and itself match branches in general, so only
        others count then. This can also be the project itself.
        """
        pattern = _compile(regex)
        scope = set(projects.split(',')) if projects else None
        found: dict[str, dict] = {}
        with self._lock:
            ledger = self._ledger()
            tree = ledger.tree
            matcher = Patterns(tree.tasks)
            if task and task not in tree:
                raise ValueError('task no longer exists')
            path = tree.path(task)
            scope = {path[0]} if path else scope
            for entry, owner in zip(ledger.entries, ledger.owners):
                if ((name := entry.event.get('branch')) is None or EXCLUDED in owner.projects
                        or scope is not None and not scope & owner.projects):
                    continue
                row = found.setdefault(name, {'branch': name, 'count': 0, 'projects': set(), 'task': False})
                row['count'] += 1
                row['last'] = entry.start
                row['projects'] |= owner.projects
                row['task'] = row['task'] or any(
                    other not in path and {tree.root(other), *tree.over(other)} & owner.projects
                    for other in matcher(entry.event['source'], (('branch', name),)).best)
        rows = sorted((row for row in found.values() if pattern.search(row['branch'])), key=lambda row: -row['last'])
        return {'branches': [dict(row, last=stamp(row['last']), projects=sorted(row['projects'])) for row in rows]}

    def match(self, body: dict) -> dict:
        """Count what a draft would match, and which other projects also match.

        Also count what now belongs to projects, and would not if it were excluded.
        A draft with a `parent` is a task, which matches within its projects and what belongs to none.
        """
        draft = _draft(body, 'id')
        matcher = Patterns([dict(draft, id='draft')])
        with self._lock:
            ledger = self._ledger()
            scope, over = _scope(ledger, draft)
            entries, owners, lookup = ledger.entries, ledger.owners, self._revealed[2]
            own = lookup.search(draft['patterns'])
            rows = [row for row in ledger.tree.projects if row['id'] != body.get('id')]
            others = Patterns(rows)
            overridden = {tuple(row['ref']) for row in ledger.records['entries']}
            claims = set().union(*lookup.search(claiming(draft['patterns'])))
            matched = sorted(number for number in own.strong | own.weak if not scope or scope & owners[number].projects
                             or number in own.strong and over & owners[number].projects
                             or number in claims and not owners[number].projects and entries[number].ref not in overridden)
            found = {row['id']: lookup.search(row['patterns']) for row in rows}
            certain = set().union(*(strong for strong, _ in found.values()))
            shared: Counter[str] = Counter()
            reasons: dict[str, _Rules] = defaultdict(_Rules)
            claimed: Counter[str] = Counter()
            for number in matched:
                entry = entries[number]
                # Matching only free text gives way to any other match.
                strong = number in own.strong
                if not strong and number in certain:
                    continue
                if also := [project for project, other in found.items() if number in (other.strong if strong else other.weak)]:
                    shared.update(also)
                    source, attributes = entry.event['source'], entry.attributes + entry.hidden
                    mine, theirs = (rules.reasons(source, attributes) for rules in (matcher, others))
                    for project in also:
                        reasons[project].add(None, mine['draft'])
                        reasons[project].add(project, theirs[project])
                if entry.ref not in overridden:
                    claimed.update(owners[number].projects - {EXCLUDED})
            count, last = len(matched), entries[matched[-1]].start if matched else None
            return {'count': count, 'last': stamp(last) if last is not None else None,
                    'shared': [{'project_id': project, 'count': number, 'rules': reasons[project].describe()}
                               for project, number in shared.most_common()],
                    'claimed': [{'project_id': project, 'count': number} for project, number in claimed.most_common()]}

    def evidence(self, body: dict, *, keep: bool = False) -> dict:
        """List attributes of sessions which could identify a draft task, but do not yet match it.

        With `project_id`, only consider that part of the sessions. Pages and
        the branches of pull requests have a `url`, and a `title` if known.
        """
        draft = _draft(body, 'ids', 'project_id')
        if not isinstance(body.get('ids'), list):
            raise ValueError('choose a session')
        part = body.get('project_id')
        if part is not None and not isinstance(part, str):
            raise ValueError('expected a project ID')
        matcher = Patterns([dict(draft, id='draft')])
        counts: dict[str, Counter[str]] = {}
        links: dict[matching.Attribute, dict[str, str]] = {}
        with self._lock:
            ledger = self._ledger(keep=keep)
            scope = frozenset().union(*_scope(ledger, draft))
            found = {item.index: item.owners for identity in body['ids'] for item in find_session(ledger, identity).items}
            for index, owner in found.items():
                if scope and owner.projects and not scope & owner.projects or part is not None and part not in (owner.projects or {sessions.NONE}):
                    continue
                entry = ledger.entries[index]
                skipped = UNSPECIFIC | (({'project', 'repository'} if owner.projects else RELATIVE) if scope else set())
                for field, value in entry.attributes:
                    name = TITLE if field == 'data.title_matches' else field
                    if field == 'data.page' and entry.event.get('branch', 'master') not in TRUNKS:
                        continue  # The branch finds the same pull request, and work on it.
                    if field not in skipped and not matcher(entry.event['source'], ((name, value),)).best:
                        counts.setdefault(field, Counter())[value] += 1
                        links.setdefault((field, value), {}).update(_describe(entry, field))
        return {'attributes': [{'field': field, 'value': value, 'count': count} | links[field, value] for field, values in counts.items()
                               for value, count in values.most_common(10)]}

    def suggestions(self) -> dict:
        """Find common attributes of recent entries which no project claims."""
        with self._lock:
            ledger = self._ledger()
            recent = ledger.entries[-1].start - 90 * 86400 * SECOND if ledger.entries else 0
            groups = Counter(
                frozenset((field, value) for field, value in entry.attributes
                          if field in _SUGGESTED and not (field == 'data.cwd' and _HOME.fullmatch(value)))
                for entry, owner in zip(ledger.entries, ledger.owners)
                if entry.start >= recent and not owner.projects)
        found: list[dict] = []
        while len(found) < 12:
            counts: Counter[matching.Attribute] = Counter()
            for attributes, count in groups.items():
                for attribute in attributes:
                    counts[attribute] += count
            best = min(counts, key=lambda item: (-counts[item], _SUGGESTED.index(item[0]), item[1]), default=None)
            if best is None or counts[best] < 5:
                break
            found.append({'field': best[0], 'value': best[1], 'count': counts[best]})
            # Do not suggest another attribute of the same entries.
            groups = Counter({attributes: count for attributes, count in groups.items() if best not in attributes})
        return {'suggestions': found}

    # Edits

    def change(self, action: str, body: dict, params: Mapping[str, str] | None = None, *,
               session_revisions: Mapping[str, str] | None = None) -> dict:
        """Apply an edit and return its inverse, refreshing the report only when requested.

        That report leaves out new activity, as adding it takes much longer than most edits. It is None if it cannot be
        reported on `params` anymore.
        """
        with self._lock:
            ledger = self._ledger(keep=params is not None)
            if params is not None:
                # The edit itself can add or remove the selected project or task.
                overview.parse({key: value for key, value in params.items() if key not in ('project', 'task')},
                               ledger.records, ledger.policy)
            if action == 'session' and session_revisions is not None:
                ids = [body['id']] if 'id' in body else body.get('ids', [])
                if session_revisions.keys() != set(ids):
                    raise ValueError('expected reviewed revisions for the selected sessions')
                for identity, revision in session_revisions.items():
                    session = find_session(ledger, identity)
                    if revision != session_revision(ledger, session, overview.detail(ledger, session)):
                        raise ValueError('this session has changed; review it again before editing')
            edits = {'config': edit_config, 'tasks': edit_tasks, 'prefer': prefer_project, 'session': edit_session,
                     'entries': edit_entries, 'undo': undo_edit}
            if action not in edits:
                raise ValueError('unknown report endpoint')
            saved, undo = save(edits[action](ledger, body))
            result = {'saved': saved, 'undo': {'action': 'undo', 'body': {'changes': undo}}}
            if params is None:
                return result
            try:
                return result | {'report': self._report(params, keep=True)}
            except (ValueError, OverflowError):
                # The edit is saved, but might have removed what the report is about.
                return result | {'report': None}


def _draft(body: dict, *others: str) -> dict:
    if body.keys() - {'patterns', 'parent', 'over', *others}:
        raise ValueError('expected patterns, and an optional parent')
    parent, over = body.get('parent'), body.get('over', [])
    if not isinstance(over, list) or not all(isinstance(value, str) for value in (*over, parent or '')):
        raise ValueError('expected the ID of a task for the parent, and a list of others')
    return {'patterns': validate_patterns(body.get('patterns')), 'parent': parent, 'over': over}


def _scope(ledger: Ledger, draft: dict) -> tuple[frozenset[str], frozenset[str]]:
    """Return the project of a draft task, and the others it can claim work from."""
    if (parent := draft['parent']) is None:
        return frozenset(), frozenset()
    if parent not in ledger.tree:
        raise ValueError('expected a project or task as the parent')
    project = ledger.tree.root(parent)
    return frozenset((project,)), ledger.tree.over(parent).union(draft['over']) - {project}


def _compile(regex: str) -> re.Pattern[str]:
    """Compile a regular expression in the same way as those of projects and tasks."""
    try:
        return re.compile(regex, re.IGNORECASE)
    except re.error as exc:
        raise ValueError(f'invalid regular expression: {exc}') from None


def _count(entries: Iterable[Entry]) -> dict[str, Counter[str]]:
    counts: dict[str, Counter[str]] = {}
    for entry in entries:
        for field, value in entry.attributes:
            counts.setdefault(field, Counter())[value] += 1
    return counts
