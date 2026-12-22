"""Summarize sessions over a local period."""

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from typing import NamedTuple
from zoneinfo import ZoneInfo

from ..model import Event
from .matching import SECOND, Entry, Matcher, Owners
from .periods import _CALENDAR, _calendar_slices, _midnight, _next_date, _parse_date
from .projects import SELECTORS, selector_path, selector_value
from .sessions import SEVERAL, Session

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_RAW = ('source', 'machine', 'repository', 'branch')
GROUPS = (*_CALENDAR, 'project', 'task', *_RAW)
NONE = 'none'
_HINTS = ('project', 'data.repository', 'data.title_matches', 'data.app')


def moment(value: int) -> datetime:
    return _EPOCH + timedelta(microseconds=value)


def stamp(value: int) -> str:
    return moment(value).isoformat(timespec='microseconds').removesuffix('+00:00') + 'Z'


class Ledger(NamedTuple):
    """Everything needed to report on the journal."""
    entries: list[Entry]
    owners: list[Owners]
    sessions: list[Session]
    records: dict[str, list[dict]]
    policy: dict


@dataclass(frozen=True)
class Query:
    zone: ZoneInfo
    start: date | None
    end: date | None
    groups: tuple[str, ...]
    # An empty string selects unclaimed sessions, or those without a task.
    project: str | None
    task: str | None
    filters: tuple[Matcher, ...]


def _find(records: list[dict], kind: str, value: str) -> str:
    if value == NONE:
        return ''
    found = ([record['id'] for record in records if value == record['id']]
             or [record['id'] for record in records if value == record['name']])
    if len(found) != 1:
        raise ValueError(f'{"several" if found else "no"} {kind}s named {value!r}')
    return found[0]


def parse(params: Mapping[str, str], records: dict[str, list[dict]], policy: dict) -> Query:
    params = dict(params)
    zone = ZoneInfo(policy['timezone'])
    start = _parse_date(params.pop('after')) if 'after' in params else None
    end = _parse_date(params.pop('before')) if 'before' in params else None
    period = params.pop('date', None)
    if period is None and start is None and end is None:
        period = datetime.now(zone).date().isoformat()[:7]
    if period is not None and period != 'all':
        day = _parse_date(period, prefix=True)
        following = _next_date(day, ('year', 'month', 'day')[period.count('-')])
        start = day if start is None else max(start, day)
        end = following if end is None else min(end, following)
    if start is not None and end is not None and start >= end:
        raise ValueError('report start must be earlier than end')
    groups = tuple(part.strip() for part in params.pop('group_by', 'project,task').split(','))
    if len(set(groups)) != len(groups) or not set(groups) <= set(GROUPS):
        raise ValueError(f'group by one or more of {", ".join(GROUPS)}')
    project, task = params.pop('project', None), params.pop('task', None)
    filters = []
    for key, value in params.items():
        if key not in SELECTORS and not (key.startswith('data.') and all(key.split('.'))):
            raise ValueError(f'unknown report filter: {key!r}')
        filters.append(Matcher([{'id': key, 'match': [{'field': key, 'value': value}]}]))
    return Query(zone, start, end, groups,
                 _find(records['projects'], 'project', project) if project is not None else None,
                 _find(records['tasks'], 'task', task) if task is not None else None, tuple(filters))


def status(session: Session) -> str:
    if session.excluded:
        return 'excluded'
    if session.conflict:
        return 'conflict'
    if session.unclaimed:
        return 'unclaimed'
    return 'assigned' if session.task is not None else 'unassigned'


def needs_review(ledger: Ledger, session: Session, increment: int) -> bool:
    """Whether a session needs a decision. Without any tasks, there is nothing to choose from."""
    if session.unclaimed or not rounded(session, increment):
        return False
    return (session.conflict or any(len(item.owners.projects) > 1 for item in session.items)
            or bool(ledger.records['tasks']) and session.task is None
            and 'task_id' not in (session.record or {}))


def rounded(session: Session, increment: int) -> int:
    length = session.end - session.start
    if session.excluded:
        return 0
    if not increment:
        return length
    return (length + increment // 2) // increment * increment


def _increment(policy: dict) -> int:
    value = policy['rounding']
    return int(value[:-1]) * {'s': 1, 'm': 60, 'h': 3600, 'd': 86400}[value[-1]] * SECOND


def _raw_label(ledger: Ledger, session: Session, name: str) -> str | None:
    path = selector_path(name)
    labels = {value for item in session.items
              if isinstance(value := selector_value(ledger.entries[item.index].event, path, None), str)}
    return '(multiple)' if len(labels) > 1 else next(iter(labels), None)


@dataclass
class _Row:
    actual: float = 0
    rounded: float = 0
    sessions: list[str] = field(default_factory=list)


def _seconds(value: float) -> float:
    return round(value / SECOND, 6)


def _tags(events: Iterable[Event]) -> list[dict[str, str]]:
    """List the branches, issues and pull requests of a session, each as the filters which find it."""
    tags: dict[tuple, None] = {}
    for event in events:
        data = event.get('data', {})
        if 'branch' in event:
            tags['branch', event['branch']] = None
        if 'item_number' in data:
            tags['item', data.get('repository'), data.get('item_kind'), data['item_number']] = None
    fields = {'branch': ('branch',), 'item': ('repository', 'data.item_kind', 'data.item_number')}
    return [{field: str(value) for field, value in zip(fields[kind], values) if value is not None}
            for kind, *values in tags]


def _light(ledger: Ledger, session: Session, increment: int) -> dict:
    owners = {item.index: item.owners for item in session.items}
    unmatched = Counter(attribute for index, owner in owners.items() if not owner.projects
                        for attribute in ledger.entries[index].attributes if attribute[0] in _HINTS)
    return {
        'id': session.id, 'start': stamp(session.start), 'end': stamp(session.end),
        'actual_seconds': _seconds(session.end - session.start),
        'rounded_seconds': _seconds(rounded(session, increment)),
        'measured_seconds': _seconds(session.measured),
        'status': status(session), 'task_id': session.task, 'candidates': sorted(session.candidates),
        'projects': [{'id': project, 'seconds': _seconds(elapsed)} for project, elapsed in
                     sorted(session.projects.items(), key=lambda item: -item[1])],
        'ambiguous': sorted({tuple(sorted(owner.projects)) for owner in owners.values()
                             if len(owner.projects) > 1}),
        'sources': Counter(ledger.entries[index].event['source'] for index in owners),
        'tags': _tags(ledger.entries[index].event for index in owners),
        'hints': [value for (_, value), _ in unmatched.most_common(3)],
        'needs_review': needs_review(ledger, session, increment),
        'edited': session.record is not None,
        # A task was chosen or removed by hand.
        'labelled': session.record is not None and 'task_id' in session.record,
    }


def _columns(ledger: Ledger, query: Query) -> tuple[str, list[str]]:
    """Divide the period into days, or into months or years if there would be too many."""
    if not ledger.sessions:
        return 'day', []
    first = query.start or moment(ledger.sessions[0].start).astimezone(query.zone).date()
    end = query.end or moment(max(session.end for session in ledger.sessions)).astimezone(query.zone).date() + timedelta(1)
    days = (end - first).days
    unit = 'day' if days <= 62 else 'month' if days <= 3 * 366 else 'year'
    result = []
    day = date.fromisoformat(first.isoformat()[:_CALENDAR[unit]] + '-01' * (2 - ('year', 'month', 'day').index(unit)))
    while day < end:
        result.append(day.isoformat()[:_CALENDAR[unit]])
        day = _next_date(day, unit)
    return unit, result


def report(ledger: Ledger, query: Query) -> dict:
    """Export version 2, along with the sessions it covers.

    Sessions are clipped to the period, and apportioned to calendar groups and
    projects by elapsed time, after rounding. Filters other than the project
    select whole sessions with a matching entry; the project filter selects
    only the time spent on that project. Unclaimed sessions only count when
    selected by that filter.
    """
    after = _midnight(query.start, query.zone) if query.start is not None else None
    before = _midnight(query.end, query.zone) if query.end is not None else None
    calendar = max((name for name in query.groups if name in _CALENDAR), key=_CALENDAR.__getitem__, default=None)
    names = {row['id']: row['name'] for kind in ('projects', 'tasks') for row in ledger.records[kind]}
    names[SEVERAL] = 'Several projects'
    increment = _increment(ledger.policy)
    totals = dict.fromkeys(('actual', 'rounded', 'unassigned', 'conflict', 'excluded', 'unclaimed'), 0.0)
    rows: dict[tuple, _Row] = {}
    # Rounded time regardless of any filters, except that unclaimed time is not rounded.
    by_project: dict[str, float] = defaultdict(float)
    by_task: dict[str, float] = defaultdict(float)
    review_count = 0
    unit, dates = _columns(ledger, query)
    columns: dict[str, dict[str, float]] = {name: defaultdict(float) for name in dates}
    sessions = []
    for session in ledger.sessions:
        start, end = moment(session.start), moment(session.end)
        left = start if after is None else max(start, after)
        right = end if before is None else min(end, before)
        if left > right or (left == right and start != end) or (start == end and start == before):
            continue
        length = session.end - session.start
        overlap = (right - left) / (end - start) if length else 0
        review_count += needs_review(ledger, session, increment)
        if session.unclaimed:
            by_project[NONE] += length * overlap
        else:
            by_task[session.task or NONE] += rounded(session, increment) * overlap
            for key, value in session.projects.items() if length else ():
                if key is not None:
                    by_project[key] += rounded(session, increment) * value / length * overlap
        if query.task is not None and (session.task or '') != query.task:
            continue
        if query.filters and not any(all(matcher(ledger.entries[item.index].attributes) for matcher in query.filters)
                                     for item in session.items):
            continue
        if query.project == '':
            projects = session.projects if session.unclaimed else {}
        else:
            projects = {key: value for key, value in session.projects.items() if query.project in (None, key)}
        if not projects and (start != end or query.project is not None):
            continue
        weight = sum(projects.values()) / length * overlap if length else 0
        actual, billed = length * weight, rounded(session, increment) * weight
        sessions.append(_light(ledger, session, increment))
        if not length:
            continue
        state = status(session)
        if state != 'assigned':
            totals[state] += actual
        if state == 'excluded' or (state == 'unclaimed' and query.project is None):
            continue
        totals['actual'] += actual
        totals['rounded'] += billed
        for day, elapsed in _calendar_slices(left, right, query.zone, unit):
            for project, time in projects.items():
                columns[day[:_CALENDAR[unit]]][project or NONE] += (
                    billed * (elapsed / (right - left)) * time / sum(projects.values()))
        labels = {name: _raw_label(ledger, session, name) for name in query.groups if name in _RAW}
        shares = projects if 'project' in query.groups else {None: sum(projects.values())}
        for day, elapsed in _calendar_slices(left, right, query.zone, calendar):
            for project, time in shares.items():
                key = tuple(day[:_CALENDAR[name]] if name in _CALENDAR else project if name == 'project'
                            else session.task if name == 'task' else labels[name] for name in query.groups)
                share = elapsed / (right - left) * time / sum(projects.values())
                row = rows.setdefault(key, _Row())
                row.actual += actual * share
                row.rounded += billed * share
                row.sessions.append(session.id)

    def label(name: str, value: str | None) -> str | None:
        return names.get(value) if name in ('project', 'task') else value

    result = []
    for key, row in rows.items():
        group = {name: label(name, value) for name, value in zip(query.groups, key)}
        ids = {f'{name}_id': value for name, value in zip(query.groups, key) if name in ('project', 'task')}
        count = len(set(row.sessions))
        result.append({'group': group, **ids, 'actual_seconds': _seconds(row.actual),
                       'rounded_seconds': _seconds(row.rounded), 'session_count': count})
    result.sort(key=lambda row: [(value is None, value or '') for value in row['group'].values()])
    return {
        'summary': {
            'version': 2,
            'period': {'start': query.start.isoformat() if query.start is not None else None,
                       'end_exclusive': query.end.isoformat() if query.end is not None else None,
                       'timezone': query.zone.key},
            'policy': dict(ledger.policy), 'group_by': list(query.groups), 'rows': result,
            'totals': {f'{key}_seconds': _seconds(value) for key, value in totals.items()},
        },
        'project_seconds': {key: _seconds(value) for key, value in by_project.items()},
        'task_seconds': {key: _seconds(value) for key, value in by_task.items()},
        'review_count': review_count,
        'chart': {'unit': unit, 'columns': [
            {'date': name, 'projects': {project: _seconds(value) for project, value in values.items()}}
            for name, values in columns.items()]},
        'sessions': sessions,
    }


def detail(ledger: Ledger, session: Session) -> dict:
    """Describe the entries of one session, and what was being worked on when."""
    overridden = {tuple(entry['ref']) for entry in ledger.records['entries']}
    found = {item.index: item.owners for item in session.items}
    rows = []
    for index, owners in sorted(found.items()):
        entry = ledger.entries[index]
        rows.append({'ref': list(entry.ref), 'start': stamp(entry.start), 'end': stamp(entry.end),
                     'projects': sorted(owners.projects), 'tasks': sorted(owners.tasks),
                     'overridden': entry.ref in overridden, 'type': entry.event['type'],
                     'attributes': [list(pair) for pair in entry.attributes]})
    spans = [{'start': stamp(span.start), 'end': stamp(span.end), 'projects': sorted(span.projects),
              'tasks': sorted(span.key or ())} for span in _joined(session.spans)]
    return {'id': session.id, 'entries': rows, 'spans': spans}


def _joined(spans: Iterable) -> list:
    spans = list(spans)
    result = spans[:1]
    for previous, span in pairwise(spans):
        if (previous.end, previous.key, previous.projects) == (span.start, span.key, span.projects):
            result[-1] = result[-1]._replace(end=span.end)
        else:
            result.append(span)
    return result
