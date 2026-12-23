"""Serve reports and edits from an incrementally updated view of the journal."""

import json
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path, PurePosixPath
from stat import S_ISREG
from threading import Lock
from uuid import NAMESPACE_URL, uuid4, uuid5
from zoneinfo import ZoneInfo

from ..config import sources, xdg
from ..journal import Index, load
from ..model import Event
from . import matching, overview, sessions, settings, store
from .matching import SECOND, Entry, Owners
from .overview import Ledger, stamp
from .patterns import EXCLUDED, TITLE, UNSPECIFIC, Patterns, Titles, parse_exclude, parse_projects
from .projects import git_projects

Records = dict[str, list[dict]]
Change = tuple[str, dict]
ConfigChange = tuple[tuple[str, ...], dict | None, dict | None]
_DAY = re.compile(r'\d{4}-\d{2}-\d{2}')
_FIELDS = ('name', 'color', 'archived', 'patterns', 'projects')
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

    def refresh(self, activity: Path) -> None:
        files: dict[str, dict[Path, tuple[int, ...]]] = {}
        for path in activity.glob('*/*'):
            if not _DAY.fullmatch(path.name):
                continue
            try:
                info = path.stat()
            except FileNotFoundError:
                continue
            if S_ISREG(info.st_mode):
                files.setdefault(path.name, {})[path] = (info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
        if activity != self._activity:
            self.__init__()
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


def _root() -> Path:
    return xdg('XDG_DATA_HOME', '.local/share')


def _identity(kind: str, *parts: str) -> str:
    return uuid5(NAMESPACE_URL, '\0'.join((f'worklog:reporting:{kind}', *parts))).hex


class Workspace:
    def __init__(self) -> None:
        self._lock = Lock()
        self._journal = _Journal()
        self._owners: tuple[object, list[Entry], list[Owners]] = (None, [], [])
        self._sessions: tuple[object, list[sessions.Session]] = (None, [])
        self._counts: tuple[object, dict[str, Counter[str]]] = (None, {})

    def _ledger(self) -> Ledger:
        config = settings.load_config()
        policy = settings.validate_policy(config.get('report', {}))
        root = _root()
        records = {'projects': parse_projects(config),
                   'exclude': [{'id': EXCLUDED, 'patterns': parse_exclude(config)}], **store.load_records(root)}
        self._journal.refresh((root / 'activity').resolve())
        # Names and colors do not affect accounting.
        key: object = (self._journal.revision, sources(config).get('activitywatch'),
                       [(row['id'], row['patterns'], row['over']) for row in records['projects']],
                       [(row['id'], row['patterns'], row['projects']) for row in records['tasks']],
                       records['exclude'], records['entries'])
        if self._owners[0] != key:
            entries = matching.reveal(self._journal.entries, Titles(
                config, records['projects'] + records['tasks'] + records['exclude']))
            self._owners = key, entries, matching.classify(entries, records)
        _, entries, owners = self._owners
        grace = settings.duration(policy['inactivity_grace']) // timedelta(microseconds=1)
        block = settings.duration(policy['block']) // timedelta(microseconds=1)
        key = key, grace, block, records['sessions']
        if self._sessions[0] != key:
            self._sessions = key, sessions.build(entries, owners, records, grace, block)
        return Ledger(entries, owners, self._sessions[1], records, policy)

    def report(self, params: Mapping[str, str]) -> dict:
        with self._lock:
            return self._report(params)

    def review(self, params: Mapping[str, str]) -> dict:
        """Report on classified activity without loading dashboard settings or credentials."""
        with self._lock:
            return self._review(self._ledger(), params)

    def catalog(self) -> dict:
        """Read task and project definitions without scanning the journal."""
        config = settings.load_config()
        return {'projects': parse_projects(config), 'tasks': store.load_records(_root())['tasks']}

    def _review(self, ledger: Ledger, params: Mapping[str, str]) -> dict:
        return overview.report(ledger, overview.parse(params, ledger.records, ledger.policy))

    def _report(self, params: Mapping[str, str]) -> dict:
        ledger = self._ledger()
        result = self._review(ledger, params)
        return result | {'config': settings.describe(settings.load_config()),
                         'policy': ledger.policy, 'projects': ledger.records['projects'],
                         'tasks': ledger.records['tasks'], 'exclude': ledger.records['exclude'][0]['patterns']}

    def session(self, identity: str, *, reviewed: bool = False) -> dict:
        with self._lock:
            ledger = self._ledger()
            session = _session(ledger, identity)
            detail = overview.detail(ledger, session)
            return detail | {'revision': _session_revision(ledger, session, detail)} if reviewed else detail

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
        if field in matching._DIRECTORIES:
            nested: Counter[str] = Counter()
            for value, count in counts.items():
                for path in (PurePosixPath(value), *PurePosixPath(value).parents):
                    if len(path.parts) > (1 if value.startswith('~') else 3):
                        nested[str(path)] += count
            counts = nested
        found = [(value, count) for value, count in counts.items() if search.casefold() in value.casefold() and pattern.search(value)]
        found.sort(key=lambda item: (-item[1], item[0]))
        return {'values': [{'value': value, 'count': count} for value, count in found[offset:offset + limit]], 'total': len(found)}

    def branches(self, projects: str = '', regex: str = '') -> dict:
        """List branches, the most recently used first, and whether a task matches them by name."""
        pattern = _compile(regex)
        scope = set(projects.split(',')) if projects else None
        found: dict[str, dict] = {}
        with self._lock:
            ledger = self._ledger()
            links = {row['id']: set(row['projects']) for row in ledger.records['tasks']}
            matcher = Patterns(ledger.records['tasks'])
            for entry, owner in zip(ledger.entries, ledger.owners):
                if ((name := entry.event.get('branch')) is None or EXCLUDED in owner.projects
                        or scope is not None and not scope & owner.projects):
                    continue
                row = found.setdefault(name, {'branch': name, 'count': 0, 'projects': set(), 'task': False})
                row['count'] += 1
                row['last'] = entry.start
                row['projects'] |= owner.projects
                row['task'] = row['task'] or any(
                    not links[task] or links[task] & owner.projects
                    for task in matcher(entry.event['source'], (('branch', name),)).best)
        rows = sorted((row for row in found.values() if pattern.search(row['branch'])), key=lambda row: -row['last'])
        return {'branches': [dict(row, last=stamp(row['last']), projects=sorted(row['projects'])) for row in rows]}

    def match(self, body: dict) -> dict:
        """Count what a draft would match, and which other projects also match.

        Also count what now belongs to projects, and would not if it were excluded.
        """
        draft = _draft(body, 'id')
        matcher = Patterns([dict(draft, id='draft')])
        scope = set(draft['projects'])
        with self._lock:
            ledger = self._ledger()
            others = Patterns(row for row in ledger.records['projects'] if row['id'] != body.get('id'))
            count = 0
            last = None
            shared: Counter[str] = Counter()
            claimed: Counter[str] = Counter()
            overridden = {tuple(row['ref']) for row in ledger.records['entries']}
            for entry, owner in zip(ledger.entries, ledger.owners):
                source, attributes = entry.event['source'], entry.attributes + entry.hidden
                own = matcher(source, attributes)
                if own.best and (not scope or scope & owner.projects):
                    count += 1
                    last = entry.start
                    other = others(source, attributes)
                    # Matching only free text gives way to any other match.
                    shared.update(other.strong if own.strong else () if other.strong else other.weak)
                    if (own.strong or not other.strong) and entry.ref not in overridden:
                        claimed.update(owner.projects - {EXCLUDED})
            return {'count': count, 'last': stamp(last) if last is not None else None,
                    'shared': [{'project_id': project, 'count': number} for project, number in shared.most_common()],
                    'claimed': [{'project_id': project, 'count': number} for project, number in claimed.most_common()]}

    def evidence(self, body: dict) -> dict:
        """List attributes of sessions which could identify a draft task, but do not yet match it.

        With `project_id`, only consider that part of the sessions.
        """
        draft = _draft(body, 'ids', 'project_id')
        if not isinstance(body.get('ids'), list):
            raise ValueError('choose a session')
        part = body.get('project_id')
        if part is not None and not isinstance(part, str):
            raise ValueError('expected a project ID')
        matcher = Patterns([dict(draft, id='draft')])
        scope = set(draft['projects'])
        skipped = UNSPECIFIC | ({'project', 'repository'} if scope else set())
        counts: dict[str, Counter[str]] = {}
        with self._lock:
            ledger = self._ledger()
            found = {item.index: item.owners for identity in body['ids'] for item in _session(ledger, identity).items}
            for index, owner in found.items():
                if scope and not scope & owner.projects or part is not None and part not in (owner.projects or {sessions.NONE}):
                    continue
                entry = ledger.entries[index]
                for field, value in entry.attributes:
                    name = TITLE if field == 'data.title_matches' else field
                    if field not in skipped and not matcher(entry.event['source'], ((name, value),)).best:
                        counts.setdefault(field, Counter())[value] += 1
        return {'attributes': [{'field': field, 'value': value, 'count': count} for field, values in counts.items()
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
        """Apply an edit and return its inverse, refreshing the report only when requested."""
        with self._lock:
            ledger = self._ledger()
            if params is not None:
                overview.parse(params, ledger.records, ledger.policy)
            if action == 'session' and session_revisions is not None:
                ids = [body['id']] if 'id' in body else body.get('ids', [])
                if session_revisions.keys() != set(ids):
                    raise ValueError('expected reviewed revisions for the selected sessions')
                for identity, revision in session_revisions.items():
                    session = _session(ledger, identity)
                    if revision != _session_revision(ledger, session, overview.detail(ledger, session)):
                        raise ValueError('this session has changed; review it again before editing')
            if action == 'config':
                result = _save_config(_config_changes(ledger, body))
            elif action == 'prefer':
                result = _save_config(_prefer(ledger, body))
            else:
                edits = {'tasks': _task, 'session': _session_edit, 'entries': _entry_edit, 'undo': _undo}
                if action not in edits:
                    raise ValueError('unknown report endpoint')
                saved, undo = _save(edits[action](ledger, body, action))
                result = {'saved': saved, 'undo': {'action': 'undo', 'body': {'changes': undo}}}
            return result if params is None else result | {'report': self._report(params)}


def _draft(body: dict, *others: str) -> dict:
    if body.keys() - {'patterns', 'projects', *others}:
        raise ValueError('expected patterns and optional projects')
    return store.validate_record('tasks', {'name': 'draft', 'patterns': body.get('patterns'),
                                           'projects': body.get('projects', [])})


def _compile(regex: str) -> re.Pattern[str]:
    """Compile a regular expression in the same way as those of projects and tasks."""
    try:
        return re.compile(regex, re.IGNORECASE)
    except re.error as exc:
        raise ValueError(f'invalid regular expression: {exc}') from None


def _count(entries: Iterable[Entry], fields: tuple[str, ...] | None = None) -> dict[str, Counter[str]]:
    counts: dict[str, Counter[str]] = {}
    for entry in entries:
        for field, value in entry.attributes:
            if fields is None or field in fields:
                counts.setdefault(field, Counter())[value] += 1
    return counts


def _save(changes: list[Change]) -> tuple[list[dict], list[list]]:
    root = _root()
    changes = [(kind, store.validate_record(kind, record)) for kind, record in changes]
    previous = store.load_records(root, include_deleted=True)
    stored = {(kind, record['id']): record for kind, records in previous.items() for record in records}
    saved, undo = [], []
    for kind, record in changes:
        before = stored.get((kind, record.get('id')))
        # A record which was edited before may only exist as a tombstone.
        new_id = record.pop('id') if before is None and 'id' in record else None
        if before is not None and before.get('deleted') and 'revision' not in record:
            record = {**record, 'revision': before['revision'], 'deleted': False}
        after = store.save_record(root, kind, record, new_id=new_id)
        saved.append(after)
        restored = before if before is not None else {'id': after['id'], 'deleted': True}
        undo.append([kind, restored | {'revision': after['revision']}])
    return saved, undo[::-1]


def _config_changes(ledger: Ledger, body: dict) -> list[ConfigChange]:
    changes = body.get('changes')
    if (body.keys() != {'changes'} or not isinstance(changes, list) or not changes or not all(
            isinstance(item, dict) and item.keys() == {'table', 'value', 'expected'}
            and isinstance(item['table'], list) and item['table'] and all(isinstance(part, str) for part in item['table'])
            and all(item[key] is None or isinstance(item[key], dict) for key in ('value', 'expected'))
            for item in changes)):
        raise ValueError('expected tables with their new and expected values')
    result = [(tuple(item['table']), item['value'], item['expected']) for item in changes]
    deleted = {table[1] for table, value, _ in result if table[0] == 'project' and len(table) == 2 and value is None}
    edited = {table for table, _, _ in result}
    for row in ledger.records['projects']:
        table = 'project', row['id']
        if table not in edited and not deleted.isdisjoint(row['over']):
            result.append(_over(row, [other for other in row['over'] if other not in deleted]))
    return result


def _over(project: dict, over: list[str]) -> ConfigChange:
    config = {key: value for key, value in project['config'].items() if key != 'over'}
    return ('project', project['id']), config | ({'over': over} if over else {}), project['config']


def _save_config(changes: list[ConfigChange]) -> dict:
    settings.save_tables(changes)
    undo = [{'table': list(table), 'value': before, 'expected': after} for table, after, before in reversed(changes)]
    return {'undo': {'action': 'config', 'body': {'changes': undo}}}


def _undo(ledger: Ledger, body: dict, _: str) -> list[Change]:
    changes = body.get('changes')
    if (not isinstance(changes, list) or not all(
            isinstance(item, list) and len(item) == 2 and isinstance(item[1], dict) for item in changes)):
        raise ValueError('expected changes to undo')
    return [(kind, record) for kind, record in changes]


def _task(ledger: Ledger, body: dict, _: str) -> list[Change]:
    if body.keys() - {'v', 'id', 'revision', 'deleted', *_FIELDS}:
        raise ValueError('invalid fields for a task')
    if body.get('deleted'):
        return [('tasks', {key: body.get(key) for key in ('id', 'revision', 'deleted')})]
    if not isinstance(body.get('name'), str) or not (name := body['name'].strip()) or name == overview.NONE:
        raise ValueError('enter a name')
    if any(row['name'].casefold() == name.casefold() and row['id'] != body.get('id') for row in ledger.records['tasks']):
        raise ValueError(f'{name} already exists')
    return [('tasks', dict(body, name=name))]


def _prefer(ledger: Ledger, body: dict) -> list[ConfigChange]:
    """Remember which project wins whenever both match."""
    projects = {row['id']: row for row in ledger.records['projects']}
    if (body.keys() != {'project_id', 'over'} or not isinstance(body['over'], list)
            or not all(isinstance(project, str) for project in (body['project_id'], *body['over']))):
        raise ValueError('expected a project and the projects it takes precedence over')
    winner, losers = projects.get(body['project_id']), [projects.get(loser) for loser in body['over']]
    if winner is None or None in losers or winner in losers:
        raise ValueError('project no longer exists')
    changes = [_over(winner, list(dict.fromkeys([*winner['over'], *(row['id'] for row in losers)])))]
    changes += [_over(row, [other for other in row['over'] if other != winner['id']])
                for row in losers if winner['id'] in row['over']]
    return changes


def _entry_edit(ledger: Ledger, body: dict, _: str) -> list[Change]:
    """Set the project of entries, or go back to matching their attributes."""
    refs = body.get('refs')
    if (body.keys() - {'refs', 'project_id'} or not isinstance(refs, list) or not refs
            or not all(isinstance(ref, list) and len(ref) == 2 and all(isinstance(part, str) for part in ref)
                       for ref in refs)):
        raise ValueError('expected entry references')
    existing = {tuple(row['ref']): row for row in ledger.records['entries']}
    if 'project_id' not in body:
        return [('entries', {'id': row['id'], 'revision': row['revision'], 'deleted': True})
                for ref in refs if (row := existing.get(tuple(ref))) is not None]
    _check(ledger, 'projects', body['project_id'])
    known = {entry.ref for entry in ledger.entries}
    changes = []
    for ref in refs:
        if tuple(ref) not in known:
            raise ValueError('entry no longer exists')
        record = existing.get(tuple(ref), {'id': _identity('entry', *ref), 'ref': ref})
        changes.append(('entries', dict(record, project_id=body['project_id'])))
    return changes


def _check(ledger: Ledger, kind: str, identity: str | None) -> None:
    if identity is not None and not any(row['id'] == identity for row in ledger.records[kind]):
        raise ValueError(f'{kind[:-1]} no longer exists')


def _session(ledger: Ledger, identity: object) -> sessions.Session:
    for session in ledger.sessions:
        if session.id == identity:
            return session
    raise ValueError('this session has changed; try again')


def _session_revision(ledger: Ledger, session: sessions.Session, detail: dict) -> str:
    # Automatic IDs can stay the same as the session grows or rules change.
    parts = [(part.project, sorted(part.tasks), part.elapsed) for part in session.parts]
    state = session.start, session.end, session.excluded, parts, session.record, ledger.policy, detail
    return sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()


def _time(ledger: Ledger, value: object) -> int:
    """Read an ISO timestamp, in the report timezone unless it has an offset."""
    if not isinstance(value, str):
        raise ValueError('expected a time')
    moment = datetime.fromisoformat(value)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=ZoneInfo(ledger.policy['timezone']))
    return matching.microseconds(moment.isoformat())


def _edit(session: sessions.Session, **fields: object) -> dict:
    """Describe the current state of a session as a record covering it."""
    start, end = stamp(session.start), stamp(session.end)
    record = session.record or {'excluded': False, 'cover_start': start, 'cover_end': end}
    if 'cover_start' in record:
        record = {**record, 'cover_start': min(record['cover_start'], start)}
    if 'cover_end' in record:
        record = {**record, 'cover_end': max(record['cover_end'], end)}
    return {**record, 'start': start, 'end': end, **fields}


def _label(session: sessions.Session, task: str | None, project: str | None) -> dict:
    """Choose the task of a session, or of a single project in it."""
    owners = {part.project or sessions.NONE for part in session.parts}
    if project is not None and project not in owners:
        raise ValueError('this session has changed; try again')
    record = _edit(session, excluded=False)
    if project is not None and len(owners) > 1:
        return record | {'tasks': {**record.get('tasks', {}), project: task}}
    record.pop('tasks', None)
    return record | {'task_id': task}


def _new(record: dict) -> dict:
    return {key: value for key, value in record.items() if key not in ('id', 'revision')}


def _remove(record: dict) -> Change:
    return 'sessions', {'id': record['id'], 'revision': record['revision'], 'deleted': True}


def _make_room(ledger: Ledger, start: int, end: int, *keep: str) -> list[Change]:
    """Trim other edited sessions out of a range."""
    changes = []
    for session in ledger.sessions:
        record = session.record
        if record is None or session.id in keep or session.start >= end or session.end <= start:
            continue
        if start <= session.start and session.end <= end:
            changes.append(_remove(record))
            continue
        if session.start < start:
            changes.append(('sessions', _edit(session, end=stamp(start), cover_end=stamp(start))))
        if session.end > end:
            rest = _edit(session, start=stamp(end), cover_start=stamp(end))
            changes.append(('sessions', _new(rest) if session.start < start else rest))
    return changes


def _session_edit(ledger: Ledger, body: dict, _: str) -> list[Change]:
    operation = body.get('op')
    if not all(isinstance(body.get(key, ''), str) for key in ('op', 'project_id')):
        raise ValueError('invalid session edit')
    saved: list[Change] = []
    if operation == 'label' and 'task' in body:
        # Changing the task first could change which sessions there are.
        if not isinstance(body['task'], dict) or body['task'].get('deleted') or 'task_id' in body:
            raise ValueError('expected a task to save')
        (kind, record), = _task(ledger, body['task'], 'tasks')
        record = {'id': uuid4().hex, **record}
        saved.append((kind, record))
        body = {key: value for key, value in body.items() if key != 'task'} | {'task_id': record['id']}
    expected = {'label': {'ids', 'task_id'}, 'exclude': {'ids', 'excluded'}, 'move': {'id', 'start', 'end'},
                'split': {'id', 'at'}, 'merge': {'ids'}, 'reset': {'ids'}, 'add': {'start', 'end', 'task_id'}}
    if operation == 'label' and 'project_id' in body:
        expected['label'].add('project_id')
    if operation not in expected or body.keys() != expected[operation] | {'op'}:
        raise ValueError('invalid session edit')
    if 'task_id' in body and not saved:
        _check(ledger, 'tasks', body['task_id'])
    if operation == 'add':
        start, end = _time(ledger, body['start']), _time(ledger, body['end'])
        if start >= end:
            raise ValueError('the end must be after the start')
        record = {'start': stamp(start), 'end': stamp(end), 'task_id': body['task_id']}
        return [*_make_room(ledger, start, end), ('sessions', record)]
    if 'ids' in body:
        if not isinstance(body['ids'], list) or not body['ids']:
            raise ValueError('choose a session')
        selected = [_session(ledger, identity) for identity in body['ids']]
        if operation == 'reset':
            return [_remove(session.record) for session in selected if session.record is not None]
        if operation == 'merge':
            return _merge(ledger, selected)
        if any(session.start == session.end for session in selected):
            raise ValueError('this session has no duration; add time instead')
        if operation == 'label':
            return saved + [('sessions', _label(session, body['task_id'], body.get('project_id'))) for session in selected]
        return [('sessions', _edit(session, excluded=body['excluded'])) for session in selected]
    session = _session(ledger, body['id'])
    if operation == 'move':
        start, end = _time(ledger, body['start']), _time(ledger, body['end'])
        if start >= end:
            raise ValueError('the end must be after the start')
        return [*_make_room(ledger, start, end, session.id),
                ('sessions', _edit(session) | {'start': stamp(start), 'end': stamp(end)})]
    at = _time(ledger, body['at'])
    if not session.start < at < session.end:
        raise ValueError('split between the start and end of the session')
    edited = _edit(session)
    return [('sessions', dict(edited, end=stamp(at), cover_end=stamp(at))),
            ('sessions', _new(dict(edited, start=stamp(at), cover_start=stamp(at))))]


def _merge(ledger: Ledger, selected: list[sessions.Session]) -> list[Change]:
    if len(selected) < 2:
        raise ValueError('choose at least two sessions to merge')
    first = min(selected, key=lambda session: session.start)
    last = max(selected, key=lambda session: session.end)
    if first.start == last.end:
        raise ValueError('these sessions have no duration')
    record = _edit(first, end=stamp(last.end), cover_end=_edit(last).get('cover_end', stamp(last.end)), excluded=False)
    tasks = {task for session in selected for part in session.parts if len(part.tasks) == 1 for task in part.tasks}
    record.pop('task_id', None)
    record.pop('tasks', None)
    if len(tasks) == 1:
        record['task_id'], = tasks
    else:
        # Keep what was chosen for a project, unless the sessions disagree.
        chosen: dict[str, set[str | None]] = {}
        for session in selected:
            for part in session.parts:
                if part.chosen:
                    chosen.setdefault(part.project or sessions.NONE, set()).add(next(iter(part.tasks), None))
        if kept := {project: next(iter(found)) for project, found in chosen.items() if len(found) == 1}:
            record['tasks'] = kept
    return [*_make_room(ledger, first.start, last.end, first.id), ('sessions', record)]
