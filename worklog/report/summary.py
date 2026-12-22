"""Summarize already consolidated sessions, without changing their accounting."""

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from fnmatch import fnmatchcase
from fractions import Fraction
from zoneinfo import ZoneInfo

from ..model import Event
from .periods import _CALENDAR, _calendar_slices, _midnight, _next_date, _parse_date
from .projects import SELECTORS, scalar_values, selector_path, selector_value

_RAW = set(SELECTORS) - {'type'}
_TICK = timedelta(microseconds=1)


@dataclass(frozen=True)
class _Query:
    zone: ZoneInfo
    start: date | None
    end: date | None
    groups: tuple[str, ...]
    task_id: str | None
    filters: tuple[tuple[tuple[str, ...], str], ...]


def _parse_query(query: Mapping[str, str], policy: dict) -> _Query:
    start = _parse_date(query['after']) if 'after' in query else None
    end = _parse_date(query['before']) if 'before' in query else None
    if 'date' in query:
        day = _parse_date(query['date'], prefix=True)
        dimension = ('year', 'month', 'day')[query['date'].count('-')]
        following = _next_date(day, dimension)
        start = day if start is None else max(start, day)
        end = following if end is None else min(end, following)
    if start is not None and end is not None and start >= end:
        raise ValueError('report start must be earlier than end')
    groups = tuple(part.strip() for part in query.get('group_by', 'task').split(','))
    if len(set(groups)) != len(groups) or any(
            name not in _CALENDAR and name not in _RAW and name != 'task' for name in groups):
        raise ValueError('invalid report group_by')
    filters = []
    for key, pattern in query.items():
        if key in {'date', 'after', 'before', 'group_by', 'task'}:
            continue
        if key in SELECTORS or (key.startswith('data.') and all(key.split('.'))):
            filters.append((selector_path(key), pattern))
        else:
            raise ValueError(f'unknown report filter: {key!r}')
    return _Query(ZoneInfo(policy['timezone']), start, end, groups, query.get('task'), tuple(filters))


def _evidence(session: dict) -> Iterator[tuple[Event, str | None]]:
    if 'evidence_projects' in session:
        yield from zip(session['evidence'], session['evidence_projects'], strict=True)
    else:
        yield from ((event, event.get('project')) for event in session['evidence'])


def _matching_sessions(result: dict, query: _Query) -> Iterator[tuple[dict, datetime, datetime, timedelta]]:
    after = _midnight(query.start, query.zone) if query.start is not None else None
    before = _midnight(query.end, query.zone) if query.end is not None else None
    for session in result['sessions']:
        if query.task_id is not None and session['task_id'] != query.task_id:
            continue
        start = datetime.fromisoformat(session['start'])
        end = datetime.fromisoformat(session['end'])
        left = start if after is None else max(after, start)
        right = end if before is None else min(before, end)
        if start == end:
            if left != start or (before is not None and start >= before):
                continue
        elif left >= right:
            continue
        if query.filters and not any(
                all(any(fnmatchcase(value, pattern)
                        for value in scalar_values(selector_value(event, path, project)))
                    for path, pattern in query.filters) for event, project in _evidence(session)):
            continue
        yield session, left, right, end - start


def filtered_sessions(result: dict, policy: dict, query: Mapping[str, str]) -> list[dict]:
    """Apply the summary's filters and bounds without clipping the returned sessions.

    Keep result order, all statuses and in-period zero-length points.
    """
    return [session for session, _, _, _ in _matching_sessions(result, _parse_query(query, policy))]


def _raw_label(session: dict, path: tuple[str, ...]) -> str | None:
    labels = {value for event, project in _evidence(session)
              if isinstance(value := selector_value(event, path, project), str)}
    if len(labels) > 1:
        return '(multiple)'
    return next(iter(labels), None)


def _fraction(part: timedelta, whole: timedelta) -> Fraction:
    return Fraction(part // _TICK, whole // _TICK)


def _number(value: Fraction) -> int | float:
    return value.numerator if value.denominator == 1 else float(value)


@dataclass
class _Row:
    actual: Fraction = Fraction(0)
    rounded: Fraction = Fraction(0)
    session_ids: set[str] = field(default_factory=set)


def summarize(result: dict, policy: dict, records: dict, query: Mapping[str, str]) -> dict:
    """Export version 1 for the requested half-open local period.

    ``date`` selects a year, month or day, intersected with optional ``after``
    and ``before`` dates. Missing bounds are null. Calendar boundaries use the
    first midnight, or the transition if midnight is skipped. Clip in elapsed
    time and apportion the original actual and rounded seconds without rerounding.

    ``task`` matches a task ID exactly. Case-sensitive selector globs must all
    match one evidence event (``project`` uses the report identity; ``repository``
    aliases ``data.repository``). Filters select whole accounted sessions, not
    individual observations. Each slice contributes to one row, using all
    session evidence for selector labels: null for
    missing, '(multiple)' for differing known labels. Grouping defaults to task;
    task labels use task names, falling back to IDs, with a null ID for unassigned
    work. Session counts are unique per row, not additive across calendar rows.

    Actual and rounded work include assigned and unassigned sessions. Conflict
    and excluded time appear only in their respective totals; unresolved time
    is unassigned plus conflict. Points contribute no time or row session IDs.
    """
    parsed = _parse_query(query, policy)
    groups = parsed.groups
    calendar = max((name for name in groups if name in _CALENDAR), key=_CALENDAR.__getitem__, default=None)
    raw_paths = {name: selector_path(name) for name in groups if name in _RAW}
    tasks = {task['id']: task['name'] for task in records['tasks']} if 'task' in groups else {}
    rows: dict[tuple[tuple[str | None, ...], str | None], _Row] = {}
    totals = dict.fromkeys(('actual_seconds', 'rounded_seconds', 'unassigned_seconds',
                           'conflict_seconds', 'excluded_seconds'), Fraction(0))
    for session, start, end, duration in _matching_sessions(result, parsed):
        if not duration:
            continue
        portion = _fraction(end - start, duration)
        actual = Fraction(str(session['actual_seconds']))
        status = session['status']
        if status in ('conflict', 'excluded', 'unassigned'):
            totals[status + '_seconds'] += actual * portion
        if status in ('conflict', 'excluded'):
            continue
        rounded = Fraction(str(session['rounded_seconds']))
        totals['actual_seconds'] += actual * portion
        totals['rounded_seconds'] += rounded * portion
        if not (actual or rounded):
            continue
        labels = {name: _raw_label(session, path) for name, path in raw_paths.items()}
        task_id = session['task_id'] if 'task' in groups and status == 'assigned' else None
        labels['task'] = tasks.get(task_id, task_id) if task_id is not None else 'Unassigned'
        for local_date, elapsed in _calendar_slices(start, end, parsed.zone, calendar):
            key = tuple(local_date[:_CALENDAR[name]] if name in _CALENDAR else labels[name] for name in groups)
            row = rows.setdefault((key, task_id), _Row())
            share = _fraction(elapsed, duration)
            row.actual += actual * share
            row.rounded += rounded * share
            row.session_ids.add(session['id'])
    serialized_rows = []
    for (key, task_id), row in sorted(rows.items(), key=lambda item: (
            tuple((label is None, label or '') for label in item[0][0]), item[0][1] or '')):
        entry: dict[str, object] = {'group': dict(zip(groups, key))}
        if 'task' in groups:
            entry['task_id'] = task_id
        entry.update(actual_seconds=_number(row.actual), rounded_seconds=_number(row.rounded),
                     session_count=len(row.session_ids), session_ids=sorted(row.session_ids))
        serialized_rows.append(entry)
    return {
        'version': 1,
        'period': {'start': parsed.start.isoformat() if parsed.start is not None else None,
                   'end_exclusive': parsed.end.isoformat() if parsed.end is not None else None,
                   'timezone': parsed.zone.key},
        'policy': dict(policy),
        'group_by': list(groups),
        'rows': serialized_rows,
        'totals': {key: _number(value) for key, value in totals.items()},
        'unresolved_seconds': _number(totals['unassigned_seconds'] + totals['conflict_seconds']),
    }
